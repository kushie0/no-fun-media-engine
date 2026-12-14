#!/usr/bin/env python3
"""Build the No Fun shows calendar from the public nofuntroy.com shows list.

Reads the Squarespace events feed (https://www.nofuntroy.com/events?format=json),
which is public, and writes a static site for GitHub Pages:

    docs/index.html     the calendar page that the Squarespace code block frames
    docs/calendar.ics   a subscription feed for phone calendar apps
    docs/events.json    the same nights as plain data

Only public facts from the shows page go out: title, date and time, flyer,
ticket link, and the price or FREE label written on the shows page.

When the nights are unchanged since the last build, nothing is rewritten, so the
daily run makes no commit. If the feed cannot be read, the old files stay as
they are and the script exits with an error, so the live page never goes blank.

    python build.py                       # fetch the live feed, write docs/
    python build.py --feed tests/fixtures/feed_2026-12-11.json --out /tmp/site
    python build.py --force               # rewrite even when nothing changed

Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

FEED_URL = "https://www.nofuntroy.com/events?format=json"
# Past nights older than this are left out, even if the feed still lists them.
PAST_DAYS = 120
SHOWS_BASE = "https://www.nofuntroy.com"
# Test home: the gh-pages branch of the public no-fun-media-engine repo.
# When the calendar moves to its own repo, change this (or pass --site-url).
SITE_URL = "https://kushie0.github.io/no-fun-media-engine/"
TZ = ZoneInfo("America/New_York")
CAL_NAME = "No Fun shows"
LOCATION = "No Fun, Troy, NY"
ROOT = Path(__file__).resolve().parent

EVENTBRITE_RE = re.compile(r'href="(https://www\.eventbrite\.com/e/[^"]+)"')
HEADING_RE = re.compile(r"<h[1-3][^>]*>(.*?)</h[1-3]>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")
STYLE_RE = re.compile(r"<(style|script)\b.*?</\1>", re.S | re.I)


@dataclass
class Night:
    uid: str
    title: str
    start: str  # ISO 8601 with offset, venue time
    end: str
    page_url: str
    ticket_url: str | None
    label: str | None  # "FREE", "$10", "CLOSED FOR WINTER BREAK" ...
    image: str | None


# ---------------------------------------------------------------- reading


def fetch_feed(url: str) -> dict:
    """curl first (Squarespace has turned Python's TLS away before), then urllib."""
    try:
        out = subprocess.run(
            ["curl", "-sSL", "--fail", "--max-time", "40", "-A",
             "Mozilla/5.0 (compatible; nofun-calendar-builder)", url],
            capture_output=True, check=True,
        ).stdout
        return json.loads(out.decode("utf-8"))
    except (OSError, subprocess.CalledProcessError, ValueError):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=40) as resp:
            return json.loads(resp.read().decode("utf-8"))


def _text(fragment: str) -> str:
    return " ".join(html.unescape(TAG_RE.sub(" ", fragment)).split())


def body_label(body: str) -> str | None:
    """The short line the shows page prints under a night: FREE EVENT, $10, ..."""
    body = STYLE_RE.sub("", body or "")
    for m in HEADING_RE.finditer(body):
        text = _text(m.group(1))
        if not text or "CLICK HERE" in text.upper():
            continue
        if text.upper() == "FREE EVENT":
            return "FREE"
        return text[:40]
    return None


def ticket_link(body: str) -> str | None:
    m = EVENTBRITE_RE.search(body or "")
    if not m:
        return None
    url = html.unescape(m.group(1))
    return url if url.startswith("https://www.eventbrite.com/e/") else None


def to_local(millis: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(millis) / 1000, tz=timezone.utc).astimezone(TZ)
    except (TypeError, ValueError, OverflowError):
        return None


def nights_from_feed(feed: dict, now: datetime | None = None) -> list[Night]:
    """Upcoming nights plus the recent past ones the feed still lists (about a month),
    so last week's shows stay tappable on the month view."""
    now = now or datetime.now(tz=TZ)
    oldest = now - timedelta(days=PAST_DAYS)
    out, seen = [], set()
    for ev in (feed.get("upcoming") or []) + (feed.get("past") or []):
        if not isinstance(ev, dict):
            continue
        start, end = to_local(ev.get("startDate")), to_local(ev.get("endDate"))
        title = " ".join(str(ev.get("title") or "").split())
        if not start or not title:
            continue
        if not end or end < start:
            end = start
        if end < oldest:
            continue
        # No Fun's listings are single nights. Only a closure (like a winter break) really spans days,
        # so any other listing that runs past the next day is drawn as one night on its start date.
        if end - start > timedelta(hours=30) and not re.search(r"\bclosed\b", title, re.I):
            same_night = start.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
            end = same_night if same_night > start else start + timedelta(hours=4)
        full = str(ev.get("fullUrl") or "")
        page = SHOWS_BASE + full if full.startswith("/") else SHOWS_BASE + "/events"
        image = ev.get("assetUrl")
        if not (isinstance(image, str) and image.startswith("https://images.squarespace-cdn.com/")):
            image = None
        uid = f"{ev.get('id') or hashlib.sha1(full.encode()).hexdigest()[:24]}@nofuntroy.com"
        if uid in seen:
            continue
        seen.add(uid)
        out.append(Night(
            uid=uid,
            title=title,
            start=start.isoformat(),
            end=end.isoformat(),
            page_url=page,
            ticket_url=ticket_link(ev.get("body", "")),
            label=body_label(ev.get("body", "")),
            image=image,
        ))
    out.sort(key=lambda n: (n.start, n.title))
    return out


def digest(nights: list[Night]) -> str:
    raw = json.dumps([asdict(n) for n in nights], sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


# ---------------------------------------------------------------- ics


def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545: lines of at most 75 octets, continued with CRLF + space."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def _utc(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(nights: list[Night], stamp: datetime) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//No Fun//nofun-calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{CAL_NAME}",
        "X-WR-TIMEZONE:America/New_York",
        "X-WR-CALDESC:Upcoming shows at No Fun\\, Troy NY. Updates daily.",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]
    dtstamp = stamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for n in nights:
        desc = []
        if n.label:
            desc.append(n.label)
        if n.ticket_url:
            desc.append(f"Tickets: {n.ticket_url}")
        desc.append(f"Details: {n.page_url}")
        lines += [
            "BEGIN:VEVENT",
            f"UID:{n.uid}",
            f"DTSTAMP:{dtstamp}",
            f"DTSTART:{_utc(n.start)}",
            f"DTEND:{_utc(n.end)}",
            f"SUMMARY:{_ics_escape(n.title)}",
            f"LOCATION:{_ics_escape(LOCATION)}",
            f"URL:{n.ticket_url or n.page_url}",
            f"DESCRIPTION:{_ics_escape(chr(10).join(desc))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


# ---------------------------------------------------------------- html


def _fmt_time(d: datetime) -> str:
    return d.strftime("%-I:%M %p").replace(":00 ", " ")


def _when(n: Night) -> str:
    s, e = datetime.fromisoformat(n.start), datetime.fromisoformat(n.end)
    if s.date() == e.date():
        return f"{_fmt_time(s)} to {_fmt_time(e)}"
    return f"{s.strftime('%b %-d')} to {e.strftime('%b %-d')}"


def _thumb(url: str | None) -> str | None:
    # Squarespace's CDN serves smaller copies with ?format=<width>w
    return f"{url}?format=500w" if url else None


def build_html(nights: list[Night], site_url: str, stamp: datetime,
               posters: dict | None = None) -> str:
    esc = html.escape
    ics_url = site_url.rstrip("/") + "/calendar.ics"
    webcal = "webcal://" + ics_url.split("://", 1)[1]
    gcal = "https://calendar.google.com/calendar/r?cid=" + urllib.parse.quote(webcal, safe="")

    months: dict[str, list[Night]] = {}
    for n in nights:
        months.setdefault(datetime.fromisoformat(n.start).strftime("%Y-%m"), []).append(n)

    parts = []
    for key, items in months.items():
        label = datetime.strptime(key, "%Y-%m").strftime("%B %Y")
        parts.append(f'<section class="month" id="m{key}"><h2>{esc(label)}</h2><ol>')
        for n in items:
            s = datetime.fromisoformat(n.start)
            thumb = _thumb(n.image)
            img = (f'<img src="{esc(thumb)}" alt="" loading="lazy">' if thumb
                   else f'<span class="noimg">{esc(n.title[:1])}</span>')
            link = n.ticket_url or n.page_url
            btn = "Tickets" if n.ticket_url else "Details"
            tag = f'<span class="tag">{esc(n.label)}</span>' if n.label else ""
            parts.append(
                f'<li class="night" data-day="{s.strftime("%Y-%m-%d")}" data-uid="{esc(n.uid)}" data-end="{esc(n.end)}">'
                f'<div class="date"><span class="dow">{s.strftime("%a")}</span>'
                f'<span class="dom">{s.day}</span><span class="mon">{s.strftime("%b")}</span></div>'
                f'<a class="flyer" href="{esc(n.page_url)}" target="_blank" rel="noopener">{img}</a>'
                f'<div class="info"><h3><a href="{esc(n.page_url)}" target="_blank" rel="noopener">{esc(n.title)}</a></h3>'
                f'<p class="when">{esc(_when(n))}</p>{tag}</div>'
                f'<a class="btn" href="{esc(link)}" target="_blank" rel="noopener">{btn}</a></li>'
            )
        parts.append("</ol></section>")
    listing = "\n".join(parts) or '<p class="empty">No upcoming shows listed right now.</p>'
    updated = stamp.astimezone(TZ).strftime("%b %-d, %Y at %-I:%M %p")
    data = _json_for_script([asdict(n) for n in nights])

    return TEMPLATE.format(
        listing=listing,
        updated=esc(updated),
        webcal=esc(webcal),
        gcal=esc(gcal),
        ics=esc(ics_url),
        data=data,
        posters=_json_for_script(posters or {}),
        count=sum(1 for n in nights if datetime.fromisoformat(n.end) >= stamp),
        style=STYLE,
        script=SCRIPT,
    )


def _json_for_script(obj: object) -> str:
    return json.dumps(obj).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


POSTER_SRC_RE = re.compile(r"^posters/[A-Za-z0-9_.-]+\.(?:jpe?g|png|webp)$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def load_posters(out: Path) -> dict:
    """Read posters/posters.json next to the site: one entry per month that has its poster.

    Each entry: {"src": "posters/2026-12.jpg", "first": "2026-11-29", "w": 1186, "h": 1524,
    "xs": [8 grid-line x positions], "ys": [row-line y positions]}, in the image's own pixels.
    A bad entry is skipped, so the page falls back to the plain grid for that month.
    """
    f = out / "posters" / "posters.json"
    if not f.exists():
        return {}
    try:
        raw = json.loads(f.read_text("utf-8"))
    except ValueError:
        print("posters.json could not be read; using the plain grid", file=sys.stderr)
        return {}
    good = {}
    for month, e in (raw.items() if isinstance(raw, dict) else []):
        try:
            ok = (MONTH_RE.match(month) and POSTER_SRC_RE.match(e["src"])
                  and (out / e["src"]).exists()
                  and datetime.strptime(e["first"], "%Y-%m-%d")
                  and len(e["xs"]) == 8 and len(e["ys"]) >= 5
                  and all(isinstance(v, (int, float)) for v in e["xs"] + e["ys"] + [e["w"], e["h"]]))
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok:
            print(f"posters.json: skipping {month!r}", file=sys.stderr)
            continue
        ver = hashlib.sha256((out / e["src"]).read_bytes()).hexdigest()[:8]
        good[month] = {"src": e["src"] + "?v=" + ver, "first": e["first"], "w": e["w"], "h": e["h"],
                       "xs": e["xs"], "ys": e["ys"]}
    return good


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>No Fun shows calendar</title>
<link rel="alternate" type="text/calendar" title="No Fun shows" href="{ics}">
<style>
{style}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="views" role="group" aria-label="View">
      <button type="button" data-view="month" aria-pressed="false">Month</button>
      <button type="button" data-view="list" aria-pressed="true">List</button>
    </div>
    <div class="sub">
      <span>Add to your calendar:</span>
      <a href="{webcal}" target="_top">iPhone / Mac / Outlook</a>
      <a href="{gcal}" target="_blank" rel="noopener">Google</a>
      <button type="button" id="copy" data-url="{ics}">Copy link</button>
    </div>
  </div>
  <div class="list">
{listing}
  </div>
  <div class="grid" id="grid"></div>
  <p class="foot">{count} upcoming nights from the No Fun shows page. Updated {updated}.</p>
</div>
<script id="data" type="application/json">{data}</script>
<script id="posters" type="application/json">{posters}</script>
<script>
{script}
</script>
</body>
</html>
"""

STYLE = r"""
:root { --bg:#000; --fg:#fff; --dim:#b8b8b8; --line:#2a2a2a; --cell:#0b0b0b; --accent:#e0251b; }
* { box-sizing:border-box; }
html,body { margin:0; background:var(--bg); color:var(--fg);
  font:16px/1.4 "Poppins","Helvetica Neue",Arial,sans-serif; }
a { color:inherit; }
.wrap { max-width:1100px; margin:0 auto; padding:16px; }
.top { display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:space-between; margin-bottom:8px; }
.views { display:flex; }
.views button, .sub a, .sub button, .navbtn { background:none; border:1px solid var(--fg); color:var(--fg);
  font:inherit; font-size:14px; padding:6px 12px; cursor:pointer; text-decoration:none; display:inline-block; }
.views button + button { border-left:0; }
.views button[aria-pressed="true"] { background:var(--fg); color:var(--bg); }
.sub { display:flex; flex-wrap:wrap; gap:6px; align-items:center; font-size:14px; }
.sub span { color:var(--dim); margin-right:2px; }
h2 { font-weight:400; font-size:24px; margin:28px 0 8px; border-bottom:1px solid var(--line); padding-bottom:6px; }
ol { list-style:none; margin:0; padding:0; }
.night { display:grid; grid-template-columns:54px 84px 1fr auto; gap:14px; align-items:center;
  padding:12px 0; border-bottom:1px solid var(--line); }
.date { text-align:center; line-height:1.1; }
.dow,.mon { display:block; font-size:12px; text-transform:uppercase; color:var(--dim); letter-spacing:.05em; }
.dom { display:block; font-size:26px; }
.flyer img, .noimg { width:84px; height:84px; object-fit:cover; display:block; background:#111; }
.noimg { display:flex; align-items:center; justify-content:center; font-size:32px; color:#444; }
h3 { font-size:17px; font-weight:500; margin:0 0 2px; }
h3 a { text-decoration:none; } h3 a:hover { text-decoration:underline; }
.when { margin:0; color:var(--dim); font-size:14px; }
.tag { display:inline-block; margin-top:4px; font-size:12px; font-weight:700; letter-spacing:.04em;
  border:1px solid var(--dim); padding:1px 6px; }
.btn { border:1px solid var(--fg); padding:8px 14px; text-decoration:none; font-size:14px; white-space:nowrap; }
.btn:hover { background:var(--fg); color:var(--bg); }

/* month grid */
.grid { display:none; }
body.month .list { display:none; } body.month .grid { display:block; }
.mnav { display:flex; align-items:center; justify-content:space-between; margin:20px 0 10px; }
.mnav h2 { border:0; margin:0; padding:0; }
.navbtn { font-size:20px; line-height:1; padding:6px 14px; }
.navbtn:disabled { opacity:.25; cursor:default; }
.cal { display:grid; grid-template-columns:repeat(7, minmax(0,1fr)); border-top:1px solid var(--line); border-left:1px solid var(--line); }
.dh { font-size:12px; color:var(--dim); text-transform:uppercase; letter-spacing:.05em; padding:6px;
  border-right:1px solid var(--line); border-bottom:1px solid var(--line); }
.cell { min-height:150px; padding:4px 4px 6px; border-right:1px solid var(--line); border-bottom:1px solid var(--line);
  background:var(--cell); display:flex; flex-direction:column; gap:4px; min-width:0; }
.cell.out { background:transparent; }
.cell.out .n { color:#3a3a3a; }
.cell.past { opacity:.45; }
.cell .n { font-size:13px; color:var(--dim); padding:1px 3px; align-self:flex-start; }
.cell.today .n { background:var(--accent); color:#fff; border-radius:3px; }
.ev { display:block; text-decoration:none; font-size:12px; line-height:1.25; min-width:0; }
.ev img { width:100%; aspect-ratio:4/5; max-height:150px; object-fit:cover; display:block; background:#111; margin-bottom:3px; }
.ev .t { color:var(--dim); display:block; }
.ev .tt { display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical; overflow:hidden; font-weight:500; }
.ev .tag { font-size:10px; margin-top:2px; padding:0 4px; }
.ev:hover .tt { text-decoration:underline; }
.span { display:block; font-size:11px; line-height:1.3; text-decoration:none; padding:2px 5px; background:#3a3a3a;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis; margin:0 -5px; min-height:18px; }
.span.s { margin-left:0; border-radius:3px 0 0 3px; }
.span.e { margin-right:0; border-radius:0 3px 3px 0; }
.span.closed { background:#4a1512; }
.daylist { display:none; }
/* a month with its poster: the poster is the calendar; tap a day to see its shows below */
.pwrap { position:relative; max-width:900px; margin:0 auto; line-height:0; }
.pwrap img { width:100%; height:auto; display:block; }
.hit { position:absolute; padding:0; margin:0; border:0; background:transparent; cursor:pointer; }
.hit:hover, .hit:focus-visible, .hit.sel { outline:3px solid var(--accent); outline-offset:-3px; background:rgba(224,37,27,.12); }
.hit.has::after { content:""; position:absolute; right:6%; bottom:7%; width:7px; height:7px; border-radius:50%;
  background:var(--accent); box-shadow:0 0 0 2px #fff; }
.grid.poster .daylist { display:block; max-width:900px; margin:0 auto; }
.grid.poster .mnav { max-width:900px; margin-left:auto; margin-right:auto; }
.daylist .night.was { opacity:.75; }
.daylist .none { color:var(--dim); font-size:14px; margin:8px 0 0; }
.list .night.gone, .list .month.gone { display:none; }
.daylist h3.dayhead { font-size:15px; color:var(--dim); font-weight:400; margin:16px 0 0; }
.foot { color:#777; font-size:12px; margin-top:20px; }

@media (max-width:640px) {
  .night { grid-template-columns:44px 64px 1fr; gap:10px; }
  .flyer img, .noimg { width:64px; height:64px; }
  .btn { grid-column:2 / 4; justify-self:start; padding:6px 12px; }
  .dom { font-size:22px; }
  /* phone month: compact grid, tap a day to see its shows below */
  .cell { min-height:52px; padding:3px; align-items:center; cursor:default; gap:2px; }
  .cell.has { cursor:pointer; }
  .cell .n { align-self:center; font-size:14px; }
  .cell .ev { display:none; }
  .cell.has:not(.only-span)::after { content:""; width:6px; height:6px; border-radius:50%; background:var(--fg); }
  .span { font-size:0; min-height:4px; padding:0; width:calc(100% + 6px); margin:0 -3px; }
  .span.s { margin-left:0; } .span.e { margin-right:0; }
  .cell.sel { outline:2px solid var(--fg); outline-offset:-2px; }
  .daylist { display:block; }
  .hit.has::after { width:5px; height:5px; }
}
"""

SCRIPT = r"""
(function () {
  var nights = JSON.parse(document.getElementById("data").textContent);
  var posters = JSON.parse(document.getElementById("posters").textContent || "{}");
  var NAMES = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
  var phone = window.matchMedia("(max-width:640px)");
  function tell() {
    parent.postMessage({ type: "nofun-cal-height", height: document.documentElement.scrollHeight }, "*");
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = text; return e; }
  function pad(n) { return String(n).padStart(2, "0"); }
  function key(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function day0(s) { return new Date(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)); }
  function clock(s) { var h = +s.slice(11, 13), m = s.slice(14, 16), ap = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12; return h + (m === "00" ? "" : ":" + m) + " " + ap; }
  // A past show links to its page on nofuntroy.com, not to tickets.
  function link(a, n) { a.href = (Date.parse(n.end) < Date.now() ? null : n.ticket_url) || n.page_url;
    a.target = "_blank"; a.rel = "noopener"; }

  // Today at the venue, not wherever the reader is.
  var today;
  try { today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York",
          year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()); }
  catch (e) { today = key(new Date()); }

  // A listing that runs past the next day (a closure, a run of nights) shows as a bar across its days.
  var byDay = {}, lastM = 0, earliestM = Infinity;
  function put(k, n) { (byDay[k] = byDay[k] || []).push(n); }
  nights.forEach(function (n) {
    n.multi = (Date.parse(n.end) - Date.parse(n.start)) / 36e5 > 30;
    n.closed = /closed/i.test(n.title);
    var s = day0(n.start), e = n.multi ? day0(n.end) : s;
    for (var d = new Date(s); d <= e; d.setDate(d.getDate() + 1)) put(key(d), n);
    lastM = Math.max(lastM, e.getFullYear() * 12 + e.getMonth());
    earliestM = Math.min(earliestM, s.getFullYear() * 12 + s.getMonth());
  });
  var firstM = +today.slice(0, 4) * 12 + (+today.slice(5, 7) - 1);
  if (lastM < firstM) lastM = firstM;
  var cur = firstM, selected = null;
  // Months that only hold past shows can be paged back to as well.
  if (earliestM < firstM) firstM = earliestM;

  function render() {
    var grid = document.getElementById("grid"); grid.textContent = "";
    var y = Math.floor(cur / 12), mo = cur % 12;
    var nav = el("div", "mnav");
    var prev = el("button", "navbtn", "‹"), next = el("button", "navbtn", "›");
    prev.type = next.type = "button";
    prev.setAttribute("aria-label", "Previous month"); next.setAttribute("aria-label", "Next month");
    prev.disabled = cur <= firstM; next.disabled = cur >= lastM;
    prev.onclick = function () { cur--; selected = null; render(); };
    next.onclick = function () { cur++; selected = null; render(); };
    nav.appendChild(prev); nav.appendChild(el("h2", null, NAMES[mo] + " " + y)); nav.appendChild(next);
    grid.appendChild(nav);
    var P = posters[y + "-" + pad(mo + 1)];
    grid.classList.toggle("poster", !!P);
    if (P) { renderPoster(grid, P, y, mo); return; }

    var cal = el("div", "cal");
    DOW.forEach(function (d) { cal.appendChild(el("div", "dh", d)); });
    var first = new Date(y, mo, 1), lastDay = new Date(y, mo + 1, 0).getDate();
    var cells = Math.ceil((first.getDay() + lastDay) / 7) * 7;
    var day = new Date(y, mo, 1 - first.getDay()), firstShowDay = null;
    for (var i = 0; i < cells; i++) {
      var k = key(day), inMonth = day.getMonth() === mo;
      var c = el("div", "cell" + (inMonth ? "" : " out") + (k < today ? " past" : "") + (k === today ? " today" : ""));
      c.dataset.day = k;
      c.appendChild(el("span", "n", String(day.getDate())));
      var list = inMonth ? (byDay[k] || []) : [];
      list.filter(function (n) { return n.multi; }).forEach(function (n) {
        var sp = el("a", "span" + (n.closed ? " closed" : "")); link(sp, n); sp.title = n.title;
        var sk = n.start.slice(0, 10), ek = n.end.slice(0, 10);
        if (k === sk) sp.className += " s";
        if (k === ek) sp.className += " e";
        sp.textContent = (k === sk || day.getDay() === 0 || day.getDate() === 1) ? n.title : " ";
        c.appendChild(sp);
      });
      list.filter(function (n) { return !n.multi; }).forEach(function (n) {
        var a = el("a", "ev"); link(a, n);
        if (n.image) { var im = el("img"); im.src = n.image + "?format=300w"; im.alt = ""; im.loading = "lazy";
          a.appendChild(im); }
        a.appendChild(el("span", "t", clock(n.start)));
        a.appendChild(el("span", "tt", n.title));
        if (n.label) a.appendChild(el("span", "tag", n.label));
        c.appendChild(a);
      });
      if (list.length) {
        c.className += " has";
        if (list.every(function (n) { return n.multi; })) c.className += " only-span";
        if (!firstShowDay && k >= today) firstShowDay = k;
        c.addEventListener("click", function (ev) {
          if (!phone.matches) return;
          ev.preventDefault(); selected = this.dataset.day; showDay();
        });
      }
      cal.appendChild(c); day.setDate(day.getDate() + 1);
    }
    grid.appendChild(cal);
    grid.appendChild(el("div", "daylist"));
    if (!selected) selected = firstShowDay;
    showDay();
  }

  // The month's own poster, with a tap area over each day box.
  function renderPoster(grid, P, y, mo) {
    var wrap = el("div", "pwrap"), im = el("img");
    im.src = P.src; im.width = P.w; im.height = P.h;
    im.alt = "No Fun " + NAMES[mo] + " " + y + " calendar poster";
    im.addEventListener("load", tell); wrap.appendChild(im);
    var d0 = day0(P.first), n = 0, firstShow = null;
    for (var r = 0; r < P.ys.length - 1; r++) for (var c = 0; c < 7; c++, n++) {
      var d = new Date(d0); d.setDate(d0.getDate() + n);
      var k = key(d), list = byDay[k] || [];
      var b = el("button", "hit" + (list.length ? " has" : "")); b.type = "button"; b.dataset.day = k;
      b.style.left = (P.xs[c] / P.w * 100) + "%"; b.style.width = ((P.xs[c + 1] - P.xs[c]) / P.w * 100) + "%";
      b.style.top = (P.ys[r] / P.h * 100) + "%"; b.style.height = ((P.ys[r + 1] - P.ys[r]) / P.h * 100) + "%";
      b.setAttribute("aria-label", NAMES[d.getMonth()] + " " + d.getDate() +
        (list.length ? ": " + list.map(function (x) { return x.title; }).join("; ") : ""));
      b.addEventListener("click", function () {
        selected = this.dataset.day; showDay();
        var box = document.querySelector(".daylist");
        if (box && box.scrollIntoView && phone.matches) box.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
      if (!firstShow && list.length && k >= today && d.getMonth() === mo) firstShow = k;
      wrap.appendChild(b);
    }
    grid.appendChild(wrap);
    grid.appendChild(el("div", "daylist"));
    if (!selected) selected = firstShow;
    showDay();
  }

  // Phones: the grid is too narrow for flyers, so the chosen day's shows appear under it.
  function showDay() {
    var grid = document.getElementById("grid"), box = grid.querySelector(".daylist");
    grid.querySelectorAll(".sel").forEach(function (c) { c.classList.remove("sel"); });
    box.textContent = "";
    if (selected) {
      var c = grid.querySelector('[data-day="' + selected + '"]');
      if (c) c.classList.add("sel");
      var d = day0(selected);
      box.appendChild(el("h3", "dayhead", DOW[d.getDay()] + ", " + NAMES[d.getMonth()] + " " + d.getDate()));
      var ol = el("ol");
      (byDay[selected] || []).forEach(function (n) {
        var li = document.querySelector('.list .night[data-uid="' + CSS.escape(n.uid) + '"]');
        if (!li) return;
        li = li.cloneNode(true);
        if (Date.parse(n.end) < Date.now()) {
          li.classList.remove("gone"); li.classList.add("was");
          var b = li.querySelector(".btn");
          if (b) { b.href = n.page_url; b.textContent = "Details"; }
          var w = li.querySelector(".when"); if (w) w.textContent = "Past show · " + w.textContent;
        }
        ol.appendChild(li);
      });
      box.appendChild(ol);
      if (!ol.childNodes.length) box.appendChild(el("p", "none", "Nothing is listed on nofuntroy.com for this night."));
    }
    tell();
  }

  function setView(v) {
    var month = v === "month";
    if (month && !document.getElementById("grid").childNodes.length) render();
    document.body.classList.toggle("month", month);
    document.querySelectorAll(".views button").forEach(function (x) {
      x.setAttribute("aria-pressed", String(x.dataset.view === v)); });
    tell();
  }
  document.querySelectorAll(".views button").forEach(function (b) {
    b.addEventListener("click", function () { setView(b.dataset.view); });
  });
  // The page may be days old, so nights that have already ended drop out of the list (the grid keeps them, dimmed).
  var now = Date.now();
  document.querySelectorAll(".list .night").forEach(function (li) {
    if (Date.parse(li.dataset.end) < now) li.classList.add("gone"); });
  document.querySelectorAll(".list .month").forEach(function (sec) {
    if (!sec.querySelector(".night:not(.gone)")) sec.classList.add("gone"); });

  // ?view=month or ?view=list picks the opening view; otherwise month on wide screens, list on phones.
  var asked = (location.search.match(/[?&]view=(month|list)/) || [])[1];
  // A month with its poster opens on the poster everywhere, phones included.
  var hasPoster = !!posters[today.slice(0, 7)];
  setView(asked || (hasPoster || !phone.matches ? "month" : "list"));

  var copy = document.getElementById("copy");
  copy.addEventListener("click", function () {
    var url = copy.dataset.url;
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject())
      .then(function () { copy.textContent = "Copied"; },
            function () { window.prompt("Calendar link:", url); });
  });
  if (window.ResizeObserver) new ResizeObserver(tell).observe(document.body);
  addEventListener("load", tell); tell();
})();
"""


# ---------------------------------------------------------------- main


def write_site(nights: list[Night], out: Path, site_url: str, force: bool,
               now: datetime | None = None) -> bool:
    """Write the three files; return False when the nights are unchanged."""
    now = now or datetime.now(tz=TZ)
    out.mkdir(parents=True, exist_ok=True)
    new = digest(nights)
    # A change to the page's design also counts, so a new layout goes out even on a quiet day.
    posters = load_posters(out)
    look = hashlib.sha256((TEMPLATE + STYLE + SCRIPT + json.dumps(posters, sort_keys=True)).encode("utf-8")).hexdigest()[:12]
    old_file = out / "events.json"
    if not force and old_file.exists():
        try:
            old = json.loads(old_file.read_text("utf-8"))
            if old.get("digest") == new and old.get("look") == look:
                return False
        except ValueError:
            pass
    (out / "index.html").write_text(build_html(nights, site_url, now, posters), "utf-8")
    (out / "calendar.ics").write_bytes(build_ics(nights, now).encode("utf-8"))
    old_file.write_text(json.dumps({
        "digest": new, "look": look, "generated": now.isoformat(), "source": FEED_URL,
        "nights": [asdict(n) for n in nights]}, indent=1, ensure_ascii=False) + "\n", "utf-8")
    (out / ".nojekyll").write_text("")
    return True


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--feed", help="read a saved feed JSON file instead of the live feed")
    p.add_argument("--out", type=Path, default=ROOT / "docs")
    p.add_argument("--site-url", default=SITE_URL, help="where the Pages site is served")
    p.add_argument("--force", action="store_true")
    a = p.parse_args(argv)
    try:
        feed = json.loads(Path(a.feed).read_text("utf-8")) if a.feed else fetch_feed(FEED_URL)
    except Exception as exc:  # keep the last good site; fail loudly
        print(f"could not read the shows list: {exc}", file=sys.stderr)
        return 2
    if not a.feed and not feed.get("past"):
        # The plain feed may list upcoming nights only; Squarespace's past view lists the recent ones.
        try:
            past = fetch_feed(FEED_URL + "&view=past")
            feed["past"] = past.get("past") or past.get("items") or []
        except Exception as exc:  # past shows are a nice-to-have; never fail the build
            print(f"could not read past shows: {exc}", file=sys.stderr)
    print(f"feed: {len(feed.get('upcoming') or [])} upcoming, {len(feed.get('past') or [])} past listed")
    nights = nights_from_feed(feed)
    if not (feed.get("upcoming") or []) and not a.force:
        print("the shows list had no upcoming nights; keeping the last build", file=sys.stderr)
        return 3
    changed = write_site(nights, a.out, a.site_url, a.force)
    print(f"{len(nights)} nights, {'written' if changed else 'unchanged'} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
