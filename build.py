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
import concurrent.futures
import difflib
import hashlib
import html
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calendar_picks  # noqa: E402  (the review page's picks file; a copy of the engine's reader)
import show_pages  # noqa: E402

FEED_URL = "https://www.nofuntroy.com/events?format=json"
# Past nights older than this are left out, even if the feed still lists them.
PAST_DAYS = 120
SHOWS_BASE = "https://www.nofuntroy.com"
# Test home: the gh-pages branch of the public no-fun-media-engine repo.
# When the calendar moves to its own repo, change this (or pass --site-url).
SITE_URL = "https://kushie0.github.io/no-fun-media-engine/"
# 2026-12-27: the show pages (shows/*.html) carry the address above, which is not one to hand out. False: they are still
# made and links already sent keep working, but the calendar and the sitemap don't lead to them. True brings all of it back.
SHOW_PAGE_LINKS = False
TZ = ZoneInfo("America/New_York")
CAL_NAME = "No Fun shows"
ROOT = Path(__file__).resolve().parent
CARD_WIDTH_PX = 340
POSTER_COLUMN_PX = 152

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
    poster: str | None = None  # the poster picked on the review page, served from posters/
    big: bool = False  # pricier, sold out or much liked: its flyer is drawn a little bigger
    price: int | None = None  # highest ticket price known, in dollars: the listing's own label or popular.json
    doors: str | None = None  # "Doors 7 PM", from the Eventbrite listing
    age: str | None = None  # "21+" only; every other age limit stays off the card
    about: str | None = None  # Eventbrite's short description
    sold_out: bool = False  # Eventbrite says sold out
    prices: list[float] = field(default_factory=list)  # Eventbrite's prices to the cent, low first (what the buyer pays, fee included)
    poster_w: int | None = None  # picked GitHub poster pixel width/height (real aspect ratio for the card box)
    poster_h: int | None = None
    image_w: int | None = None  # Squarespace feed image pixel width/height
    image_h: int | None = None
    small: str | None = None  # the picked poster at card size, what the page shows; None = show `poster`
    venue: str | None = None  # where it is when not at No Fun: "Hangar on the Hudson, 675 River St, Troy, NY"
    page: str | None = None  # its own page, shows/<date>-<title>.html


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


def doors_text(value: object) -> str | None:
    """Eventbrite's door time ("2027-02-07T15:00:00-05:00", venue local) as "Doors 3 PM"."""
    m = re.match(r"\d{4}-\d{2}-\d{2}T(\d{2}):(\d{2})", str(value or ""))
    if not m:
        return None
    t = datetime(2000, 1, 1, int(m.group(1)), int(m.group(2))).strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    return f"Doors {t}"


def eventbrite_fields(data: object) -> dict | None:
    """The card's facts from one Eventbrite page's embedded __NEXT_DATA__ JSON."""
    if not isinstance(data, dict):
        return None
    page = (data.get("props") or {}).get("pageProps") or {}
    ctx = page.get("context") if isinstance(page, dict) else None
    if not isinstance(ctx, dict):
        return None
    basic = ctx.get("basicInfo") or {}
    high = (ctx.get("goodToKnow") or {}).get("highlights") or {}
    status = (ctx.get("salesStatus") or {}).get("salesStatus")
    age = high.get("ageRestriction")
    about = " ".join(str(basic.get("summary") or "").split())
    return {
        "doors": doors_text(high.get("doorTime")),
        "age": "21+" if isinstance(age, str) and "21" in age else None,
        "about": about[:280] or None,
        "sold_out": status == "sold_out",
        "prices": offer_prices(ctx),
        "start": _eb_local_start(basic.get("startDate")),
    }


def _eb_local_start(value: object) -> str | None:
    """Eventbrite's startDate: {"local": "2026-12-20T19:00:00", ...} (venue local time)."""
    local = value.get("local") if isinstance(value, dict) else value
    return local if isinstance(local, str) and re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", local) else None


def offer_prices(ctx: dict) -> list[float]:
    """Eventbrite's offer prices (the page's own offer data, fee included, as checkout shows them), to the cent, low first."""
    out: list[float] = []
    for o in (ctx.get("seo") or {}).get("offersSchema") or []:
        if not isinstance(o, dict):
            continue
        for k in ("lowPrice", "highPrice"):
            try:
                p = round(float(o.get(k)), 2)
            except (TypeError, ValueError):
                continue
            if p > 0 and p not in out:
                out.append(p)
    return sorted(out)


def money(x: float) -> str:
    """$18.73 as it is; a whole amount shows without cents ($15)."""
    return f"${x:.0f}" if abs(x - round(x)) < 1e-9 else f"${x:.2f}"


def same_words(a: str, b: str) -> bool:
    """A summary that is the title again, give or take case, spacing, punctuation and small wording
    ("&", "+", "w/" count the same as "and" and "with"). Near-identical text is dropped."""
    def norm(x: str) -> str:
        x = x.lower().replace("&", " and ").replace("+", " and ").replace("w/", " with ")
        return re.sub(r"[^a-z0-9]+", "", x)
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    return na == nb or difflib.SequenceMatcher(None, na, nb).ratio() >= 0.9


def eventbrite_details(url: str) -> dict | None:
    """Read one public Eventbrite listing; None when it can't be read (the last values are kept)."""
    try:
        out = subprocess.run(
            ["curl", "-sSL", "--fail", "--max-time", "40", "-A", "Mozilla/5.0 (compatible; nofun-calendar-builder)", url],
            capture_output=True, check=True,
        ).stdout.decode("utf-8", "ignore")
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', out, re.S)
        return eventbrite_fields(json.loads(m.group(1))) if m else None
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None


def organizer_page() -> dict | None:
    """The organizer page's embedded data (pageProps), or None when it can't be read."""
    try:
        out = subprocess.run(
            ["curl", "-sSL", "--fail", "--max-time", "40", "-A", "Mozilla/5.0 (compatible; nofun-calendar-builder)", ORGANIZER_URL],
            capture_output=True, check=True,
        ).stdout.decode("utf-8", "ignore")
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', out, re.S)
        return json.loads(m.group(1))["props"]["pageProps"] if m else None
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        return None


def organizer_nights(page: dict | None) -> list[Night]:
    """Eventbrite's own upcoming listings, as nights (its times are the ticketed times)."""
    out: list[Night] = []
    for e in (page or {}).get("upcomingEvents") or []:
        if not isinstance(e, dict) or e.get("is_cancelled"):
            continue
        name = " ".join(str(e.get("name") or "").split())
        url = str(e.get("url") or "")
        try:
            start = datetime.fromisoformat(f"{e.get('start_date')}T{e.get('start_time') or '00:00:00'}").replace(tzinfo=TZ)
        except (TypeError, ValueError):
            continue
        try:
            end = datetime.fromisoformat(f"{e.get('end_date') or e.get('start_date')}T{e.get('end_time') or e.get('start_time')}").replace(tzinfo=TZ)
        except (TypeError, ValueError):
            end = start + timedelta(hours=4)
        if end < start:
            end = start + timedelta(hours=4)
        if not name or not url.startswith("https://www.eventbrite.com/e/"):
            continue
        # The flyer stays the feed's: the popup and thumbnails are built for the Squarespace CDN.
        out.append(Night(uid=f"eb-{e.get('id')}@eventbrite", title=name, start=start.isoformat(),
                         end=end.isoformat(), page_url=url, ticket_url=url, label=None, image=None))
    return out


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", title.lower().replace("w/", "with"))} - {
        "the", "and", "with", "presents", "presented", "live", "fun", "nofun", "night", "show", "at", "hangar"}


def _same_show(a: Night, b: Night) -> bool:
    """Same local day, and the same listing link, or titles that share most of their words."""
    if datetime.fromisoformat(a.start).date() != datetime.fromisoformat(b.start).date():
        return False
    if a.ticket_url and b.ticket_url and a.ticket_url.split("?")[0] == b.ticket_url.split("?")[0]:  # ?aff= tags differ per page
        return True
    wa, wb = _words(a.title), _words(b.title)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


def _find(nights: list[Night], n: Night) -> Night | None:
    hits = [m for m in nights if _same_show(m, n)]
    return hits[0] if len(hits) == 1 else None


def merge_sources(eventbrite: list[Night], feed: list[Night], extra: list[Night]) -> list[Night]:
    """One list of nights, in the priority Eventbrite, then the Squarespace feed, then Instagram (extra_nights.json).
    The feed's record is the base (its uid and page link keep the poster picks working). Eventbrite overlays its
    title, times and ticket link. Instagram fills only what neither source has. A show only one source lists is added."""
    out = [Night(**asdict(n)) for n in feed]
    for e in eventbrite:
        m = _find(out, e)
        if m is None:
            out.append(e)
            continue
        m.title, m.start, m.end = e.title, e.start, e.end
        m.ticket_url = e.ticket_url or m.ticket_url
    for g in extra:
        m = _find(out, g)
        if m is None:
            out.append(g)
            continue
        m.label = m.label or g.label
        m.ticket_url = m.ticket_url or g.ticket_url
        m.image = m.image or g.image
        m.poster = m.poster or g.poster
        m.venue = m.venue or g.venue
    out.sort(key=lambda n: (n.start, n.title))
    return out


def add_eventbrite_details(nights: list[Night], previous: dict[str, dict], now: datetime) -> None:
    """Upcoming shows with an Eventbrite listing get its doors, 21+ and sold-out facts and its short description.
    A listing that can't be read this time keeps the values from the last build (previous, by uid)."""
    for n in nights:
        if not n.ticket_url:
            continue
        got = eventbrite_details(n.ticket_url) if datetime.fromisoformat(n.end) >= now else None
        if got is None:
            got = previous.get(n.uid)
        if not got:
            continue
        apply_eventbrite(n, got)


def _local_date(value: object) -> object | None:
    """Local venue date of an ISO timestamp; aware values are converted to TZ, naive ones are already local."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return (dt.astimezone(TZ) if dt.tzinfo else dt).date()


def apply_eventbrite(n: Night, got: dict) -> None:
    """Copy one Eventbrite reading onto a night. Eventbrite's start time replaces the listing's when it is on
    the same day (the end keeps the listing's length), so the card and the calendar use the ticketed time.
    A reading whose local start date is another day is for a different night: clear the ticket link and skip
    every Eventbrite fact so the wrong event never shows its link, price, sold-out, doors or description."""
    eb = got.get("start")
    eb_date = _local_date(eb)
    night_date = _local_date(n.start)
    if eb_date is not None and night_date is not None and eb_date != night_date:
        n.ticket_url = None
        print(f"Eventbrite date {eb_date} does not match night {night_date} ({n.title}); clearing ticket link")
        return
    n.doors, n.age, n.about = got.get("doors"), got.get("age"), got.get("about")
    if n.about and same_words(n.about, n.title):
        n.about = None
    n.sold_out = bool(got.get("sold_out"))
    n.prices = [float(p) for p in got.get("prices") or []]
    if n.prices:
        n.price = max(n.prices)  # the popup's poster width follows the same price
    eb = got.get("start")
    if eb:
        try:
            eb_start = datetime.fromisoformat(eb).replace(tzinfo=TZ)
        except ValueError:
            return
        try:
            old_start, old_end = datetime.fromisoformat(n.start), datetime.fromisoformat(n.end)
        except ValueError:
            return
        if eb_start.date() == old_start.date() and eb_start != old_start:
            n.start = eb_start.isoformat()
            n.end = (eb_start + (old_end - old_start)).isoformat()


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


def in_feed(nights: list[Night], now: datetime) -> list[Night]:
    """What the subscription feed holds (Hunter 2026-12-28): everything from yesterday on, by the Eastern day a night ends.
    The page keeps its past nights."""
    yesterday = (now.astimezone(TZ) - timedelta(days=1)).date()
    return [n for n in nights if datetime.fromisoformat(n.end).astimezone(TZ).date() >= yesterday]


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
            f"LOCATION:{_ics_escape(n.venue or show_pages.VENUE)}",
            f"URL:{n.ticket_url or n.page_url}",
            f"DESCRIPTION:{_ics_escape(chr(10).join(desc))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


# ---------------------------------------------------------------- html


def build_html(nights: list[Night], site_url: str, stamp: datetime,
               posters: dict | None = None, closed_days: list[str] | None = None) -> str:
    esc = html.escape
    ics_url = site_url.rstrip("/") + "/calendar.ics"
    webcal = "webcal://" + ics_url.split("://", 1)[1]
    gcal = "https://calendar.google.com/calendar/r?cid=" + urllib.parse.quote(webcal, safe="")

    data = _json_for_script([asdict(n) if SHOW_PAGE_LINKS else {**asdict(n), "page": None} for n in nights])

    return TEMPLATE.format(
        webcal=esc(webcal),
        gcal=esc(gcal),
        ics=esc(ics_url),
        data=data,
        posters=_json_for_script(posters or {}),
        closed=_json_for_script(load_closed_days() if closed_days is None else sorted(set(closed_days))),
        style=STYLE,
        script=SCRIPT,
    )


# ---------------------------------------------------------------- closed days

CLOSED_DAYS = ROOT / "closed_days.json"
CLOSED_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def load_closed_days(path: Path | None = None) -> list[str]:
    """Days the venue is closed with no listing to say so (closed_days.json: ["YYYY-MM-DD", ...])."""
    path = Path(path) if path else CLOSED_DAYS
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    return sorted({d for d in raw if isinstance(d, str) and CLOSED_DAY_RE.match(d)})


# ---------------------------------------------------------------- extra nights

EXTRA_NIGHTS = ROOT / "extra_nights.json"
# No Fun's Eventbrite organizer page: its upcoming listings (the first 12 of the list).
ORGANIZER_URL = "https://www.eventbrite.com/o/nofun-troy-ny-36981872593"


def load_extra_nights(path: Path | None = None) -> list[Night]:
    """Nights confirmed outside the Squarespace feed (extra_nights.json), in the feed's shape."""
    path = Path(path) if path else EXTRA_NIGHTS
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    out: list[Night] = []
    for item in raw.get("nights") or []:
        try:
            out.append(Night(
                uid=str(item["uid"]), title=str(item["title"]), start=str(item["start"]),
                end=str(item["end"]), page_url=str(item["page_url"]),
                ticket_url=item.get("ticket_url"), label=item.get("label"),
                image=item.get("image"), poster=item.get("poster"), venue=item.get("venue"),
                big=bool(item.get("big", False)),
                price=item.get("price") if isinstance(item.get("price"), int) else None,
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return out


# ---------------------------------------------------------------- picked posters

BIG_PRICE = 20   # dollars: a ticket at or above this is a pricier show
BIG_LIKES = 200  # likes on the show's Instagram post
SOLD_OUT_RE = re.compile(r"sold[\s-]*out", re.I)
PRICE_RE = re.compile(r"\$\s?(\d+)")


def listing_id(page_url: str) -> str:
    """The last part of a show's nofuntroy.com page address, which the picks file keys on."""
    tail = page_url.rstrip("/").rsplit("/", 1)[-1]
    return "" if tail == "events" else tail


def apply_picks(nights: list[Night], out: Path) -> None:
    """Use the poster picked on the review page (posters/picks.json) for each listing, and mark the
    bigger shows from posters/popular.json and the listing itself.

    A listing picked as "no poster" shows none. A listing nobody has picked keeps the flyer from
    nofuntroy.com, so the calendar never loses a picture it showed before picks existed.
    """
    picks = calendar_picks.load(out / "posters" / "picks.json")
    try:
        popular = json.loads((out / "posters" / "popular.json").read_text("utf-8"))
        popular = popular if isinstance(popular, dict) else {}
    except (OSError, ValueError):
        popular = {}
    per_night: dict[str, int] = {}
    for n in nights:
        per_night[n.start[:10]] = per_night.get(n.start[:10], 0) + 1
    matched: set[str] = set()
    for n in nights:
        night, lid = n.start[:10], listing_id(n.page_url)
        keys = [calendar_picks.key(night, lid)] + ([calendar_picks.key(night)] if per_night[night] == 1 else [])
        entry = next((picks["listings"][k] for k in keys if k in picks["listings"]), None)
        matched.update(k for k in keys if k in picks["listings"])
        if entry is not None:
            src = entry.get("src")
            if src is None:
                n.image = None
            elif (out / src).exists():
                n.poster = src + "?v=" + hashlib.sha256((out / src).read_bytes()).hexdigest()[:8]
            else:
                print(f"picks.json: {src} is missing; keeping the site's flyer", file=sys.stderr)
        pop = next((popular[k] for k in keys if isinstance(popular.get(k), dict)), {})
        prices = [int(v) for v in PRICE_RE.findall(n.label or "")]
        if isinstance(pop.get("price"), int):
            prices.append(pop["price"])
        likes = pop.get("likes") if isinstance(pop.get("likes"), int) else 0
        sold_out = bool(pop.get("sold_out")) or bool(SOLD_OUT_RE.search(f"{n.title} {n.label or ''}"))
        n.price = max(prices) if prices else None
        n.big = sold_out or max(prices, default=0) >= BIG_PRICE or likes >= BIG_LIKES
    for k in sorted(picks["listings"]):
        if k not in matched:
            print(f"picks.json: no listing for {k}", file=sys.stderr)


def _json_for_script(obj: object) -> str:
    return json.dumps(obj).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


POSTER_SRC_RE = re.compile(r"^posters/[A-Za-z0-9_.-]+\.(?:jpe?g|png|webp)$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def image_size_bytes(data: bytes) -> tuple[int, int] | None:
    """(width, height) from the image header bytes (PNG, WebP, GIF, JPEG); no Pillow."""
    if len(data) < 16:
        return None
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            fmt = data[12:16]
            if fmt == b"VP8X" and len(data) >= 30:
                return (int.from_bytes(data[24:27], "little") + 1,
                        int.from_bytes(data[27:30], "little") + 1)
            if fmt == b"VP8 " and len(data) >= 30:
                return (int.from_bytes(data[26:28], "little") & 0x3FFF,
                        int.from_bytes(data[28:30], "little") & 0x3FFF)
            if fmt == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            return None
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 3 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                while i < len(data) and data[i] == 0xFF:
                    i += 1
                if i >= len(data):
                    return None
                marker = data[i]
                i += 1
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    continue
                if i + 2 > len(data):
                    return None
                length = int.from_bytes(data[i:i + 2], "big")
                if length < 2 or i + length > len(data):
                    return None
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    if i + 7 > len(data):
                        return None
                    h = int.from_bytes(data[i + 3:i + 5], "big")
                    w = int.from_bytes(data[i + 5:i + 7], "big")
                    return (w, h) if w and h else None
                i += length
    except Exception:
        return None
    return None


def image_size_file(path: Path) -> tuple[int, int] | None:
    try:
        with Path(path).open("rb") as fh:
            return image_size_bytes(fh.read(262144))
    except OSError:
        return None


def image_size_url(url: str) -> tuple[int, int] | None:
    """Read just the image header of a remote poster/flyer (bounded to 128 KB)."""
    limit = 131072
    try:
        proc = subprocess.Popen(["curl", "-sSL", "--fail", "--max-time", "15", "--range", "0-131071",
                                 "-A", "Mozilla/5.0 (compatible; nofun-calendar-builder)", url],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            data = proc.stdout.read(limit)
        finally:
            proc.kill()
            proc.wait(timeout=5)
        if data:
            return image_size_bytes(data)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-131071"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return image_size_bytes(resp.read(limit))
    except OSError:
        return None


SMALL_W = 640   # the widest a card's poster gets, on a sharp screen


def small_copy(out: Path, src: str, width: int | None = SMALL_W) -> str | None:
    """posters/small/<name>.<content>.webp: a quick-loading copy of a picture in posters/, made once per picture.

    None when there is none: no Pillow here (GitHub's own build; prod's daily build makes them) or the original is lighter.
    """
    src = src.split("?", 1)[0]
    file = out / src
    if not file.exists():
        return None
    rel = f"posters/small/{file.stem[:60]}.{hashlib.sha256(file.read_bytes()).hexdigest()[:8]}.webp"
    small = out / rel
    if not small.exists():
        try:
            from PIL import Image, ImageOps
            small.parent.mkdir(exist_ok=True)
            with Image.open(file) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                if width and im.width > width:
                    im = im.resize((width, round(im.height * width / im.width)), Image.Resampling.LANCZOS)
                im.save(small, "WEBP", quality=76, method=6)
        except (ImportError, OSError, ValueError) as exc:
            small.unlink(missing_ok=True)
            print(f"no small copy of {src}: {exc}", file=sys.stderr)
            return None
    return rel if small.stat().st_size < file.stat().st_size else None


def small_copies(nights: list[Night], posters: dict, out: Path) -> None:
    for n in nights:
        n.small = small_copy(out, n.poster) if n.poster else None
    for P in posters.values():
        small = small_copy(out, P["src"], None)      # same pixels: the page traces the picture's lines
        if small:
            P["small"] = small


def fill_image_sizes(nights: list[Night], out: Path, *, fetch_remote: bool = False,
                     previous: dict[str, dict] | None = None) -> None:
    """Record real poster/image pixel sizes on every night for the card's aspect-ratio box.

    GitHub `posters/` files are read locally; Squarespace feed images reuse dimensions already
    saved in events.json, else (when fetch_remote is on, as in the live build) read their header
    with a bounded Range request. Dimensionless/unknown stays None -> CSS 4:5 fallback.
    """
    previous = previous or {}
    pending: dict[str, list[Night]] = {}
    for n in nights:
        if n.poster:
            size = image_size_file(out / n.poster.split("?", 1)[0])
            n.poster_w, n.poster_h = size if size else (None, None)
        if n.image:
            if n.image_w and n.image_h:
                continue
            prev = previous.get(n.uid) or {}
            if (prev.get("image") == n.image and prev.get("image_w") and prev.get("image_h")):
                n.image_w, n.image_h = int(prev["image_w"]), int(prev["image_h"])
                continue
            if fetch_remote:
                pending.setdefault(n.image, []).append(n)
    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(image_size_url, url): url for url in pending}
            got: dict[str, tuple[int, int] | None] = {}
            for fut in concurrent.futures.as_completed(futures):
                url = futures[fut]
                try:
                    got[url] = fut.result()
                except Exception:
                    got[url] = None
        for url, size in got.items():
            for n in pending.get(url, []):
                n.image_w, n.image_h = size if size else (None, None)


def _fill_sizes_from_previous(nights: list[Night], previous: dict[str, dict]) -> None:
    for n in nights:
        if n.poster:
            continue
        prev = previous.get(n.uid) or {}
        if prev.get("image") == n.image and prev.get("image_w") and prev.get("image_h"):
            n.image_w, n.image_h = int(prev["image_w"]), int(prev["image_h"])


def load_posters(out: Path) -> dict:
    """Read posters/posters.json next to the site: one entry per month that has its poster.

    Each entry: {"src": "posters/2026-12.jpg", "first": "2026-11-29", "w": 1186, "h": 1524,
    "xs": [8 grid-line x positions], "ys": [row-line y positions]}, in the image's own pixels.
    A month picked on the review page (posters/picks.json) takes the place of posters.json's entry.
    A bad entry is skipped, so the page falls back to the plain grid for that month.
    """
    raw: dict = {}
    f = out / "posters" / "posters.json"
    if f.exists():
        try:
            raw = json.loads(f.read_text("utf-8"))
        except ValueError:
            print("posters.json could not be read; using the plain grid", file=sys.stderr)
        if not isinstance(raw, dict):
            raw = {}
    picks = calendar_picks.load(out / "posters" / "picks.json")
    base = dict(raw)                        # posters.json as written: "closed" lives here, even under a pick
    raw = {**raw, **calendar_picks.month_posters(picks)}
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
            print(f"month posters: skipping {month!r}", file=sys.stderr)
            continue
        ver = hashlib.sha256((out / e["src"]).read_bytes()).hexdigest()[:8]
        good[month] = {"src": e["src"] + "?v=" + ver, "first": e["first"], "w": e["w"], "h": e["h"],
                       "xs": e["xs"], "ys": e["ys"]}
        # "closed": the days the poster prints CLOSED (cached by cache_closed_days); absent until OCR has run
        src = e if "closed" in e else base.get(month)
        if isinstance(src, dict) and "closed" in src:
            days = src["closed"] if isinstance(src["closed"], list) else []
            good[month]["closed"] = sorted({d for d in days if isinstance(d, str) and CLOSED_DAY_RE.match(d)})
    return good


# ---------------------------------------------------------------- closed cells on the poster

CLOSED_CELL_RE = re.compile(r"\bCLOSE[DS]?\b", re.I)


def poster_grid_days(P: dict) -> list[tuple[str, int, int, int, int]]:
    """Each day cell of a poster's grid: (day, x0, y0, x1, y1) in the image's pixels, the same boxes the page uses."""
    d0 = datetime.strptime(P["first"], "%Y-%m-%d")
    cells = []
    for r in range(len(P["ys"]) - 1):
        for c in range(7):
            day = (d0 + timedelta(days=r * 7 + c)).strftime("%Y-%m-%d")
            cells.append((day, round(P["xs"][c]), round(P["ys"][r]), round(P["xs"][c + 1]), round(P["ys"][r + 1])))
    return cells


def ocr_closed_cells(poster: Path, P: dict) -> list[str] | None:
    """Days whose poster cell prints CLOSED: ImageMagick crops each cell, tesseract reads it.

    Returns None when a tool is missing or a crop fails, so nothing is cached and the next build tries again.
    A cell is read as printed first, then inverted (white type on the black winter-break box).
    """
    magick = shutil.which("magick") or shutil.which("convert")
    tesseract = shutil.which("tesseract")
    if not magick or not tesseract:
        print("closed days: magick/convert or tesseract is missing; no OCR", file=sys.stderr)
        return None
    found = []
    with tempfile.TemporaryDirectory() as td:
        for day, x0, y0, x1, y1 in poster_grid_days(P):
            crop = Path(td) / f"{day}.png"
            # inset 10 px so the neighbouring cells' type stays out of the crop
            geo = f"{x1 - x0 - 20}x{y1 - y0 - 20}+{x0 + 10}+{y0 + 10}"
            try:
                subprocess.run([magick, str(poster), "-crop", geo, "+repage", "-colorspace", "gray", str(crop)],
                               check=True, capture_output=True, timeout=60)
                texts = []
                for flip in ([], ["-negate"]):
                    inv = Path(td) / f"{day}-inv.png"
                    if flip:
                        subprocess.run([magick, str(crop), "-negate", str(inv)], check=True,
                                       capture_output=True, timeout=60)
                    src = inv if flip else crop
                    read = subprocess.run([tesseract, str(src), "stdout", "--psm", "6"], check=True,
                                          capture_output=True, text=True, timeout=60)
                    texts.append(read.stdout)
                    if CLOSED_CELL_RE.search(read.stdout):
                        break
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"closed days: OCR failed on {day} ({exc}); not cached", file=sys.stderr)
                return None
            if any(CLOSED_CELL_RE.search(t) for t in texts):
                found.append(day)
    return sorted(found)


def cache_closed_days(out: Path, posters: dict) -> None:
    """Fill each month's "closed" list by OCR, once: posters/posters.json keeps it, later builds only read it.

    A month whose "closed" is already in posters.json (even []) is left alone. If OCR cannot run, the month
    has no "closed" list and the page shows its cells open; a hand list can go in posters.json by hand.
    """
    f = out / "posters" / "posters.json"
    try:
        raw = json.loads(f.read_text("utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(raw, dict):
        return
    changed = False
    for month, P in posters.items():
        if "closed" in P or not isinstance(raw.get(month), dict):   # picks-only months are not cached
            continue
        days = ocr_closed_cells(out / P["src"].split("?", 1)[0], P)
        if days is None:
            continue
        raw[month]["closed"] = days
        P["closed"] = days
        changed = True
        print(f"closed days {month}: {', '.join(days) or 'none'} (read from the poster)")
    if changed:
        f.write_text(json.dumps(raw, indent=1, ensure_ascii=False) + "\n", "utf-8")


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
  <div class="calpar" id="calpar">
  <div class="grid" id="grid"></div>
  <div class="acts">
    <span class="lbl">Add to your calendar</span>
    <a class="ico" href="{webcal}" target="_top" aria-label="Add to Apple Calendar (iCal)" title="Add to iCal"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701"/></svg></a>
    <a class="ico" href="{gcal}" target="_blank" rel="noopener" aria-label="Add to Google Calendar" title="Add to Google Calendar"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12.48 10.92v3.28h7.84c-.24 1.84-.853 3.187-1.787 4.133-1.147 1.147-2.933 2.4-6.053 2.4-4.827 0-8.6-3.893-8.6-8.72s3.773-8.72 8.6-8.72c2.6 0 4.507 1.027 5.907 2.347l2.307-2.307C18.747 1.44 16.133 0 12.48 0 5.867 0 .307 5.387.307 12s5.56 12 12.173 12c3.573 0 6.267-1.173 8.373-3.36 2.16-2.16 2.84-5.213 2.84-7.667 0-.76-.053-1.467-.173-2.053H12.48z"/></svg></a>
    <button type="button" class="ico share" id="share" aria-label="Share this page" title="Share this page"><svg viewBox="0 0 24 24" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12M7.5 7.5 12 3l4.5 4.5"/><path d="M8 10H6a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-9a1 1 0 0 0-1-1h-2"/></g></svg></button>
  </div>
  </div>
  <ol class="list" id="list"></ol>
</div>
<script id="data" type="application/json">{data}</script>
<script id="posters" type="application/json">{posters}</script>
<script id="closed" type="application/json">{closed}</script>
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
.wrap { --pad:clamp(8px, 2vw, 24px); max-width:none; margin:0; padding:8px var(--pad) 16px; }   /* fills whatever width it is given, phone to wide screen */
.grid { position:relative; }
/* a chosen day pins the calendar block so its selected cell (and red border / pop-up) stays on screen;
   SCRIPT pinGrid() sets --stick-top. Without a chosen day the class is absent and the grid scrolls as before. */
.calpar > .grid.pin { position:sticky; top:var(--stick-top, 0px); z-index:5; background:var(--bg); }
.navbtn { background:none; border:1px solid var(--fg); color:var(--fg);
  font:inherit; font-size:14px; padding:6px 12px; cursor:pointer; text-decoration:none; display:inline-block; }
/* add to calendar and share: icon-only buttons on the same line as the label */
.acts { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:8px 0 4px; }
.acts .lbl { color:var(--dim); font-size:14px; flex:0 1 auto; margin-right:2px; }
.ico { display:inline-flex; align-items:center; justify-content:center; background:none; border:1px solid var(--fg); color:var(--fg);
  font:inherit; font-size:14px; line-height:1; width:36px; height:36px; padding:0; cursor:pointer; text-decoration:none; }
.ico svg { width:18px; height:18px; display:block; }
.ico:hover { background:var(--fg); color:var(--bg); }
.share.done, .night .act .chip.shr.done { background:var(--fg); color:var(--bg); }
.share, .night .act .chip.shr { position:relative; }
.copied { position:absolute; bottom:calc(100% + 6px); left:50%; transform:translateX(-50%); padding:5px 8px; background:var(--fg); color:var(--bg);
  font-size:12px; font-weight:600; letter-spacing:0; line-height:1.2; white-space:nowrap; z-index:9; }
@keyframes vcr-pulse {
  0%, 35%, 65%, 100% { opacity:.55; }
  50% { opacity:1; }
}
h2 { font-weight:400; font-size:24px; margin:28px 0 8px; border-bottom:1px solid var(--line); padding-bottom:6px; }
ol { list-style:none; margin:0; padding:0; }
/* shared horizontal show card: rows and day popup use the same markup/CSS.
   Every card has the same poster column (--slot wide), so the text column starts at the same place on every
   card. The poster inside it grows with the ticket price (--ps, a share of the column, set per card) and
   keeps its real ratio (--ar), reserved before the picture loads so nothing shifts when it arrives. */
.night { --slot:180px; display:grid; grid-template-columns:var(--slot) minmax(0, 1fr); column-gap:14px;
  align-items:start; width:100%; padding:0; border:0; min-width:0; }
.night .flyer { display:block; position:relative; width:calc(var(--slot) * var(--ps, 1)); max-width:100%;
  aspect-ratio:var(--ar, 4/5); background:none; }
.night .flyer img { position:absolute; inset:0; width:100%; height:100%; max-height:none; object-fit:contain;
  object-position:center top; display:block; background:none; }
.night .info { min-width:0; padding-right:8px; display:flex; flex-direction:column; align-items:flex-start;
  gap:5px; text-align:left; }
.night .date { font-size:12px; line-height:1.2; color:var(--dim); max-width:100%;
  overflow-wrap:anywhere; }
.night .info .title { margin:0; font-size:15px; line-height:1.25; font-weight:500; text-align:left;
  overflow-wrap:anywhere; }
/* one chip row: price, SOLD OUT, TICKETS — same height/padding feel; chips never wrap internally,
   the row wraps between chips (TICKETS drops to the next line when it does not fit). */
.night .act { display:flex; flex-wrap:wrap; align-items:center; gap:4px; min-height:0; max-width:100%; }
.night .act .chip { display:inline-flex; align-items:center; justify-content:center; height:30px;
  padding:0 5px; box-sizing:border-box; border:1px solid var(--dim); background:transparent;
  color:var(--fg); font-size:12px; font-weight:700; letter-spacing:.04em; line-height:1;
  white-space:nowrap; flex:0 0 auto; text-decoration:none; }
.night .act .chip.price { border-color:var(--dim); color:var(--fg); }
.night .act .chip.soldout { border-color:var(--accent); color:var(--accent); }
.night .act .chip.btn.tix { background:var(--fg); color:var(--bg); border-color:var(--fg); }
.night .act .chip.btn.tix:hover { background:var(--fg); color:var(--bg); border-color:var(--fg); opacity:.85; }
/* a sold-out show's ticket button reads SOLD OUT (same Eventbrite link) in place of TICKETS, as the hollow red chip */
.night .act .chip.btn.soldout { background:transparent; color:var(--accent); border-color:var(--accent); }
.night .act .chip.btn.soldout:hover { background:rgba(224,37,27,.15); color:var(--accent); border-color:var(--accent); }
.night .act:empty { display:none; }
.night .info .title a { text-decoration:none; }
.night .info .title a:hover, .night .info .title a:focus-visible { text-decoration:underline; text-underline-offset:3px; }
.night .act .chip.shr { padding:0 7px; cursor:pointer; font-family:inherit; }
.night .act .chip.shr svg { width:15px; height:15px; display:block; }
.btn.both { position:relative; display:inline-flex; align-items:center; gap:8px; margin:12px 0 0; padding:9px 12px; background:none; color:var(--fg); font-family:inherit; font-size:13px; font-weight:600; line-height:1; cursor:pointer; }
.btn.both svg { width:15px; height:15px; }
.noimg { display:flex; align-items:center; justify-content:center; font-size:32px; color:#444; }
.tag { display:inline-block; font-size:11px; font-weight:700; letter-spacing:.04em;
  border:1px solid var(--dim); padding:1px 5px; }
.btn { border:1px solid var(--fg); padding:5px 6px; text-decoration:none; font-size:12px; white-space:nowrap; }
.btn:hover { background:var(--fg); color:var(--bg); }
/* the list of upcoming shows: as many even columns as fit the width (one on phones), same cards as popup */
.list { display:grid; grid-template-columns:repeat(auto-fill, minmax(min(100%, 360px), 1fr));
  gap:16px 20px; align-items:start; margin-top:12px; }
.list .night.gone { display:none; }

/* month grid: compact nav; poster months float the nav over the poster and use the printed month name */
.mnav { display:flex; align-items:center; justify-content:space-between; margin:0 0 8px; min-height:0; }
.navbtn { background:none; border:1px solid var(--fg); color:var(--fg); font:inherit;
  font-size:18px; line-height:1; padding:4px 10px; cursor:pointer; text-decoration:none; display:inline-block; }
.navbtn:disabled { opacity:.25; cursor:default; }
.grid.poster .mnav { position:absolute; top:6px; left:8px; right:8px; z-index:6; margin:0; pointer-events:none; }
.grid.poster .mnav .navbtn { pointer-events:auto; background:rgba(0,0,0,.5); border-color:rgba(255,255,255,.5); padding:3px 9px; font-size:16px; }
.monthname { background:none; border:1px solid transparent; outline:3px solid rgba(224,37,27,.55); outline-offset:2px;
  color:var(--fg); font:inherit; font-size:20px; line-height:1.1; padding:4px 10px; cursor:pointer; border-radius:3px;
  animation:vcr-pulse 2.8s ease-in-out infinite; }
.monthname:hover { border-color:rgba(255,255,255,.35); }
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
.pwrap { position:relative; width:100%; margin:0; line-height:0; }
.pwrap img { width:100%; height:auto; display:block; }
.pstage { position:relative; }
.hit { position:absolute; padding:0; margin:0; border:0; background:transparent; cursor:pointer; }
.hit.closed { pointer-events:none; cursor:default; }
.cell.closed { cursor:default; }
.hit:focus-visible, .hit.sel { outline:3px solid var(--accent); outline-offset:-3px; background:rgba(224,37,27,.12);
  box-shadow:0 0 10px 4px rgba(66,49,6,.6); }
/* hover (mouse only): a soft red fill over the whole cell; where the poster can be read the
   page paints it from the cell's own traced edges instead (canvas.lines.hov) */
@media (hover:hover) {
  .hit:hover::after, .monthpick:hover::after { content:""; position:absolute; inset:0; background:rgba(224,37,27,.3);
    pointer-events:none; }
  .hit.closed:hover::after { display:none; }
  .pwrap.drawn .hit:hover::after, .pwrap.drawn .monthpick:hover::after { display:none; }
  .cell.has:hover { background:rgba(224,37,27,.18); }
  .monthname:hover { background:rgba(224,37,27,.3); }
}
.hit.today { outline:3px solid var(--accent); outline-offset:-3px; animation:vcr-pulse 2.8s ease-in-out infinite; pointer-events:auto; }
.monthpick { position:absolute; left:35%; top:2.4%; width:56%; height:8.2%; z-index:4; padding:0; margin:0;
  background:transparent; border:4px solid rgba(224,37,27,.55); border-radius:4px; cursor:pointer;
  animation:vcr-pulse 2.8s ease-in-out infinite; }
.monthpick:hover, .monthpick:focus-visible { background:rgba(224,37,27,.10); border-color:var(--accent); }
/* desktop hover target: cover the whole printed month title (left edge D through right edge R) */
@media (hover:hover) {
  .monthpick { left:25%; top:2%; width:72%; height:9.2%; }
}
/* where the poster can be read, the chosen day's own printed lines turn red in place of the box */
.pwrap canvas.lines { position:absolute; left:0; top:0; width:100%; height:100%; pointer-events:none; z-index:1; }
/* the page draws a soft #423106 glow round the red lines itself, so it can keep it off the show text */
.pwrap.drawn .hit.sel, .pwrap.drawn .hit:hover { outline:none; background:transparent; box-shadow:none; }
/* with the poster drawn, today's cell and the month title get the poster's own traced red, pulsing */
.pwrap canvas.lines.today, .pwrap canvas.lines.title { animation:vcr-pulse 2.8s ease-in-out infinite; }
.pwrap canvas.lines.hov { z-index:2; }
.pwrap.drawn .hit.today { outline:none; box-shadow:none; background:transparent; animation:none; }
.pwrap.drawn .monthpick, .pwrap.drawn .monthpick:hover, .pwrap.drawn .monthpick:focus-visible {
  border-color:transparent; background:transparent; animation:none; }
.grid.poster .daylist { display:block; }
/* the chosen day's shows float right above or below the day you tapped, in a box only as big as its text */
/* small even padding; close X is an overlay in the top-right corner; compact card gap */
.pwrap .daylist.pop { line-height:1.4; background:var(--bg); z-index:3; padding:8px;
  border:2px solid var(--accent); position:absolute; left:0; top:0; width:min(630px, calc(100% - 16px));
  max-width:calc(100% - 16px); box-shadow:0 6px 24px rgba(0,0,0,.6);
  display:flex; flex-direction:column; align-items:stretch; }
.daylist.pop ol { display:flex; flex-direction:column; align-items:stretch; gap:10px; margin:0; padding:0; width:100%; }
/* half as big again as the list's cards (Hunter 12-25) */
.daylist.pop .night { --slot:270px; grid-template-columns:auto minmax(0, 1fr); width:100%; column-gap:18px; }
.daylist.pop .night .date { font-size:17px; padding-right:26px; }   /* clear of the close button */
.daylist.pop .night .info { gap:8px; }
.daylist.pop .night .info .title { font-size:22px; }
.daylist.pop .night .act { gap:6px; }
.daylist.pop .night .act .chip { height:42px; padding:0 10px; font-size:17px; }
.pwrap .daylist.pop.empty { display:none; }
.pwrap .daylist.pop.glide { transition:top .24s cubic-bezier(.2,.7,.2,1), left .24s cubic-bezier(.2,.7,.2,1); }
@media (prefers-reduced-motion: reduce) { .pwrap .daylist.pop.glide { transition:none; } }
.daylist.pop .x { position:absolute; top:4px; right:4px; z-index:4; width:26px; height:26px;
  border:1px solid var(--fg); background:var(--bg); color:var(--fg); font-size:17px; line-height:1; cursor:pointer; padding:0; }

/* past-show marker kept on cards for future use; the visible label is gone for now */
.daylist .night.was { }
.daylist .none { color:var(--dim); font-size:14px; margin:8px 0 0; }
.mpicker { position:absolute; top:10px; left:50%; transform:translateX(-50%); z-index:20;
  width:min(440px, calc(100% - 24px)); max-height:70vh; overflow:auto; background:#0b0b0b; color:var(--fg);
  border:2px solid var(--fg); border-radius:4px; padding:12px; box-shadow:0 8px 28px rgba(0,0,0,.75); }
.mpicker-head { display:flex; align-items:center; justify-content:space-between; margin-bottom:8px; }
.mpicker-title { color:var(--dim); font-size:13px; letter-spacing:.08em; text-transform:uppercase; }
.mpicker .x { width:28px; height:28px; border:1px solid var(--fg); background:none; color:var(--fg); font-size:18px; line-height:1; cursor:pointer; padding:0; }
.mpicker-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(64px, 1fr)); grid-auto-rows:34px; gap:5px; }
.mpbtn { background:none; border:1px solid var(--line); color:var(--fg); height:34px; padding:0 4px; margin:0; font:inherit; font-size:12px; line-height:1;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis; cursor:pointer; box-sizing:border-box; }
.mpbtn:hover { border-color:var(--fg); }
.mpbtn.on { border-color:var(--accent); color:var(--accent); }

/* laptop/desktop (fine pointer, wide window: not a phone zoomed out / desktop mode): the calendar
   fits the screen height and the upcoming list sits to its right, scrolling on its own */
@media (min-width:1200px) and (pointer:fine) {
  .wrap { display:grid; justify-content:center; align-items:start;
    grid-template-columns:minmax(0, calc((var(--vh, 100vh) - 72px) * var(--par, .78))) clamp(300px, 32vw, 420px);
    grid-template-areas:"grid acts" "grid list"; column-gap:clamp(16px, 2vw, 28px); }
  .calpar { display:contents; }
  .grid { grid-area:grid; position:relative; top:auto; }
  .calpar > .grid.pin { position:relative; top:auto; }
  .acts { grid-area:acts; margin:0 0 8px; }
  .list { grid-area:list; grid-template-columns:1fr; margin-top:0;
    max-height:calc(var(--vh, 100vh) - 84px); overflow-y:auto; overscroll-behavior:contain;
    padding-right:6px; scrollbar-width:thin; scrollbar-color:var(--line) transparent; }
  .list::-webkit-scrollbar { width:6px; }
  .list::-webkit-scrollbar-thumb { background:var(--line); }
}

.navbtn .pastlbl { display:none; }
/* touch screens have no hover, so the back button also says PAST, small and in the nav's own quiet style */
@media (hover:none), (max-width:640px) {
  .grid.poster .mnav .navbtn.prev:not(:disabled) { display:inline-flex; align-items:center; gap:5px;
    touch-action:manipulation; }
  .grid.poster .mnav .navbtn.prev:not(:disabled) .pastlbl { display:inline; font-size:11px; letter-spacing:.06em;
    text-transform:uppercase; opacity:.85; }
  .grid.poster .mnav .navbtn:not(:disabled):active { background:rgba(224,37,27,.6); border-color:var(--accent); }
  .monthpick:active { background:rgba(224,37,27,.35); }
}
@media (max-width:640px) {
  /* the poster runs edge to edge on phones; text keeps its margin */
  .night { --slot:140px; column-gap:12px; }
  .wrap { padding-top:8px; }
  .pwrap { width:calc(100% + 2 * var(--pad)); margin:0 calc(-1 * var(--pad)); }
  /* a phone's popup is already as wide as the screen: the poster grows, and the text a little */
  .pwrap .daylist.pop { width:calc(100% - 16px); max-width:none; }
  .daylist.pop .night { --slot:210px; column-gap:12px; }
  .daylist.pop .night .date { font-size:14px; }
  .daylist.pop .night .info { padding-right:0; }
  .daylist.pop .night .info .title { font-size:17px; }
  .daylist.pop .night .act .chip { height:38px; padding:0 8px; font-size:14px; }
  .btn { padding:6px 12px; }
  /* phone month: compact grid, tap a day to see its shows below */
  .cell { min-height:52px; padding:3px; align-items:center; cursor:default; gap:2px; }
  .cell.today { outline:2px solid var(--fg); outline-offset:-2px; animation:vcr-pulse 2.8s ease-in-out infinite; }
  .cell.has { cursor:pointer; }
  .cell .n { align-self:center; font-size:14px; }
  .cell .ev { display:none; }
  .cell.has:not(.only-span)::after { content:""; width:6px; height:6px; border-radius:50%; background:var(--fg); }
  .span { font-size:0; min-height:4px; padding:0; width:calc(100% + 6px); margin:0 -3px; }
  .span.s { margin-left:0; } .span.e { margin-right:0; }
  .cell.sel { outline:2px solid var(--fg); outline-offset:-2px; }
  .daylist { display:block; }
}
"""

SCRIPT = r"""
(function () {
  var nights = JSON.parse(document.getElementById("data").textContent);
  var posters = JSON.parse(document.getElementById("posters").textContent || "{}");
  var NAMES = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
  var phone = window.matchMedia("(max-width:640px)");
  // The height of the page's own content. documentElement.scrollHeight is never less than the frame,
  // so a frame that was once too tall (while the page loaded at a narrower width) never shrank back.
  function tell() {
    var w = document.querySelector(".wrap"), y = window.scrollY || 0;
    var h = w ? w.getBoundingClientRect().bottom + y : document.documentElement.scrollHeight;
    var p = document.querySelector(".daylist.pop:not(.empty)");
    if (p) h = Math.max(h, p.getBoundingClientRect().bottom + y + 8);
    parent.postMessage({ type: "nofun-cal-height", height: Math.ceil(h) }, "*");
  }
  // Inside the Squarespace code block the frame is as tall as the page, so where the reader's screen is
  // comes from the code block: it answers "nofun-cal-where" with the frame's top on screen and the screen height.
  var framed = window.parent !== window, view = null, reveal = false;
  addEventListener("message", function (e) {
    var d = e.data;
    if (e.source !== window.parent || !d || d.type !== "nofun-cal-view") return;
    if (typeof d.top !== "number" || typeof d.vh !== "number") return;
    view = { top: d.top, vh: d.vh }; applyView(); place();
  });
  function applyView() {
    var w = document.querySelector(".wrap");
    if (w) w.style.setProperty("--vh", (view ? view.vh : window.innerHeight) + "px");
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = text; return e; }
  function pad(n) { return String(n).padStart(2, "0"); }
  function key(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function day0(s) { return new Date(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)); }
  function clock(s) { var h = +s.slice(11, 13), m = s.slice(14, 16), ap = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12; return h + (m === "00" ? "" : ":" + m) + " " + ap; }
  // Only an upcoming show with an Eventbrite listing links out (to its tickets); every other show has no link.
  function link(a, n) {
    if (ended(n) || !n.ticket_url) return;
    a.href = n.ticket_url; a.target = "_blank"; a.rel = "noopener"; }

  // Today at the venue, not wherever the reader is.
  var today;
  try { today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York",
          year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()); }
  catch (e) { today = key(new Date()); }
  // A night has ended once its last day (venue-local date) is before today: tonight's and today's shows are still upcoming.
  function ended(n) { return n.end.slice(0, 10) < today; }

  // A listing that runs past the next day (a closure, a run of nights) shows as a bar across its days.
  // closedDays marks every day a /closed/i listing covers (start through end, local time); those
  // days cannot be selected, hovered or opened.
  var byDay = {}, closedDays = {}, lastM = 0, earliestM = Infinity;
  function put(k, n) { (byDay[k] = byDay[k] || []).push(n); }
  nights.forEach(function (n) {
    n.multi = (Date.parse(n.end) - Date.parse(n.start)) / 36e5 > 30;
    n.closed = /closed/i.test(n.title);
    var s = day0(n.start), e = n.multi ? day0(n.end) : s;
    for (var d = new Date(s); d <= e; d.setDate(d.getDate() + 1)) put(key(d), n);
    if (n.closed) {
      var ce = day0(n.end);
      for (var cd = new Date(s); cd <= ce; cd.setDate(cd.getDate() + 1)) closedDays[key(cd)] = true;
    }
    lastM = Math.max(lastM, e.getFullYear() * 12 + e.getMonth());
    earliestM = Math.min(earliestM, s.getFullYear() * 12 + s.getMonth());
  });
  // closed_days.json: days closed with no listing get the same treatment as a /closed/i listing's days.
  var closedEl = document.getElementById("closed");
  JSON.parse((closedEl && closedEl.textContent) || "[]").forEach(function (k) { closedDays[k] = true; });
  // posters.json's "closed": the days a month's poster prints CLOSED on its cell (read at build time)
  Object.keys(posters).forEach(function (m) { (posters[m].closed || []).forEach(function (k) { closedDays[k] = true; }); });
  var thisM = +today.slice(0, 4) * 12 + (+today.slice(5, 7) - 1);
  // Month chooser and prev/next only see months that have a monthly calendar poster image
  // (posters/YYYY-MM.jpg in posters.json). New monthly images appear automatically; list rows
  // below still show every upcoming night (Jan/Feb etc) from the nights data.
  var posterMonths = Object.keys(posters).map(function (k) {
    var mm = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(k);
    return mm ? +mm[1] * 12 + (+mm[2] - 1) : null;
  }).filter(function (m) { return m !== null; }).sort(function (a, b) { return a - b; });
  // With no monthly posters there is no month navigation at all: chooser empty, prev/next disabled,
  // month hashes rejected; the page falls back to the current month's plain grid only.
  var firstM = posterMonths.length ? posterMonths[0] : thisM;
  lastM = posterMonths.length ? posterMonths[posterMonths.length - 1] : thisM;
  var cur = posterMonths.length ? (posterMonths.indexOf(thisM) >= 0 ? thisM : posterMonths[posterMonths.length - 1]) : thisM;
  var selected = null, trace = null;

  function openMonthPicker() {
    var grid = document.getElementById("grid"), old = grid.querySelector(".mpicker");
    if (old) { old.remove(); return; }
    var panel = el("div", "mpicker");
    var head = el("div", "mpicker-head");
    head.appendChild(el("span", "mpicker-title", "Choose month"));
    var close = el("button", "x", "×"); close.type = "button"; close.setAttribute("aria-label", "Close month picker");
    var shut = function () { panel.remove(); document.removeEventListener("keydown", esc); };
    var esc = function (e) { if (e.key === "Escape") shut(); };
    close.addEventListener("click", shut);
    head.appendChild(close); panel.appendChild(head);
    var list = el("div", "mpicker-grid");
    var pickMonths = posterMonths;
    pickMonths.forEach(function (m) {
      var mb = el("button", "mpbtn" + (m === cur ? " on" : ""), NAMES[((m % 12) + 12) % 12].slice(0, 3) + " " + Math.floor(m / 12));
      mb.title = NAMES[((m % 12) + 12) % 12] + " " + Math.floor(m / 12);
      mb.type = "button";
      mb.onclick = function () { cur = m; selected = null; shut(); render(); };
      list.appendChild(mb);
    });
    panel.appendChild(list);
    panel.addEventListener("click", function (e) { e.stopPropagation(); });
    document.addEventListener("keydown", esc);
    grid.appendChild(panel);
    if (list.querySelector(".on")) list.querySelector(".on").focus();
  }

  function render() {
    var grid = document.getElementById("grid"); grid.textContent = "";
    var y = Math.floor(cur / 12), mo = cur % 12;
    var P = posters[y + "-" + pad(mo + 1)];
    var wrap = document.querySelector(".wrap");
    if (wrap) wrap.style.setProperty("--par", P ? (P.w / P.h).toFixed(4) : "1.0");
    var nav = el("div", "mnav");
    var prev = el("button", "navbtn prev", "‹"), next = el("button", "navbtn next", "›");
    prev.appendChild(el("span", "pastlbl", "Past"));
    prev.type = next.type = "button";
    prev.setAttribute("aria-label", "Last month"); prev.title = "Last month";
    next.setAttribute("aria-label", "Next month"); next.title = "Next month";
    var curIdx = posterMonths.indexOf(cur);
    prev.disabled = posterMonths.length ? curIdx <= 0 : true;
    next.disabled = posterMonths.length ? (curIdx < 0 || curIdx >= posterMonths.length - 1) : true;
    prev.onclick = function () {
      if (!posterMonths.length) return;
      var i = posterMonths.indexOf(cur); if (i > 0) cur = posterMonths[i - 1];
      selected = null; render();
    };
    next.onclick = function () {
      if (!posterMonths.length) return;
      var i = posterMonths.indexOf(cur); if (i >= 0 && i < posterMonths.length - 1) cur = posterMonths[i + 1];
      selected = null; render();
    };
    nav.appendChild(prev);
    if (!P) {
      var mname = el("button", "monthname", NAMES[mo] + " " + y);
      mname.type = "button"; mname.setAttribute("aria-label", "Choose month");
      mname.onclick = function () { openMonthPicker(); };
      nav.appendChild(mname);
    }
    if (posterMonths.length && !next.disabled) nav.appendChild(next);
    grid.appendChild(nav);
    grid.classList.toggle("poster", !!P);
    trace = null;
    if (P) { renderPoster(grid, P, y, mo); return; }

    var cal = el("div", "cal");
    DOW.forEach(function (d) { cal.appendChild(el("div", "dh", d)); });
    var first = new Date(y, mo, 1), lastDay = new Date(y, mo + 1, 0).getDate();
    var cells = Math.ceil((first.getDay() + lastDay) / 7) * 7;
    var day = new Date(y, mo, 1 - first.getDay()), firstShowDay = null;
    for (var i = 0; i < cells; i++) {
      var k = key(day), inMonth = day.getMonth() === mo, closed = !!closedDays[k];
      var c = el("div", "cell" + (inMonth ? "" : " out") + (k < today ? " past" : "") + (k === today ? " today" : "") + (closed ? " closed" : ""));
      c.dataset.day = k;
      if (closed) c.setAttribute("aria-disabled", "true");
      c.appendChild(el("span", "n", String(day.getDate())));
      var list = inMonth ? (byDay[k] || []) : [];
      var usable = list.filter(function (n) { return !n.closed; });
      list.filter(function (n) { return n.multi; }).forEach(function (n) {
        var sp = el("a", "span" + (n.closed ? " closed" : "")); link(sp, n); sp.title = n.title;
        var sk = n.start.slice(0, 10), ek = n.end.slice(0, 10);
        if (k === sk) sp.className += " s";
        if (k === ek) sp.className += " e";
        sp.textContent = (k === sk || day.getDay() === 0 || day.getDate() === 1) ? n.title : " ";
        c.appendChild(sp);
      });
      list.filter(function (n) { return !n.multi && !n.closed; }).forEach(function (n) {
        var a = el("a", "ev"); link(a, n);
        if (n.poster || n.image) { var im = el("img"); im.src = n.small || n.poster || n.image + "?format=300w"; im.alt = ""; im.loading = "lazy";
          a.appendChild(im); }
        a.appendChild(el("span", "t", clock(n.start)));
        a.appendChild(el("span", "tt", n.title));
        if (n.label) a.appendChild(el("span", "tag", n.label));
        c.appendChild(a);
      });
      if (usable.length && !closed) {
        c.className += " has";
        if (usable.every(function (n) { return n.multi; })) c.className += " only-span";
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

  // Mouse hover over a day or the month title paints its soft red fill (touch screens have no hover).
  var mouse = window.matchMedia("(hover:hover)");
  function hoverable(b, k) {
    b.addEventListener("pointerenter", function (e) {
      if (e.pointerType === "mouse" && mouse.matches && trace && trace.hover) trace.hover(k);
    });
    b.addEventListener("pointerleave", function () { if (trace && trace.hover) trace.hover(null); });
  }

  // The month's own poster, with a tap area over each day box.
  function renderPoster(grid, P, y, mo) {
    // The tap areas and the red lines sit on a layer exactly the picture's size, so the shows box
    // under the grid can never stretch or squash them.
    var wrap = el("div", "pwrap"), stage = el("div", "pstage"), im = el("img");
    im.width = P.w; im.height = P.h; im.fetchPriority = "high";
    im.onerror = function () { if (im.src.indexOf("/small/") > 0) im.src = P.src; else calIn(); };
    im.src = P.small || P.src;
    im.alt = "No Fun " + NAMES[mo] + " " + y + " calendar poster";
    im.addEventListener("load", function () { calIn(); pinGrid(); tell(); }); stage.appendChild(im); wrap.appendChild(stage);
    trace = posterLines(stage, wrap, im, P);
    trace.after = function () { place(); };   // the pop-up follows the border when the size slider moves
    var d0 = day0(P.first), n = 0, firstShow = null;
    for (var r = 0; r < P.ys.length - 1; r++) for (var c = 0; c < 7; c++, n++) {
      var d = new Date(d0); d.setDate(d0.getDate() + n);
      var k = key(d), list = (byDay[k] || []).filter(function (x) { return !x.closed; }), closed = !!closedDays[k];
      var b = el("button", "hit" + (list.length && !closed ? " has" : "") + (k === today && !closed ? " today" : "") + (closed ? " closed" : ""));
      b.type = "button"; b.dataset.day = k;
      b.style.left = (P.xs[c] / P.w * 100) + "%"; b.style.width = ((P.xs[c + 1] - P.xs[c]) / P.w * 100) + "%";
      b.style.top = (P.ys[r] / P.h * 100) + "%"; b.style.height = ((P.ys[r + 1] - P.ys[r]) / P.h * 100) + "%";
      if (closed) {
        b.setAttribute("aria-disabled", "true");
        b.setAttribute("aria-label", NAMES[d.getMonth()] + " " + d.getDate() + ": closed");
        b.tabIndex = -1;
      } else {
        b.setAttribute("aria-label", NAMES[d.getMonth()] + " " + d.getDate() +
          (list.length ? ": " + list.map(function (x) { return x.title; }).join("; ") : ""));
        b.addEventListener("click", function () {
          // tapping the chosen day again puts the poster back with no day chosen
          selected = selected === this.dataset.day ? null : this.dataset.day;
          reveal = !!selected; showDay();
          if (selected && framed) parent.postMessage({ type: "nofun-cal-where" }, "*");
        });
        hoverable(b, k);
      }
      if (!firstShow && list.length && !closed && k >= today && d.getMonth() === mo) firstShow = k;
      stage.appendChild(b);
    }
    grid.appendChild(wrap);
    var monthPick = el("button", "monthpick"); monthPick.type = "button";
    monthPick.setAttribute("aria-label", "Choose month"); monthPick.title = "Choose month";
    monthPick.addEventListener("click", function (e) { e.stopPropagation(); openMonthPicker(); });
    hoverable(monthPick, "title");
    stage.appendChild(monthPick);
    // The day's posters sit right above or below the tapped day (place() picks the side).
    stage.appendChild(el("div", "daylist pop"));
    if (window.ResizeObserver) new ResizeObserver(function () { place(); pinGrid(); }).observe(stage);
    showDay();
  }

  // Redraw the chosen day's own printed lines in red: find each edge's ink near the grid line and recolor it.
  function posterLines(stage, wrap, im, P) {
    var cv = el("canvas", "lines"), cvToday = el("canvas", "lines today"), cvTitle = el("canvas", "lines title"),
        cvHov = el("canvas", "lines hov");
    var dark = null, want = null, hov = null, shapes = {}, B = 30, M = 22, GROW = 5, pct = 110, HOV = 1.0;
    var halo = null;   // the chosen day's red border on the poster: its outer edge (halo and glow), in poster pixels
    [cv, cvToday, cvTitle, cvHov].forEach(function (c) { c.width = P.w; c.height = P.h; stage.appendChild(c); });
    function read(src) {
      var t = document.createElement("canvas"); t.width = P.w; t.height = P.h;
      var g = t.getContext("2d"); g.drawImage(src, 0, 0, P.w, P.h);
      var px = g.getImageData(0, 0, P.w, P.h).data, d = new Uint8Array(P.w * P.h);
      for (var i = 0, j = 0; j < d.length; i += 4, j++) d[j] = (px[i] + px[i + 1] + px[i + 2]) < 330 ? 1 : 0;
      dark = d; wrap.classList.add("drawn"); redraw();
    }
    function load() {
      try { read(im); }
      catch (e) {
        // A page inside a sandboxed frame (Squarespace's editor preview) can't read its own poster's
        // pixels. Asking for a CORS copy fixes that, since GitHub Pages allows any site to read it.
        dark = null; wrap.classList.remove("drawn");                   // the box shows meanwhile
        var c = new Image(); c.crossOrigin = "anonymous";
        c.onload = function () { try { read(c); } catch (e2) { dark = null; wrap.classList.remove("drawn"); } };
        c.src = im.src;
      }
    }
    // One edge of the box, within B of the saved line. Lines are runs of rows (or columns) that are mostly
    // ink. Where the poster doubles a line, only the inner line is traced (the outer one stays the poster's
    // own rule), and "in" is the band's inner side, past which nothing is drawn. A thick border keeps only
    // its inner 7px; a solid black area or no line at all gets a plain 10px bar.
    function edge(nom, lo, hi, across, inward) {
      var a = Math.max(0, nom - B), b = Math.min(across ? P.w : P.h, nom + B), f = [], ls = [];
      for (var p = a; p < b; p++) {
        var s = 0;
        for (var q = lo; q < hi; q++) s += across ? dark[q * P.w + p] : dark[p * P.w + q];
        f.push(s / (hi - lo));
      }
      for (var i = 0; i < f.length; i++) {
        if (f[i] <= 0.35) continue;
        var j = i, top = f[i];
        while (j + 1 < f.length && f[j + 1] > 0.35) { j++; if (f[j] > top) top = f[j]; }
        if (top >= 0.8 && j - i <= 18) ls.push([i, j]);
        i = j;
      }
      if (!ls.length) return { band: [nom - 5, nom + 5], inn: inward > 0 ? nom + 5 : nom - 5 };
      if (inward < 0) ls = ls.map(function (r) { return [-r[1], -r[0]]; }).reverse();   // work as if inward > 0
      var k = ls.length - 1, lo2 = ls[k][0], hi2 = ls[k][1];
      if (hi2 - lo2 > 8) lo2 = hi2 - 6;   // innermost line only, never the doubled outer rule
      if (inward < 0) { var t = lo2; lo2 = -hi2; hi2 = -t; }
      lo2 = a + lo2 - 2; hi2 = a + hi2 + 2;
      return { band: [lo2, hi2], inn: inward > 0 ? hi2 : lo2 };
    }
    // a box [x0, y0, x1, y1] on the poster: one day's cell (null when not in this grid)
    function dayBox(k) {
      if (!k) return null;
      var n = Math.round((day0(k) - day0(P.first)) / 864e5), r = Math.floor(n / 7), c = n % 7;
      if (n < 0 || r >= P.ys.length - 1) return null;
      return [P.xs[c], P.ys[r], P.xs[c + 1], P.ys[r + 1]];
    }
    // trace the poster's own edges round a box and paint them on target (a canvas)
    function paint(target, box, scale) {
      var g = target.getContext("2d");
      if (!g) return;
      g.clearRect(0, 0, P.w, P.h);
      if (target === cv) halo = null;
      if (!dark || !box) return;
      var x0 = box[0], y0 = box[1], x1 = box[2], y1 = box[3];
      var T = edge(y0, x0 + M, x1 - M, false, 1), D = edge(y1, x0 + M, x1 - M, false, -1),
          L = edge(x0, y0 + M, y1 - M, true, 1), R = edge(x1, y0 + M, y1 - M, true, -1);
      var G = GROW;
      // the area to paint: the four edges' bands plus room for thickening
      var xa = Math.max(0, L.band[0] - G), xb = Math.min(P.w - 1, R.band[1] + G),
          ya = Math.max(0, T.band[0] - G), yb = Math.min(P.h - 1, D.band[1] + G);
      var w = xb - xa + 1, h = yb - ya + 1, m = new Uint8Array(w * h), t = new Uint8Array(w * h);
      var inT = function (y) { return y >= T.band[0] && y <= T.band[1]; }, inD = function (y) { return y >= D.band[0] && y <= D.band[1]; },
          inL = function (x) { return x >= L.band[0] && x <= L.band[1]; }, inR = function (x) { return x >= R.band[0] && x <= R.band[1]; };
      // 1. the trace: the poster's own ink inside the four edge bands
      for (var y = Math.max(0, T.band[0]); y <= Math.min(P.h - 1, D.band[1]); y++) for (var x = Math.max(0, L.band[0]); x <= Math.min(P.w - 1, R.band[1]); x++) {
        if ((inT(y) || inD(y) || inL(x) || inR(x)) && dark[y * P.w + x]) m[(y - ya) * w + (x - xa)] = 1;
      }
      // 2. thicken it by G px on every side (sideways pass, then up-and-down pass), keeping its shape
      for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) {
        if (!m[y * w + x]) continue;
        for (var q = Math.max(0, x - G); q <= Math.min(w - 1, x + G); q++) t[y * w + q] = 1;
      }
      var off = document.createElement("canvas"); off.width = w; off.height = h;
      var og = off.getContext("2d"), out = og.createImageData(w, h), o = out.data;
      for (var x = 0; x < w; x++) for (var y = 0; y < h; y++) {
        if (!t[y * w + x]) continue;
        for (var q = Math.max(0, y - G); q <= Math.min(h - 1, y + G); q++) {
          var i = (q * w + x) * 4; o[i] = 224; o[i + 1] = 37; o[i + 2] = 27; o[i + 3] = 255;
        }
      }
      for (var i = 0; i < m.length; i++) if (m[i]) { o[i * 4] = 140; o[i * 4 + 1] = 10; o[i * 4 + 2] = 5; }
      og.putImageData(out, 0, 0);
      // 3. give it a soft #423106 glow on a sheet with room round it, then clear the inside of the box
      //    so neither the red nor the glow ever covers the show text
      var PAD = 24, full = document.createElement("canvas"); full.width = w + 2 * PAD; full.height = h + 2 * PAD;
      var fg = full.getContext("2d");
      fg.shadowColor = "rgba(66,49,6,.95)"; fg.shadowBlur = 4; fg.drawImage(off, PAD, PAD);
      fg.shadowColor = "rgba(66,49,6,.7)"; fg.shadowBlur = 14; fg.drawImage(off, PAD, PAD);
      var fx = xa - PAD, fy = ya - PAD,                                   // where the sheet sits on the poster
          ix0 = L.inn + 1 - fx, ix1 = R.inn - fx, iy0 = T.inn + 1 - fy, iy1 = D.inn - fy;   // the box's inside, on the sheet
      fg.clearRect(ix0, iy0, ix1 - ix0, iy1 - iy0);
      // 4. draw the whole border as one picture at the chosen size, scaled about the box's middle like
      //    resizing a selection in a paint program: the line, its thickness, the glow and the inner edge
      //    all grow by pct together, so the show text stays inside it
      var sc = scale || pct / 100, mx = (L.inn + R.inn) / 2, my = (T.inn + D.inn) / 2;
      if (target === cv) {
        innerFill(g, sc, mx, my, T, D, L, R);                  // under the sheet, so the dark red line stays on top
        halo = haloOf(full, fx, fy, sc, mx, my);
      }
      g.drawImage(full, mx - (mx - fx) * sc, my - (my - fy) * sc, full.width * sc, full.height * sc);
    }
    // The inside of the scaled dark red line, filled up to the poster's own inner black line in the lighter red.
    // Each row (a column, on a top or bottom edge) walks inward from the line's scaled inner side, up to 30 px,
    // and ends at the last ink pixel of the first ink run it meets (a gap over 2 px ends a run). The ends give a
    // median per side; a row with no run, or one more than 5 px off the median, takes the previous row's end.
    function innerFill(g, sc, mx, my, T, D, L, R) {
      var WALK = 30, TOL = 5;
      function ink(x, y) { return x >= 0 && y >= 0 && x < P.w && y < P.h && dark[y * P.w + x] === 1; }
      // one side: lines are rows (or, for cols, columns) walked from s0 in direction dir, between from and to
      function side(cols, s0, dir, from, to) {
        var ends = [], i, k, start = Math.round(s0), first, last, gap, on, p, v, prev = null, med, sorted;
        for (i = from; i <= to; i++) {
          first = -1; last = -1; gap = 0;
          for (k = 0; k < WALK; k++) {
            p = start + dir * k;
            on = cols ? ink(i, p) : ink(p, i);
            if (on) { if (first < 0) first = k; last = k; gap = 0; }
            else if (first >= 0 && ++gap > 2) break;
          }
          ends.push(first < 0 ? null : start + dir * last);
        }
        sorted = ends.filter(function (e) { return e !== null; }).sort(function (a, b) { return a - b; });
        if (!sorted.length) return;
        med = sorted[sorted.length >> 1];
        for (i = 0; i < ends.length; i++) {
          v = ends[i];
          if (v === null || Math.abs(v - med) > TOL) v = prev === null ? med : prev;
          prev = v;
          var a = Math.min(start, v), b = Math.max(start, v), line = from + i;
          if (cols) g.fillRect(line, a, 1, b - a + 1); else g.fillRect(a, line, b - a + 1, 1);
        }
      }
      var xL = mx + (L.inn - mx) * sc, xR = mx + (R.inn - mx) * sc, yT = my + (T.inn - my) * sc, yB = my + (D.inn - my) * sc;
      g.save(); g.fillStyle = "rgb(224,37,27)";
      side(false, xL, 1, Math.ceil(yT) + 1, Math.floor(yB) - 1);
      side(false, xR, -1, Math.ceil(yT) + 1, Math.floor(yB) - 1);
      side(true, yT, 1, Math.ceil(xL) + 1, Math.floor(xR) - 1);
      side(true, yB, -1, Math.ceil(xL) + 1, Math.floor(xR) - 1);
      g.restore();
    }
    // The red border's outer edge on the poster: the sheet's painted pixels (halo and glow), mapped as drawn.
    function haloOf(full, fx, fy, sc, mx, my) {
      var a;
      try { a = full.getContext("2d").getImageData(0, 0, full.width, full.height).data; } catch (e) { return null; }
      var x0 = full.width, y0 = full.height, x1 = -1, y1 = -1, px, py;
      for (py = 0; py < full.height; py++) for (px = 0; px < full.width; px++) {
        if (!a[(py * full.width + px) * 4 + 3]) continue;
        if (px < x0) x0 = px; if (px > x1) x1 = px; if (py < y0) y0 = py; if (py > y1) y1 = py;
      }
      if (x1 < 0) return null;
      return { x0: mx + (fx + x0 - mx) * sc, y0: my + (fy + y0 - my) * sc,
               x1: mx + (fx + x1 + 1 - mx) * sc, y1: my + (fy + y1 + 1 - my) * sc };
    }
    // Hover: the cell's own traced edges and everything inside them as one silhouette, in one translucent
    // red layer, scaled by HOV (100%, the whole cell) about the cell's middle. Each cell's silhouette is made once.
    function silhouette(box) {
      var T = edge(box[1], box[0] + M, box[2] - M, false, 1), D = edge(box[3], box[0] + M, box[2] - M, false, -1),
          L = edge(box[0], box[1] + M, box[3] - M, true, 1), R = edge(box[2], box[1] + M, box[3] - M, true, -1);
      var G = GROW, xa = Math.max(0, L.band[0] - G), xb = Math.min(P.w - 1, R.band[1] + G),
          ya = Math.max(0, T.band[0] - G), yb = Math.min(P.h - 1, D.band[1] + G);
      var w = xb - xa + 1, h = yb - ya + 1, m = new Uint8Array(w * h), t = new Uint8Array(w * h), x, y, q;
      for (y = Math.max(0, T.band[0]); y <= Math.min(P.h - 1, D.band[1]); y++) for (x = Math.max(0, L.band[0]); x <= Math.min(P.w - 1, R.band[1]); x++) {
        var onEdge = (y >= T.band[0] && y <= T.band[1]) || (y >= D.band[0] && y <= D.band[1]) ||
                     (x >= L.band[0] && x <= L.band[1]) || (x >= R.band[0] && x <= R.band[1]);
        var inside = x > L.inn && x < R.inn && y > T.inn && y < D.inn;
        if (inside || (onEdge && dark[y * P.w + x])) m[(y - ya) * w + (x - xa)] = 1;
      }
      for (y = 0; y < h; y++) for (x = 0; x < w; x++) {
        if (!m[y * w + x]) continue;
        for (q = Math.max(0, x - G); q <= Math.min(w - 1, x + G); q++) t[y * w + q] = 1;
      }
      var off = document.createElement("canvas"); off.width = w; off.height = h;
      var og = off.getContext("2d");
      if (!og) return null;
      var out = og.createImageData(w, h), o = out.data;
      for (x = 0; x < w; x++) for (y = 0; y < h; y++) {
        if (!t[y * w + x]) continue;
        for (q = Math.max(0, y - G); q <= Math.min(h - 1, y + G); q++) {
          var i = (q * w + x) * 4; o[i] = 224; o[i + 1] = 37; o[i + 2] = 27; o[i + 3] = 255;
        }
      }
      og.putImageData(out, 0, 0);
      return { img: off, x: xa, y: ya, mx: (L.inn + R.inn) / 2, my: (T.inn + D.inn) / 2 };
    }
    // the month title's hover: the white letters printed in the black bar turn red, in place (no shrink)
    function titleShape(box) {
      var p = 3, xa = Math.max(0, Math.round(box[0]) + p), ya = Math.max(0, Math.round(box[1]) + p),
          xb = Math.min(P.w - 1, Math.round(box[2]) - p), yb = Math.min(P.h - 1, Math.round(box[3]) - p);
      var w = xb - xa + 1, h = yb - ya + 1;
      if (w < 2 || h < 2) return null;
      var off = document.createElement("canvas"); off.width = w; off.height = h;
      var og = off.getContext("2d");
      if (!og) return null;
      var m = new Uint8Array(w * h), x, y;
      for (y = 0; y < h; y++) for (x = 0; x < w; x++) {
        if (!dark[(y + ya) * P.w + (x + xa)]) m[y * w + x] = 1;
      }
      // Fill the enclosed counters (D, B, R) so the letters fill whole, not hollow strokes.
      var outside = new Uint8Array(w * h), q = [];
      var seed = function (i) { if (!m[i] && !outside[i]) { outside[i] = 1; q.push(i); } };
      for (x = 0; x < w; x++) { seed(x); seed((h - 1) * w + x); }
      for (y = 0; y < h; y++) { seed(y * w); seed(y * w + w - 1); }
      while (q.length) {
        var k = q.pop(), kx = k % w, ky = (k - kx) / w;
        if (kx > 0) seed(k - 1);
        if (kx < w - 1) seed(k + 1);
        if (ky > 0) seed(k - w);
        if (ky < h - 1) seed(k + w);
      }
      var out = og.createImageData(w, h), o = out.data;
      for (x = 0; x < w * h; x++) {
        if (!m[x] && outside[x]) continue;
        var i = x * 4; o[i] = 224; o[i + 1] = 37; o[i + 2] = 27; o[i + 3] = 255;
      }
      og.putImageData(out, 0, 0);
      return { img: off, x: xa, y: ya, mx: xa + w / 2, my: ya + h / 2, scale: 1, alpha: 0.92 };
    }
    function paintHover() {
      var g = cvHov.getContext("2d");
      if (!g) return;
      g.clearRect(0, 0, P.w, P.h);
      if (!dark || !hov) return;
      var s = shapes[hov];
      if (s === undefined) {
        var box = hov === "title" ? (barBox() || [P.w * 0.26, P.h * 0.024, P.w * 0.965, P.h * 0.106]) : dayBox(hov);
        s = shapes[hov] = box ? (hov === "title" ? titleShape(box) : silhouette(box)) : null;
      }
      if (!s) return;
      var sc = s.scale || HOV;
      g.save(); g.globalAlpha = s.alpha || 0.34;
      g.drawImage(s.img, s.mx - (s.mx - s.x) * sc, s.my - (s.my - s.y) * sc, s.img.width * sc, s.img.height * sc);
      g.restore();
    }
    function hover(k) { if (hov === k) return; hov = k; paintHover(); }
    // the chosen day in red; today's cell and the month's title pulse in the same red (CSS)
    function redraw(k) {
      if (arguments.length) want = k;
      paint(cv, dayBox(want));
      paint(cvToday, want ? null : dayBox(today), 1);   // today: 100%, and hidden while any day is chosen
      frame(cvTitle, barBox() || [P.w * 0.26, P.h * 0.024, P.w * 0.965, P.h * 0.106]);
      paintHover();
    }
    redraw.hover = hover;
    // the month's black title bar, found from its own ink: rows and columns that are mostly dark
    function barBox() {
      if (!dark) return null;
      var y0 = Math.round(P.h * 0.01), y1 = Math.round(P.h * 0.14), xs = Math.round(P.w * 0.25), xe = Math.round(P.w * 0.975), f = [], y, x, s;
      for (y = y0; y < y1; y++) { s = 0; for (x = xs; x < xe; x++) s += dark[y * P.w + x]; f.push(s / (xe - xs) >= 0.85); }
      var top = -1, bot = -1;
      for (y = 0; y < f.length; y++) if (f[y]) { if (top < 0) top = y; bot = y; }
      if (top < 0 || bot - top < P.h * 0.05) return null;
      top += y0; bot += y0;
      var cs = Math.round(P.w * 0.2), ce = Math.round(P.w * 0.975), c = [], a = top + 4, b = bot - 4;
      for (x = cs; x < ce; x++) { s = 0; for (y = a; y <= b; y++) s += dark[y * P.w + x]; c.push(s / (b - a + 1) >= 0.85); }
      var left = -1, right = -1;
      for (x = 0; x < c.length; x++) if (c[x]) { if (left < 0) left = x; right = x; }
      if (left < 0 || right - left < P.w * 0.3) return null;
      return [cs + left, top, cs + right, bot];
    }
    // a red frame drawn on the ink edge of the box, with the poster's glow
    function frame(target, box) {
      var g = target.getContext("2d");
      g.clearRect(0, 0, P.w, P.h);
      if (!box) return;
      g.shadowColor = "rgba(66,49,6,.95)"; g.shadowBlur = 12;
      g.strokeStyle = "#e0251b"; g.lineWidth = 9;
      g.strokeRect(box[0] - 2, box[1] - 2, box[2] - box[0] + 4, box[3] - box[1] + 4);
    }
    // the preview's size slider sends this (100 to 150); the page itself draws at pct
    document.addEventListener("borderpct", function (e) { pct = +e.detail || 110; redraw(); if (redraw.after) redraw.after(); });
    // the chosen day's red border as the screen sees it (viewport pixels), or null when no day is chosen
    redraw.halo = function () {
      if (!halo) return null;
      var sr = stage.getBoundingClientRect(), k = sr.width / P.w;
      return { top: sr.top + halo.y0 * k, bottom: sr.top + halo.y1 * k, left: sr.left + halo.x0 * k, right: sr.left + halo.x1 * k };
    };
    if (im.complete && im.naturalWidth) load(); else im.addEventListener("load", load);
    return redraw;
  }

  function priceText(n) {
    if (n.prices && n.prices.length) return n.prices.map(function (p) {
      return "$" + (Math.round(p * 100) / 100).toFixed(2).replace(/\.00$/, "");
    }).join(" / ");
    // price-like labels ($10, FREE, From $18); skip non-price labels like "???" or SOLD OUT
    if (n.label && (/\$|free/i.test(n.label))) return n.label;
    return typeof n.price === "number" && n.price ? "$" + n.price : "";
  }

  var EMBED = /[?&]page=/.test(location.search);      // framed in nofuntroy.com by the code block
  var SHARE_I = document.getElementById("share").innerHTML;

  // On a slow network the calendar comes first: the list's posters wait until its picture is in (or failed).
  var waiting = [];
  function afterCal(f) { if (waiting) waiting.push(f); else f(); }
  function calIn() { var w = waiting || []; waiting = null; w.forEach(function (f) { f(); }); }

  // Shared horizontal show card: rows below the calendar and the day popup use this exact
  // component/CSS. Fixed poster column left with its real aspect ratio; right column top-aligned:
  // compact date (+ start time for upcoming), clamped title (full title in title/alt),
  // SOLD OUT badge, optional price + TICKETS for upcoming only (past cards omit both).
  function makeCard(n, lazy) {
    var li = el("li", "night");
    li.dataset.day = n.start.slice(0, 10);
    li.dataset.uid = n.uid;
    li.dataset.end = n.end;
    var dims = null;
    if (n.poster) {
      if (n.poster_w && n.poster_h) dims = [n.poster_w, n.poster_h];
    } else if (n.image && n.image_w && n.image_h) {
      dims = [n.image_w, n.image_h];
    }
    if (dims) li.style.setProperty("--ar", dims[0] + " / " + dims[1]);
    var past = ended(n);
    if (past) li.classList.add("was");
    li.style.setProperty("--ps", posterShare(n, past));
    var fl = el("span", "flyer");
    var pic = el("img"); pic.alt = n.title || ""; pic.className = "pic";
    var chain = [], dimsChain = [];
    if (n.small) { chain.push(n.small); dimsChain.push([n.poster_w, n.poster_h]); }
    if (n.poster) { chain.push(n.poster); dimsChain.push([n.poster_w, n.poster_h]); }
    if (n.image) { chain.push(n.image + "?format=750w"); dimsChain.push([n.image_w, n.image_h]); }
    chain.push(LOGO); dimsChain.push(null);
    function setAr(d) {
      if (d && d[0] && d[1]) li.style.setProperty("--ar", d[0] + " / " + d[1]);
      else li.style.removeProperty("--ar");
    }
    var at = 0;
    if (lazy) { pic.loading = "lazy"; afterCal(function () { pic.src = chain[0]; }); }
    else pic.src = chain[0];
    pic.onerror = function () { at++; if (at < chain.length) { pic.src = chain[at]; setAr(dimsChain[at]); } };
    pic.addEventListener("load", function () { place(); tell(); });
    fl.appendChild(pic);
    li.appendChild(fl);
    var d = day0(n.start);
    var info = el("div", "info");
    info.appendChild(el("div", "date", DOW[d.getDay()] + ", " + NAMES[d.getMonth()].slice(0, 3) + " " + d.getDate() +
      (past ? "" : " · " + clock(n.start))));
    var title = el("h3", "title"), tl = n.page ? el("a", "", n.title || "") : el("span", "", n.title || "");
    if (n.page) { tl.href = n.page; if (EMBED) tl.target = "_blank"; }     // in the Squarespace page a show opens beside it
    title.title = n.title || ""; title.appendChild(tl);
    info.appendChild(title);
    var act = el("div", "act");
    if (!past) {
      var pt = priceText(n);
      if (pt) act.appendChild(el("span", "chip price", pt));
    }
    if (!past && n.ticket_url) {
      // sold out: the same ticket link, but the button says SOLD OUT and there is no TICKETS
      var a = n.sold_out ? el("a", "chip btn soldout", "SOLD OUT") : el("a", "chip btn tix", "TICKETS");
      a.href = n.ticket_url; a.target = "_blank"; a.rel = "noopener";
      act.appendChild(a);
    } else if (n.sold_out) act.appendChild(el("span", "chip soldout", "SOLD OUT"));
    if (n.page) {
      var sh = el("button", "chip btn shr"); sh.type = "button"; sh.innerHTML = SHARE_I; sh.setAttribute("aria-label", "Share " + (n.title || "this show")); sh.title = "Share this show";
      sh.addEventListener("click", function () { share(new URL(n.page, location.href).href, n.title, sh); });
      act.appendChild(sh);
    }
    info.appendChild(act);
    li.appendChild(info);
    return li;
  }

  // Rows below the calendar: upcoming shows only; no heading or month labels.
  function renderList() {
    var box = document.getElementById("list");
    if (!box) return;
    nights.forEach(function (n) {
      if (n.closed) return;                          // no closures in the upcoming list
      if (ended(n)) return;                          // upcoming rows: tonight and later; past cells stay tappable on the grid
      box.appendChild(makeCard(n, true));
    });
  }

  // Phones: the grid is too narrow for flyers, so the chosen day's shows appear under it.
  function showDay() {
    var grid = document.getElementById("grid"), box = grid.querySelector(".daylist");
    if (selected && closedDays[selected]) selected = null;
    grid.querySelectorAll(".sel").forEach(function (c) { c.classList.remove("sel"); });
    box.textContent = "";
    box.classList.toggle("empty", !selected);
    if (selected && box.classList.contains("pop")) {
      var x = el("button", "x", "×"); x.type = "button"; x.setAttribute("aria-label", "Close");
      x.addEventListener("click", function () { selected = null; showDay(); });
      box.appendChild(x);
    }
    if (selected) {
      var c = grid.querySelector('[data-day="' + selected + '"]');
      if (c) c.classList.add("sel");
    }
    if (trace) trace(selected);
    pinGrid();
    if (selected) {
      var ol = el("ol");
      (byDay[selected] || []).filter(function (n) { return !n.closed; }).forEach(function (n) {
        // same shared card as the list rows
        ol.appendChild(makeCard(n));
      });
      if (ol.childNodes.length) box.appendChild(ol);
      else box.appendChild(el("p", "none", "Nothing is listed on nofuntroy.com for this night."));
      if (ol.childNodes.length > 1 && byDay[selected].some(function (n) { return n.page; })) {                // two shows: one link for the whole night
        var both = el("button", "btn both", "Share this night"), night = selected; both.type = "button"; both.insertAdjacentHTML("afterbegin", SHARE_I);
        both.addEventListener("click", function () { share(new URL("shows/" + night + ".html", location.href).href, "No Fun shows", both); });
        box.appendChild(both);
      }
    }
    place();
    tell();
  }

  // Sticky calendar: with a day chosen, the calendar block (grid, and on phones the day's shows under it) pins
  // so the day's cell, its red border and the pop-up stay on screen. CSS sticky can only travel within its
  // parent (#calpar, which ends where the upcoming list starts), so the block releases there and scrolls on.
  // top = min(0, 12 - cellTop, viewport - 12 - cellBottom), all measured inside the block (scrolling does not change them).
  // No chosen day: no class, no --stick-top, the block scrolls as it always did.
  function pinGrid() {
    var g = document.getElementById("grid");
    if (!g) return;
    var cell = selected && !framed ? g.querySelector('[data-day="' + selected + '"]') : null;
    g.classList.toggle("pin", !!cell);
    if (!cell) { g.style.removeProperty("--stick-top"); return; }
    var ring = trace && trace.halo ? trace.halo() : null;     // the poster's red border, when drawn
    var gr = g.getBoundingClientRect(), cr = cell.getBoundingClientRect();
    var top = (ring ? ring.top : cr.top) - gr.top, bottom = (ring ? ring.bottom : cr.bottom) - gr.top;
    var M = 12, t = Math.min(0, M - top, window.innerHeight - M - bottom);
    g.style.setProperty("--stick-top", Math.round(t) + "px");
  }

  // The No Fun logo, for a show with no poster of its own.
  var LOGO = "preview/assets/nofun-logo.png";
  // Poster price: highest ticket price when known (as old flyer_px did), else the known n.price.
  function posterPrice(n) {
    if (n.prices && n.prices.length) return Math.max.apply(null, n.prices);
    return typeof n.price === "number" ? n.price : 0;
  }
  // d695025's old popup poster rule: 170px base, +25px per $5 above $5, cap 300.
  function posterWidth(n) {
    var p = posterPrice(n);
    return Math.min(300, 170 + Math.max(0, Math.floor((p - 5) / 5)) * 25);
  }
  // The poster's share of the card's poster column (CSS --slot): the old 170..300px range becomes
  // 150..180px of a 180px column, as before, and scales the same way in the narrower phone column.
  // Past shows have no displayed price, so they use the neutral 152px poster.
  function posterShare(n, past) {
    var px = past ? 152 : Math.round(150 + (posterWidth(n) - 170) * 30 / 130);
    return (px / 180).toFixed(3);
  }

  // Put the popup right under the tapped day, or right over it when there's more room there on screen.
  var glideBox = null, glideTop = 0, glideLeft = 0, glideUp = null, glideT = 0;
  var calm = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: true };
  function place() {
    var box = document.querySelector(".pstage .daylist.pop");
    if (!box || !selected || box.classList.contains("empty")) { glideBox = null; return; }
    var cell = document.querySelector('.hit[data-day="' + selected + '"]');
    if (!cell) return;
    var stage = box.parentNode, sr = stage.getBoundingClientRect(), cr = cell.getBoundingClientRect();
    // Above or below the chosen day's red border (halo and glow) with 20px clear; without the border, the cell with 6px.
    var ring = trace && trace.halo ? trace.halo() : null, ref = ring || cr, gap = ring ? 20 : 6;
    var w = box.offsetWidth, h = box.offsetHeight;
    var side = phone.matches ? (sr.width - Math.min(w, sr.width)) / 2 : 8;
    var left = cr.left + cr.width / 2 - sr.left - w / 2;
    left = Math.max(side, Math.min(left, sr.width - w - side));
    // the part of this page the reader can see (never above the iframe's own top edge)
    var vTop, vBot;
    if (!framed) { vTop = 0; vBot = window.innerHeight; }
    else if (seen) { vTop = seen.top; vBot = seen.bottom; }  // the poster's visible part, from the observer below
    else if (view) { vTop = -view.top; vBot = vTop + view.vh; }
    else { vTop = sr.top; vBot = sr.bottom; }               // no word from the page: keep it on the poster
    vTop = Math.max(vTop, 0);
    var above = ref.top - Math.max(vTop, sr.top) - gap, below = vBot - ref.bottom - gap;
    // Open above only when the whole popup fits there; otherwise open below (the page can grow/scroll to it).
    var up = h <= above && (h > below || above >= below);
    var top = up ? ref.top - sr.top - gap - h : ref.bottom - sr.top + gap;
    // Follow the scroll (Hunter 12-20): while the day is on screen, keep the whole popup on screen too,
    // sliding it along the visible part; it may then cover part of its own day's row.
    if (ref.bottom > vTop && ref.top < vBot && h + 16 <= vBot - vTop) {
      var st = sr.top + top, lo2 = vTop + 8, hi2 = vBot - 8 - h;
      if (st < lo2) top += lo2 - st; else if (st > hi2) top -= st - hi2;
    }
    // Slide, don't jump (Hunter 12-20): when the popup flips sides, moves to another day, or jumps more than
    // 40px in one go, it glides there; small per-frame scroll follows stay instant so it never trails the page.
    var nl = Math.round(left), nt = Math.round(top);
    if (glideBox === box && !calm.matches && (up !== glideUp || Math.abs(nt - glideTop) > 40 || Math.abs(nl - glideLeft) > 40)) {
      box.classList.add("glide"); clearTimeout(glideT);
      glideT = setTimeout(function () { box.classList.remove("glide"); }, 260);
    }
    glideBox = box; glideTop = nt; glideLeft = nl; glideUp = up;
    box.style.left = nl + "px"; box.style.top = nt + "px";
    box.classList.toggle("up", up);
    if (reveal && (!framed || view)) {
      reveal = false;
      var bt = box.getBoundingClientRect().top, bb = bt + h;
      var lo = Math.min(bt, up ? bt : ref.top), hi = Math.max(bb, up ? ref.bottom : bb);
      if (!framed) {
        var dy = hi + 12 > window.innerHeight ? hi + 12 - window.innerHeight : 0;
        if (lo - dy < 12) dy = lo - 12;
        if (dy && window.scrollBy) window.scrollBy({ top: dy, behavior: "smooth" });
      } else parent.postMessage({ type: "nofun-cal-reveal", top: lo + (window.scrollY || 0), bottom: hi + (window.scrollY || 0) }, "*");
    }
  }

  // A link to a day opens the calendar on it: #26-12-20 or #2026-12-20. The Squarespace block passes its
  // page's hash in, and sends a new one when the page's hash changes, so nofuntroy.com/store#26-12-20 works.
  function gotoHash(h) {
    var m = /^#?(\d{4}|\d{2})-(\d{1,2})-(\d{1,2})$/.exec(h || "");
    if (!m) return false;
    var y = m[1].length === 2 ? 2000 + +m[1] : +m[1], mo = +m[2] - 1, d = +m[3], mi = y * 12 + mo;
    if (mo < 0 || mo > 11 || d < 1 || d > 31) return false;
    if (!posterMonths.length || posterMonths.indexOf(mi) < 0) return false;
    cur = mi; selected = y + "-" + pad(mo + 1) + "-" + pad(d); reveal = true;
    render();
    var c = document.querySelector('#grid .cell[data-day="' + selected + '"], #grid .hit[data-day="' + selected + '"]');
    if (c) {
      if (framed) { var r = c.getBoundingClientRect(); parent.postMessage({ type: "nofun-cal-reveal", top: r.top, bottom: r.bottom }, "*"); }
      else c.scrollIntoView({ block: "center" });
    }
    return true;
  }
  window.addEventListener("hashchange", function () { gotoHash(location.hash); });
  window.addEventListener("message", function (e) {
    if (framed && e.source === window.parent && e.data && e.data.type === "nofun-cal-goto") gotoHash(e.data.hash);
  });

  // Rows of upcoming shows under the Add-to-calendar row; month (poster) is always shown.
  renderList();
  if (!gotoHash(location.hash)) render();
  if (!document.querySelector(".pstage")) calIn();      // no month picture to wait for
  applyView();
  function askView() {
    if (framed) parent.postMessage({ type: "nofun-cal-where" }, "*");
    else applyView();
  }
  if (framed) askView();
  addEventListener("resize", function () { askView(); pinGrid(); });
  // Re-place the popup as the page scrolls. In the Squarespace frame this page never sees the scroll, but an
  // IntersectionObserver still reports which part of the poster is on the reader's screen (to ~1% of its height).
  var seen = null, placing = 0;
  function replace() { if (!placing) placing = requestAnimationFrame(function () { placing = 0; place(); }); }
  if (!framed) addEventListener("scroll", replace, { passive: true });
  else if (window.IntersectionObserver) {
    var steps = []; for (var i = 0; i <= 100; i++) steps.push(i / 100);
    new IntersectionObserver(function (es) {
      var r = es[es.length - 1].intersectionRect;
      seen = r.height > 0 ? { top: r.top, bottom: r.bottom } : null; replace();
    }, { threshold: steps }).observe(document.getElementById("grid"));
  }

  // Share: the phone's own share sheet where there is one, else copy the link.
  // The Squarespace code block passes its page's address as ?page=, so the share is the events page itself.
  var shareBtn = document.getElementById("share");
  function shareUrl() {
    var p = (location.search.match(/[?&]page=([^&]+)/) || [])[1];
    try { p = p && decodeURIComponent(p); } catch (e) { p = null; }
    if (p && /^https:\/\/[^\s"<>]+$/.test(p)) return p;
    if (/^https:\/\//.test(document.referrer || "") && window.parent !== window) return document.referrer;
    return location.href.split(/[?#]/)[0];
  }
  function copied(ok, url, b) {
    if (!ok) { window.prompt("Link:", url); return; }
    var was = b.title; b.classList.add("done"); b.title = "Link copied";
    var tip = el("span", "copied", "Link copied"); tip.setAttribute("role", "status"); b.appendChild(tip);
    setTimeout(function () { b.classList.remove("done"); b.title = was; tip.remove(); }, 2000);
  }
  function share(url, title, b) {
    if (navigator.share) {
      navigator.share({ title: title, url: url }).catch(function (e) {
        if (e && e.name === "AbortError") return;   // they closed the share sheet
        copy(url, b);
      });
    } else copy(url, b);
  }
  shareBtn.addEventListener("click", function () { share(shareUrl(), "No Fun shows", shareBtn); });
  function copy(url, b) {
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject())
      .then(function () { copied(true, url, b); }, function () { copied(false, url, b); });
  }
  if (window.ResizeObserver) new ResizeObserver(tell).observe(document.body);
  addEventListener("load", tell); tell();
})();
"""


# ---------------------------------------------------------------- main


def write_site(nights: list[Night], out: Path, site_url: str, force: bool,
               now: datetime | None = None, details: bool = False,
               fetch_images: bool = False) -> bool:
    """Write the page, the feeds and the show pages; return False when the nights are unchanged."""
    now = now or datetime.now(tz=TZ)
    out.mkdir(parents=True, exist_ok=True)
    # A change to the page's design also counts, so a new layout goes out even on a quiet day.
    posters = load_posters(out)
    cache_closed_days(out, posters)
    apply_picks(nights, out)
    previous = {}
    try:
        previous = {e["uid"]: e for e in json.loads((out / "events.json").read_text("utf-8")).get("nights", [])}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if details:
        add_eventbrite_details(nights, previous, now)
    fill_image_sizes(nights, out, fetch_remote=fetch_images, previous=previous)
    small_copies(nights, posters, out)
    book = show_pages.give_addresses(nights, show_pages.read_book(out))
    feed = in_feed(nights, now)
    new = digest(nights + feed)                      # the feed moves on every day, also when no night changed
    look = hashlib.sha256((TEMPLATE + STYLE + SCRIPT + Path(show_pages.__file__).read_text("utf-8") + site_url + str(SHOW_PAGE_LINKS) + json.dumps(posters, sort_keys=True)
                           + json.dumps(load_closed_days())).encode("utf-8")).hexdigest()[:12]
    old_file = out / "events.json"
    if not force and old_file.exists():
        try:
            old = json.loads(old_file.read_text("utf-8"))
            if old.get("digest") == new and old.get("look") == look and all((out / n.page).exists() for n in nights if n.page):
                return False
        except ValueError:
            pass
    (out / "index.html").write_text(build_html(nights, site_url, now, posters), "utf-8")
    (out / "calendar.ics").write_bytes(build_ics(feed, now).encode("utf-8"))
    show_pages.write(nights, book, out, site_url, now, build_ics, SHOW_PAGE_LINKS)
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
    feed_nights = nights_from_feed(feed)
    # The Eventbrite organizer page is read only for a live build; a saved --feed (tests, replays) stays offline.
    eb_page = organizer_page() if not a.feed else None
    eb = organizer_nights(eb_page)
    if not a.feed and eb_page is None:
        print("could not read the Eventbrite organizer page; using the feed and extra nights", file=sys.stderr)
    extra = load_extra_nights()
    nights = merge_sources(eb, feed_nights, extra)
    print(f"sources: eventbrite {len(eb)}, feed {len(feed_nights)}, extra {len(extra)} -> {len(nights)} nights")
    if not (feed.get("upcoming") or []) and not a.force:
        print("the shows list had no upcoming nights; keeping the last build", file=sys.stderr)
        return 3
    changed = write_site(nights, a.out, a.site_url, a.force, details=True, fetch_images=True)
    print(f"{len(nights)} nights, {'written' if changed else 'unchanged'} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
