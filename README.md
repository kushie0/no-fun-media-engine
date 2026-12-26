# No Fun shows calendar (test)

A calendar of upcoming No Fun shows, built from the public shows page on
nofuntroy.com and served by GitHub Pages, so it can be framed on the Squarespace
site and subscribed to from phone calendars.

This branch (`gh-pages`) is a test home inside `no-fun-media-engine`. It shares no
history with `main` and nothing here touches the engine. It will move to its own
repo later.

## What is here

| File | What it is |
|---|---|
| `index.html` | The calendar page (list view, plus a month grid on wider screens) |
| `calendar.ics` | Subscription feed for Apple, Google and Outlook calendars |
| `events.json` | The same nights as data |
| `shows/` | A page (and `.ics`) per show and per night, made by `show_pages.py`; `links.json` keeps each show's address, never delete it |
| `sitemap.xml`, `robots.txt` | For search engines |
| `build.py` | Rebuilds the three files above from `https://www.nofuntroy.com/events?format=json` |
| `squarespace/code-block.html` | The block to paste into Squarespace, once |
| `.github/workflows/refresh.yml` | Rebuilds and commits when the nights change |
| `tests/` | `python -m unittest discover -s tests` |
| `ROADMAP.md` | What comes next, including which data fixes go to the REVIEW page |

Only public facts from the shows page go out: titles, dates and times, flyers,
ticket links and the price or FREE line. The shows page itself stays the source
of truth; this calendar only reads it.

## Addresses (once Pages is on for this branch)

- Page: https://kushie0.github.io/no-fun-media-engine/
- Feed: https://kushie0.github.io/no-fun-media-engine/calendar.ics
- Phone subscribe link: webcal://kushie0.github.io/no-fun-media-engine/calendar.ics

## Turning it on

1. Repo **Settings → Pages → Build and deployment**: Source *Deploy from a branch*,
   branch `gh-pages`, folder `/ (root)`, **Save**. The page appears a minute or two later.
2. Squarespace (Core plan or higher, which allows JavaScript and iframes in code blocks):
   make a page that is not in the navigation, add a **Code** block, paste
   `squarespace/code-block.html`, save, and check the published page in a private window.
   The editor often shows embeds blank; the live page is what counts.

## Refreshing

`python build.py --out .` rewrites the site only when the nights changed. GitHub runs
scheduled workflows only from a repo's default branch, so on this test branch the
workflow runs on each push, not daily. In a calendar-only repo (default branch holds
`refresh.yml`, site in `docs/`) it runs every morning at 5:15 AM Eastern and has a
**Run workflow** button.

Build locally from a saved feed: `python build.py --feed tests/fixtures/feed_2026-12-11.json --out /tmp/site`.

## Monthly poster

When a month has its poster, the calendar shows that poster with a tap area over each day.
Tapping a day shows that night's shows (flyer, time, tickets) from nofuntroy.com under it.
Months without a poster use the regular grid.

To add a month:

1. Save the poster as `posters/YYYY-MM.jpg` (a full-size export, not a screenshot, looks best).
2. Add an entry to `posters/posters.json`: `first` is the date in the poster's top-left day box,
   `w`/`h` the image size, `xs` the 8 vertical grid lines and `ys` the row lines, in image pixels.
3. Push. The refresh workflow rebuilds the page.
