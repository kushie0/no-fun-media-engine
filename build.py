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
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

FEED_URL = "https://www.nofuntroy.com/events?format=json"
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


def nights_from_feed(feed: dict) -> list[Night]:
    out = []
    for ev in feed.get("upcoming") or []:
        if not isinstance(ev, dict):
            continue
        start, end = to_local(ev.get("startDate")), to_local(ev.get("endDate"))
        title = " ".join(str(ev.get("title") or "").split())
        if not start or not title:
            continue
        if not end or end < start:
            end = start
        full = str(ev.get("fullUrl") or "")
        page = SHOWS_BASE + full if full.startswith("/") else SHOWS_BASE + "/events"
        image = ev.get("assetUrl")
        if not (isinstance(image, str) and image.startswith("https://images.squarespace-cdn.com/")):
            image = None
        out.append(Night(
            uid=f"{ev.get('id') or hashlib.sha1(full.encode()).hexdigest()[:24]}@nofuntroy.com",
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


def build_html(nights: list[Night], site_url: str, stamp: datetime) -> str:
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
                f'<li class="night" data-day="{s.strftime("%Y-%m-%d")}">'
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
    data = json.dumps([asdict(n) for n in nights]).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    return TEMPLATE.format(
        listing=listing,
        updated=esc(updated),
        webcal=esc(webcal),
        gcal=esc(gcal),
        ics=esc(ics_url),
        data=data,
        count=len(nights),
    )


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>No Fun shows calendar</title>
<link rel="alternate" type="text/calendar" title="No Fun shows" href="{ics}">
<style>
:root {{ --bg:#000; --fg:#fff; --dim:#b8b8b8; --line:#2a2a2a; --accent:#e0251b; }}
* {{ box-sizing:border-box; }}
html,body {{ margin:0; background:var(--bg); color:var(--fg);
  font:16px/1.4 "Poppins","Helvetica Neue",Arial,sans-serif; }}
a {{ color:inherit; }}
.wrap {{ max-width:960px; margin:0 auto; padding:16px; }}
.top {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:space-between; margin-bottom:8px; }}
.views button, .sub a, .sub button {{ background:none; border:1px solid var(--fg); color:var(--fg);
  font:inherit; font-size:14px; padding:6px 12px; cursor:pointer; text-decoration:none; display:inline-block; }}
.views button[aria-pressed="true"] {{ background:var(--fg); color:var(--bg); }}
.sub {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; font-size:14px; }}
.sub span {{ color:var(--dim); margin-right:2px; }}
h2 {{ font-weight:400; font-size:24px; margin:28px 0 8px; border-bottom:1px solid var(--line); padding-bottom:6px; }}
ol {{ list-style:none; margin:0; padding:0; }}
.night {{ display:grid; grid-template-columns:54px 84px 1fr auto; gap:14px; align-items:center;
  padding:12px 0; border-bottom:1px solid var(--line); }}
.date {{ text-align:center; line-height:1.1; }}
.dow,.mon {{ display:block; font-size:12px; text-transform:uppercase; color:var(--dim); letter-spacing:.05em; }}
.dom {{ display:block; font-size:26px; }}
.flyer img, .noimg {{ width:84px; height:84px; object-fit:cover; display:block; background:#111; }}
.noimg {{ display:flex; align-items:center; justify-content:center; font-size:32px; color:#444; }}
h3 {{ font-size:17px; font-weight:500; margin:0 0 2px; }}
h3 a {{ text-decoration:none; }} h3 a:hover {{ text-decoration:underline; }}
.when {{ margin:0; color:var(--dim); font-size:14px; }}
.tag {{ display:inline-block; margin-top:4px; font-size:12px; font-weight:700; letter-spacing:.04em;
  border:1px solid var(--dim); padding:1px 6px; }}
.btn {{ border:1px solid var(--fg); padding:8px 14px; text-decoration:none; font-size:14px; white-space:nowrap; }}
.btn:hover {{ background:var(--fg); color:var(--bg); }}
.grid {{ display:none; }}
.cal {{ width:100%; border-collapse:collapse; table-layout:fixed; margin-bottom:8px; }}
.cal th {{ font-size:12px; color:var(--dim); font-weight:400; text-transform:uppercase; padding:4px; }}
.cal td {{ border:1px solid var(--line); vertical-align:top; height:110px; padding:4px; font-size:12px; }}
.cal td.out {{ background:#0a0a0a; color:#444; }}
.cal .n {{ color:var(--dim); }}
.cal a {{ display:block; margin-top:3px; text-decoration:none; line-height:1.2; overflow:hidden;
  display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical; }}
.cal a:hover {{ text-decoration:underline; }}
.cal img {{ width:100%; height:48px; object-fit:cover; display:block; margin-top:3px; }}
body.month .list {{ display:none; }} body.month .grid {{ display:block; }}
.foot {{ color:#777; font-size:12px; margin-top:20px; }}
@media (max-width:600px) {{
  .night {{ grid-template-columns:44px 64px 1fr; gap:10px; }}
  .flyer img, .noimg {{ width:64px; height:64px; }}
  .btn {{ grid-column:2 / 4; justify-self:start; padding:6px 12px; }}
  .dom {{ font-size:22px; }}
  .views {{ display:none; }} body.month .list {{ display:block; }} body.month .grid {{ display:none; }}
}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="views" role="group" aria-label="View">
      <button type="button" data-view="list" aria-pressed="true">List</button>
      <button type="button" data-view="month" aria-pressed="false">Month</button>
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
<script>
(function () {{
  var nights = JSON.parse(document.getElementById("data").textContent);
  function tell() {{
    parent.postMessage({{ type: "nofun-cal-height", height: document.documentElement.scrollHeight }}, "*");
  }}
  function el(tag, cls, text) {{ var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = text; return e; }}
  function buildGrid() {{
    var grid = document.getElementById("grid"); if (grid.childNodes.length) return;
    var byDay = {{}};
    nights.forEach(function (n) {{ var d = n.start.slice(0, 10); (byDay[d] = byDay[d] || []).push(n); }});
    var months = [];
    nights.forEach(function (n) {{ var m = n.start.slice(0, 7); if (months.indexOf(m) < 0) months.push(m); }});
    var names = ["January","February","March","April","May","June","July","August","September","October","November","December"];
    months.forEach(function (m) {{
      var y = +m.slice(0, 4), mo = +m.slice(5, 7) - 1;
      grid.appendChild(el("h2", null, names[mo] + " " + y));
      var t = el("table", "cal"), head = el("tr");
      ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"].forEach(function (d) {{ head.appendChild(el("th", null, d)); }});
      t.appendChild(head);
      var first = new Date(y, mo, 1), day = new Date(y, mo, 1 - first.getDay());
      for (var w = 0; w < 6; w++) {{
        var tr = el("tr");
        for (var i = 0; i < 7; i++) {{
          var td = el("td", day.getMonth() === mo ? "" : "out");
          td.appendChild(el("span", "n", String(day.getDate())));
          var key = day.getFullYear() + "-" + String(day.getMonth() + 1).padStart(2, "0") + "-" +
                    String(day.getDate()).padStart(2, "0");
          if (day.getMonth() === mo) (byDay[key] || []).forEach(function (n) {{
            if (n.image) {{ var im = el("img"); im.src = n.image + "?format=300w"; im.alt = ""; im.loading = "lazy";
              td.appendChild(im); }}
            var a = el("a", null, n.title); a.href = n.ticket_url || n.page_url;
            a.target = "_blank"; a.rel = "noopener"; td.appendChild(a);
          }});
          tr.appendChild(td); day.setDate(day.getDate() + 1);
        }}
        t.appendChild(tr);
        if (day.getMonth() !== mo) break;
      }}
      grid.appendChild(t);
    }});
  }}
  document.querySelectorAll(".views button").forEach(function (b) {{
    b.addEventListener("click", function () {{
      var month = b.dataset.view === "month";
      if (month) buildGrid();
      document.body.classList.toggle("month", month);
      document.querySelectorAll(".views button").forEach(function (x) {{
        x.setAttribute("aria-pressed", String(x === b)); }});
      tell();
    }});
  }});
  var copy = document.getElementById("copy");
  copy.addEventListener("click", function () {{
    var url = copy.dataset.url;
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject())
      .then(function () {{ copy.textContent = "Copied"; }},
            function () {{ window.prompt("Calendar link:", url); }});
  }});
  if (window.ResizeObserver) new ResizeObserver(tell).observe(document.body);
  addEventListener("load", tell); tell();
}})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- main


def write_site(nights: list[Night], out: Path, site_url: str, force: bool,
               now: datetime | None = None) -> bool:
    """Write the three files; return False when the nights are unchanged."""
    now = now or datetime.now(tz=TZ)
    out.mkdir(parents=True, exist_ok=True)
    new = digest(nights)
    old_file = out / "events.json"
    if not force and old_file.exists():
        try:
            if json.loads(old_file.read_text("utf-8")).get("digest") == new:
                return False
        except ValueError:
            pass
    (out / "index.html").write_text(build_html(nights, site_url, now), "utf-8")
    (out / "calendar.ics").write_bytes(build_ics(nights, now).encode("utf-8"))
    old_file.write_text(json.dumps({
        "digest": new, "generated": now.isoformat(), "source": FEED_URL,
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
    nights = nights_from_feed(feed)
    if not nights and not a.force:
        print("the shows list had no upcoming nights; keeping the last build", file=sys.stderr)
        return 3
    changed = write_site(nights, a.out, a.site_url, a.force)
    print(f"{len(nights)} nights, {'written' if changed else 'unchanged'} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
