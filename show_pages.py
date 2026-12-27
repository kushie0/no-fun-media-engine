"""A page for every show and every night, for sharing and for search engines. Called by build.py.

    shows/2026-12-26-pony-in-the-pancake.html    one show: poster, time, price, tickets, add to calendar, share
    shows/2026-12-26-pony-in-the-pancake.ics     the same show for a phone's calendar
    shows/2026-12-26.html                        a night: its shows, or straight on to its only one
    shows/links.json                             which address each show was given
    sitemap.xml, robots.txt

An address that was given out keeps working: a new title keeps it, a show that moves to another date gets a new one and the old one leads there,
a show taken off the calendar before it happened says so. Pages of past shows stay.
"""
from __future__ import annotations

import html
import json
import re
import unicodedata
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

VENUE = "No Fun, 275 River St, Troy, NY"
CLOSED = re.compile(r"^\s*closed\b", re.I)
esc = html.escape


def slug(title: str) -> str:
    s = unicodedata.normalize("NFKD", title.replace("&", " and ").replace("’", "").replace("'", "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s if len(s) <= 50 else s[:51].rsplit("-", 1)[0]) or "show"


def give_addresses(nights: list, book: dict) -> dict:
    """Sets n.page on every show and brings `book` (uid -> {file, start, old}) up to date."""
    here = {n.uid for n in nights}
    taken = {f: uid for uid, b in book.items() for f in [b["file"], *b["old"]]}
    for n in nights:
        n.page = None
        if CLOSED.match(n.title):
            continue
        day, b = n.start[:10], book.get(n.uid)
        if not b or b["file"][:10] != day:
            base = f"{day}-{slug(n.title)}"
            if not b and (was := taken.get(base)) and was not in here:      # the same show, now listed by another source: it keeps its address
                b = book[n.uid] = book.pop(was)
                taken.update({f: n.uid for f in [b["file"], *b["old"]]})
            file = next(f for f in (base if k < 2 else f"{base}-{k}" for k in range(1, 99)) if taken.get(f, n.uid) == n.uid)
            old = [f for f in ([b["file"], *b["old"]] if b else []) if f != file]
            b = book[n.uid] = {"file": file, "start": n.start, "old": old}
            taken[file] = n.uid
        b["start"] = n.start
        n.page = f"shows/{b['file']}.html"
    return book


def when(iso: str) -> str:
    d = datetime.fromisoformat(iso)
    return f"{d:%A, %B} {d.day}, {d.year}"


def clock(iso: str) -> str:
    d = datetime.fromisoformat(iso)
    return f"{d.hour % 12 or 12}{f':{d.minute:02d}' if d.minute else ''} {'PM' if d.hour > 11 else 'AM'}"


def price(n) -> str:
    if n.prices:
        return " / ".join("$" + f"{p:.2f}".removesuffix(".00") for p in n.prices)
    if n.label and re.search(r"\$|free", n.label, re.I):
        return n.label
    return f"${n.price}" if n.price else ""


def picture(n, site: str) -> str | None:
    return site + n.poster if n.poster else n.image + "?format=1000w" if n.image else None


def facts(n) -> str:
    return " · ".join(filter(None, [clock(n.start), n.doors, price(n), n.age, "SOLD OUT" if n.sold_out else ""]))


def event_data(n, site: str) -> str:
    name, _, street = (n.venue or VENUE).partition(", ")
    street, _, town = street.partition(", ")
    town, _, state = town.partition(", ")
    e = {"@context": "https://schema.org", "@type": "Event", "name": n.title, "startDate": n.start, "endDate": n.end, "url": site + n.page,
         "eventStatus": "https://schema.org/EventScheduled", "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
         "location": {"@type": "Place", "name": name, "address": {"@type": "PostalAddress", "streetAddress": street, "addressLocality": town, "addressRegion": state, "addressCountry": "US"}},
         "organizer": {"@type": "Organization", "name": "No Fun", "url": "https://www.nofuntroy.com"}}
    if p := picture(n, site):
        e["image"] = [p]
    if n.about:
        e["description"] = n.about
    low = n.prices[0] if n.prices else 0 if re.search(r"free", n.label or "", re.I) else n.price
    if low is not None:
        e["offers"] = {"@type": "Offer", "price": f"{low:.2f}", "priceCurrency": "USD", "url": n.ticket_url or site + n.page,
                       "availability": "https://schema.org/" + ("SoldOut" if n.sold_out else "InStock")}
    return json.dumps(e, ensure_ascii=False).replace("<", "\\u003c")


def google(n) -> str:
    utc = lambda s: datetime.fromisoformat(s).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode({
        "action": "TEMPLATE", "text": n.title, "dates": f"{utc(n.start)}/{utc(n.end)}", "location": n.venue or VENUE, "details": n.ticket_url or n.page_url})


STYLE = """
:root{color-scheme:dark}*{box-sizing:border-box;min-width:0}
body{margin:0;background:#000;color:#fff;font:17px/1.45 "Poppins","Helvetica Neue",Arial,sans-serif;overflow-wrap:anywhere}
a{color:inherit}header,main,footer{max-width:1080px;margin:auto;padding:14px 16px}header a{font-weight:600;text-underline-offset:4px;display:inline-block;padding:10px 0}
.show{display:grid;gap:18px;padding:4px 0 28px}.show+.show{border-top:1px solid #2a2a2a;padding-top:28px}
.pic{display:block;width:100%;max-height:78vh;object-fit:contain;object-position:left top}
h1,h2.t{margin:0 0 10px;font-size:clamp(26px,5vw,42px);line-height:1.12;font-weight:600;text-wrap:balance}h2.t a{text-decoration:none}
.day{margin:0;font-size:19px;font-weight:600}.facts,.where{margin:4px 0;color:#c9c9c9}.about{margin:14px 0 0;max-width:62ch}
.acts{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0 0}.b{display:inline-flex;align-items:center;justify-content:center;min-height:46px;padding:0 16px;border:1px solid #fff;background:none;color:#fff;font-family:inherit;font-size:15px;font-weight:600;line-height:1;text-decoration:none;cursor:pointer}
.b:hover,.b:focus-visible{background:#fff;color:#000}.b.tix{background:#fff;color:#000}.b.tix:hover{opacity:.85}.b.out{border-color:#ff5a50;color:#ff5a50}
.was{display:none;margin:14px 0 0;font-weight:600}.past .was{display:block}.past :is(.tix,.out,.add,.facts){display:none}
footer{border-top:1px solid #2a2a2a;color:#c9c9c9}
@media(min-width:760px){.show{grid-template-columns:minmax(0,5fr) minmax(0,6fr);gap:36px}}
"""

SCRIPT = """
document.querySelectorAll('.show').forEach(function(s){
  if(new Date(s.dataset.end)<new Date())s.classList.add('past');
  var p=s.querySelector('.pic');if(p)p.onerror=function(){var n=(p.dataset.next||'').split(' ').filter(Boolean),x=n.shift();p.dataset.next=n.join(' ');if(x)p.src=x;else p.remove()};
  var b=s.querySelector('.share'),t=b.textContent,u=new URL(b.dataset.url,location.href).href;
  function done(){b.textContent='Link copied';setTimeout(function(){b.textContent=t},2500)}
  function copy(){(navigator.clipboard?navigator.clipboard.writeText(u):Promise.reject()).then(done,function(){b.textContent=u})}
  b.addEventListener('click',function(){if(navigator.share)navigator.share({title:b.dataset.title,url:u}).catch(function(e){if(!e||e.name!=='AbortError')copy()});else copy()});
});
"""


def show_html(n, alone: bool) -> str:
    pics = [f"../{p}" for p in (n.small, n.poster) if p] + ([n.image + "?format=1000w"] if n.image else [])
    size = (n.poster_w, n.poster_h) if n.poster else (n.image_w, n.image_h)
    file = Path(n.page).name
    title = f"<h1>{esc(n.title)}</h1>" if alone else f'<h2 class="t"><a href="{file}">{esc(n.title)}</a></h2>'
    pic = "" if not pics else (f'<img class="pic" src="{esc(pics[0])}" data-next="{esc(" ".join(pics[1:]))}" alt="Poster: {esc(n.title)}"'
                               + (f' width="{size[0]}" height="{size[1]}" style="height:auto"' if all(size) else "") + ">")
    tickets = "" if not n.ticket_url else f'<a class="b {"out" if n.sold_out else "tix"}" href="{esc(n.ticket_url)}" target="_blank" rel="noopener">{"SOLD OUT" if n.sold_out else "TICKETS"}</a>'
    return f"""<article class="show" data-end="{esc(n.end)}">
<div>{pic}</div>
<div>
{title}
<p class="day">{when(n.start)}</p>
<p class="facts">{esc(facts(n))}</p>
<p class="where">{esc(n.venue or VENUE)}</p>
{f'<p class="about">{esc(n.about)}</p>' if n.about else ''}
<p class="was">This show has passed.</p>
<div class="acts">{tickets}<button class="b share" type="button" data-url="{file}" data-title="{esc(n.title)}">Share</button>
<a class="b add" href="{file[:-5]}.ics">Add to Apple or Outlook</a><a class="b add" href="{esc(google(n))}" target="_blank" rel="noopener">Add to Google</a></div>
</div>
</article>"""


def page(site: str, address: str, title: str, about: str, body: str, image: str | None = None, size=(None, None), data: str = "", canonical: str | None = None,
         go: str | None = None, back: str = "", listed: bool = True) -> str:
    url = site + (canonical or address)
    tags = [("og:type", "website"), ("og:site_name", "No Fun"), ("og:title", title), ("og:description", about), ("og:url", url)]
    if image:
        tags += [("og:image", image), *([("og:image:width", size[0]), ("og:image:height", size[1])] if all(size) else []), ("og:image:alt", f"Poster: {title}")]
    meta = "\n".join(f'<meta property="{k}" content="{esc(str(v))}">' for k, v in tags)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} | No Fun, Troy NY</title>
<meta name="description" content="{esc(about)}">
{meta}
<meta name="twitter:card" content="{'summary_large_image' if image else 'summary'}">
<link rel="canonical" href="{esc(url)}">
{f'<meta http-equiv="refresh" content="0; url={esc(go)}">' if go else ''}{'' if listed else '<meta name="robots" content="noindex">'}
{f'<script type="application/ld+json">{data}</script>' if data else ''}
<style>{STYLE}</style>
</head>
<body>
<header><a href="../index.html{back}">← All No Fun shows</a></header>
<main>
{body}
</main>
<footer>No Fun · 275 River St, Troy, NY · <a href="https://www.nofuntroy.com">nofuntroy.com</a></footer>
<script>{SCRIPT}</script>
</body>
</html>
"""


def summary(n) -> str:
    d = datetime.fromisoformat(n.start)
    return f"{d:%a, %b} {d.day}, {d.year} · {facts(n)} · {(n.venue or VENUE).split(',')[0]}, Troy NY"


def write(nights: list, book: dict, out: Path, site: str, now: datetime, ics, listed: bool = True) -> None:
    """ics: build.build_ics. listed: the sitemap names the show pages. Files of shows that are no longer in `nights` because they are long past are left alone."""
    folder, site = out / "shows", site.rstrip("/") + "/"
    folder.mkdir(parents=True, exist_ok=True)
    forward = lambda to, about: page(site, f"shows/{to}.html", about, "This show's page has moved.", f'<p><a href="{to}.html">{esc(about)}</a></p>', go=f"{to}.html", listed=False)
    shows, by_day = [n for n in nights if n.page], {}
    for n in shows:
        d, image = n.start[:10], picture(n, site)
        by_day.setdefault(d, []).append(n)
        size = (n.poster_w, n.poster_h) if n.poster else (None, None)
        (out / n.page).write_text(page(site, n.page, n.title, summary(n), show_html(n, True), image, size, event_data(n, site), back="#" + d), "utf-8")
        (out / n.page).with_suffix(".ics").write_bytes(ics([n], now).encode("utf-8"))
        for old in book[n.uid]["old"]:
            (folder / f"{old}.html").write_text(forward(Path(n.page).stem, n.title), "utf-8")
    for d, ns in by_day.items():
        first, title = ns[0], " + ".join(n.title for n in ns)
        size = (first.poster_w, first.poster_h) if first.poster else (None, None)
        about = summary(first) if len(ns) == 1 else f"{when(first.start)} · {len(ns)} shows"
        one = Path(first.page).name if len(ns) == 1 else None
        body = "\n".join(show_html(n, False) for n in ns)
        (folder / f"{d}.html").write_text(page(site, f"shows/{d}.html", title, about, body, picture(first, site), size, back="#" + d, canonical=first.page if one else None, go=one), "utf-8")
    here = {n.uid for n in nights}
    for uid, b in book.items():
        if uid not in here and datetime.fromisoformat(b["start"]) > now:
            gone = page(site, f"shows/{b['file']}.html", "Not on the calendar", "This show is not on No Fun's calendar right now.",
                        "<h1>This show is not on the calendar right now</h1><p>It may have moved or been cancelled.</p>", listed=False)
            for f in [b["file"], *b["old"]]:
                (folder / f"{f}.html").write_text(gone, "utf-8")
            (folder / f"{b['file']}.ics").unlink(missing_ok=True)
            if b["start"][:10] not in by_day and (folder / f"{b['start'][:10]}.html").exists():
                (folder / f"{b['start'][:10]}.html").write_text(gone, "utf-8")
    pages = ["", *sorted(n.page for n in shows), *(f"shows/{d}.html" for d, ns in sorted(by_day.items()) if len(ns) > 1)] if listed else [""]
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                     + "".join(f"<url><loc>{esc(site + p)}</loc></url>\n" for p in pages) + "</urlset>\n", "utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {site}sitemap.xml\n", "utf-8")
    (folder / "links.json").write_text(json.dumps(book, indent=1, sort_keys=True) + "\n", "utf-8")


def read_book(out: Path) -> dict:
    """Without the book every address would be given out anew, so a broken one stops the build."""
    file = out / "shows/links.json"
    return json.loads(file.read_text("utf-8")) if file.exists() else {}
