"""Run: python -m unittest discover -s tests"""
import contextlib
import dataclasses
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build  # noqa: E402

FEED = json.loads((ROOT / "tests/fixtures/feed_2026-12-11.json").read_text("utf-8"))
NOW = datetime(2026, 12, 11, 16, 0, tzinfo=build.TZ)


class Build(unittest.TestCase):
    def setUp(self):
        self.nights = build.nights_from_feed(FEED)

    def test_reads_every_upcoming_night_in_order(self):
        self.assertEqual(len(self.nights), 25)
        self.assertEqual(self.nights, sorted(self.nights, key=lambda n: n.start))

    def test_venue_time_and_labels(self):
        deaf = next(n for n in self.nights if n.title.startswith("Deaf Club"))
        self.assertEqual(deaf.start, "2026-12-11T19:00:00-05:00")
        self.assertTrue(deaf.ticket_url.startswith("https://www.eventbrite.com/e/"))
        self.assertIsNone(deaf.label)
        pony = next(n for n in self.nights if n.title.startswith("Pony"))
        self.assertEqual(pony.label, "$10")
        self.assertIsNone(pony.ticket_url)
        vinyl = next(n for n in self.nights if n.title.startswith("BYO"))
        self.assertEqual(vinyl.label, "FREE")

    def test_ics_is_valid_shape(self):
        ics = build.build_ics(self.nights, NOW)
        self.assertTrue(ics.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertEqual(ics.count("BEGIN:VEVENT"), 25)
        self.assertIn("DTSTART:20261212T000000Z", ics)  # 7 PM Eastern = 00:00 UTC
        for line in ics.split("\r\n"):
            self.assertLessEqual(len(line.encode()), 75, line)

    def test_html_has_subscribe_and_height_message(self):
        page = build.build_html(self.nights, "https://example.github.io/cal/", NOW)
        self.assertIn('href="webcal://example.github.io/cal/calendar.ics"', page)
        self.assertIn("nofun-cal-height", page)
        self.assertNotIn("<script>alert", page)
        # calendar image + Add-to-calendar row + list of upcoming cards, with no list heading/footer
        self.assertIn('id="grid"', page)
        self.assertIn("Add to your calendar", page)
        self.assertIn('<ol class="list" id="list"></ol>', page)
        self.assertNotIn("All upcoming shows", page)
        self.assertNotIn('class="listhead"', page)
        self.assertNotIn("upcoming nights", page)

    def test_month_view_is_wired(self):
        from datetime import datetime
        page = build.build_html(self.nights, build.SITE_URL, datetime.now(tz=build.TZ))
        self.assertNotIn('data-view=', page)          # no Month/List switch: the poster calendar is the page
        self.assertIn('id="share"', page)
        self.assertNotIn('.hit.has::after', page)         # no red dots on the poster
        self.assertIn('nofun-cal-where', page)            # the popup asks where the screen is
        self.assertNotIn('documentElement.scrollHeight }', page)
        self.assertIn('id="grid"', page)
        self.assertLess(page.index('id="grid"'), page.index('id="list"'))
        self.assertNotIn("All upcoming shows", page)
        for n in self.nights:
            self.assertIn(f'"uid": "{n.uid}"', page)       # night data feeds the rows and day popup
        self.assertNotIn("{style}", page)
        self.assertNotIn("{script}", page)

    def test_large_viewport_side_list(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        # wide screens: calendar fits the screen height, upcoming list scrolls beside it
        self.assertIn("@media (min-width:1200px) and (pointer:fine) {", page)
        self.assertIn('grid-template-areas:"grid acts" "grid list";', page)
        self.assertIn("max-height:calc(var(--vh, 100vh) - 84px); overflow-y:auto;", page)
        self.assertIn('w.style.setProperty("--vh", (view ? view.vh : window.innerHeight) + "px");', build.SCRIPT)
        self.assertIn('wrap.style.setProperty("--par", P ? (P.w / P.h).toFixed(4) : "1.0");', build.SCRIPT)
        self.assertIn('if (framed) parent.postMessage({ type: "nofun-cal-where" }, "*");', build.SCRIPT)

    def test_popup_poster_order_and_tickets(self):
        script = build.SCRIPT
        # popup poster chain: GTV-selected poster -> event-details-page image -> No Fun logo
        a = script.index("if (n.poster) { chain.push(n.poster); dimsChain.push([n.poster_w, n.poster_h]); }")
        b = script.index('if (n.image) { chain.push(n.image + "?format=750w"); dimsChain.push([n.image_w, n.image_h]); }')
        c = script.index("chain.push(LOGO); dimsChain.push(null);")
        assert a < b < c
        assert 'pic.src = chain[0];' in script
        assert 'pic.onerror = function () { at++; if (at < chain.length) { pic.src = chain[at]; setAr(dimsChain[at]); } };' in script
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        assert '.btn.tix' in page
        assert 'b.textContent = "Details"' not in build.SCRIPT
        # real-ratio reserved box, contain image; upcoming time/price path, no global flag
        assert 'object-fit:contain' in page
        assert '.night .flyer { display:block; position:relative; width:calc(var(--slot) * var(--ps, 1)); max-width:100%;' in page
        assert 'aspect-ratio:var(--ar, 4/5);' in page
        assert 'SHOW_PRICES' not in page
        assert 'if (!past) {' in build.SCRIPT and 'function priceText(n)' in build.SCRIPT

    def test_rows_and_popup_share_poster_card_with_stable_box(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        # one shared card builder used by both upcoming rows and day popup
        self.assertIn("function makeCard(n, lazy)", build.SCRIPT)
        self.assertIn("function renderList()", build.SCRIPT)
        self.assertIn("box.appendChild(makeCard(n, true))", build.SCRIPT)
        self.assertIn("ol.appendChild(makeCard(n))", build.SCRIPT)
        # shared horizontal card: poster left (real aspect ratio), date/title/badge/ticket right
        start = build.SCRIPT.index("function makeCard(")
        end = build.SCRIPT.index("function renderList()", start)
        segment = build.SCRIPT[start:end]
        self.assertNotIn("--pw", segment)
        self.assertIn('li.style.setProperty("--ps", posterShare(n, past));', segment)   # poster grows with price
        self.assertIn("if (n.poster_w && n.poster_h) dims = [n.poster_w, n.poster_h];", segment)
        self.assertIn("else if (n.image && n.image_w && n.image_h)", segment)
        self.assertIn('li.style.setProperty("--ar", dims[0] + " / " + dims[1]);', segment)
        self.assertIn("dimsChain.push([n.image_w, n.image_h]);", segment)
        self.assertIn("pic.onerror = function () { at++; if (at < chain.length) { pic.src = chain[at]; setAr(dimsChain[at]); } };", segment)
        self.assertIn('info.appendChild(el("div", "date", DOW[d.getDay()] + ", " + NAMES[d.getMonth()].slice(0, 3) + " " + d.getDate() +', segment)
        self.assertIn('(past ? "" : " · " + clock(n.start))', segment)
        self.assertIn('var title = el("h3", "title")', segment)
        self.assertIn('title.title = n.title || "";', segment)
        # one chip row: price chip, then the ticket button; a sold-out show's button reads SOLD OUT
        # (same link) and no TICKETS is shown; a sold-out show with no link keeps a plain SOLD OUT chip
        self.assertIn("if (!past) {", segment)
        self.assertIn("var pt = priceText(n);", segment)
        self.assertIn('if (pt) act.appendChild(el("span", "chip price", pt));', segment)
        self.assertIn('var a = n.sold_out ? el("a", "chip btn soldout", "SOLD OUT") : el("a", "chip btn tix", "TICKETS");', segment)
        self.assertIn('} else if (n.sold_out) act.appendChild(el("span", "chip soldout", "SOLD OUT"));', segment)
        self.assertIn("if (!past && n.ticket_url)", segment)
        a = segment.index('el("span", "chip price", pt)')
        c = segment.index('el("a", "chip btn soldout", "SOLD OUT")')
        assert a < c
        for gone in ('dayhead', ".when", "Past show", '"meta"', "SHOW_PRICES", 'el("span", "price"', '"btn tix"', '"tag soldout"'):
            self.assertNotIn(gone, segment)
        self.assertNotIn("dayhead", build.SCRIPT)
        # price-sized posters inside one fixed poster column, so the text column starts at the same place
        self.assertIn("function posterShare(n, past)", page)
        self.assertIn("var px = past ? 152 : Math.round(150 + (posterWidth(n) - 170) * 30 / 130);", page)
        self.assertIn("return Math.min(300, 170 + Math.max(0, Math.floor((p - 5) / 5)) * 25);", page)
        self.assertIn(".night { --slot:180px; display:grid; grid-template-columns:var(--slot) minmax(0, 1fr);", page)
        self.assertIn(".night .flyer { display:block; position:relative; width:calc(var(--slot) * var(--ps, 1)); max-width:100%;", page)
        self.assertIn("position:absolute; inset:0; width:100%; height:100%; max-height:none; object-fit:contain;", page)
        self.assertIn(".night .info { min-width:0; padding-right:8px;", page)
        self.assertIn("  .night { --slot:140px; column-gap:12px; }", page)   # phones
        self.assertIn(".night .act .chip.btn.soldout { background:transparent; color:var(--accent); border-color:var(--accent); }", page)
        title_start = page.index(".night .info .title")
        title_block = page[title_start:page.index("}", title_start) + 1]
        self.assertIn(".night .info .title { margin:0; font-size:15px; line-height:1.25; font-weight:500; text-align:left;", title_block)
        self.assertIn("overflow-wrap:anywhere; }", title_block)
        for bad in ("line-clamp", "max-height", "text-overflow", "ellipsis", "overflow:hidden"):
            self.assertNotIn(bad, title_block)
        self.assertIn(".list { display:grid; grid-template-columns:repeat(auto-fill, minmax(min(100%, 360px), 1fr));", page)
        self.assertIn(".daylist.pop ol { display:flex; flex-direction:column; align-items:stretch; gap:10px;", page)
        self.assertIn("padding:8px", page)
        self.assertIn("width:min(630px, calc(100% - 16px))", page)
        self.assertIn(".daylist.pop .night { --slot:270px; grid-template-columns:auto minmax(0, 1fr); width:100%; column-gap:18px; }", page)
        self.assertIn(".daylist.pop .x { position:absolute; top:4px; right:4px;", page)
        # chips share the TICKETS button's height/padding/font; outline styles kept; row wraps between chips
        self.assertIn(".night .act { display:flex; flex-wrap:wrap; align-items:center; gap:4px;", page)
        self.assertIn(".night .act .chip { display:inline-flex; align-items:center; justify-content:center; height:30px;", page)
        self.assertIn("padding:0 5px; box-sizing:border-box; border:1px solid var(--dim); background:transparent;", page)
        self.assertIn("font-size:12px; font-weight:700; letter-spacing:.04em; line-height:1;", page)
        self.assertIn("white-space:nowrap; flex:0 0 auto; text-decoration:none;", page)
        self.assertIn(".night .act .chip.price { border-color:var(--dim); color:var(--fg); }", page)
        self.assertIn(".night .act .chip.soldout { border-color:var(--accent); color:var(--accent); }", page)
        self.assertIn(".night .act .chip.btn.tix { background:var(--fg); color:var(--bg); border-color:var(--fg); }", page)
        self.assertNotIn("SHOW_PRICES", page)
        date_css = page[page.index(".night .date"):page.index(".night .date") + 220]
        self.assertNotIn("text-overflow:ellipsis", date_css)
        self.assertNotIn("text-transform:uppercase", page[page.index(".night .date"):page.index(".night .date")+220])
        # past-show path kept: calendar cell past class, data-end and was marker remain
        self.assertIn("li.dataset.end = n.end;", build.SCRIPT)
        self.assertIn("li.classList.add(\"was\")", build.SCRIPT)
        self.assertIn("var past = ended(n);", build.SCRIPT)
        self.assertIn("if (ended(n)) return;", build.SCRIPT)
        self.assertIn(".cell.past", page)
        self.assertIn(".list .night.gone", page)

    def test_closed_cells_ignored_and_inner_line_traced(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        # CLOSED listings no longer become selectable calendar cells or upcoming-list cards
        self.assertIn("closedDays[key(cd)] = true;", build.SCRIPT)
        self.assertIn("if (n.closed) return;                          // no closures in the upcoming list", build.SCRIPT)
        self.assertIn("list.filter(function (n) { return !n.multi && !n.closed; })", build.SCRIPT)
        # doubled poster lines: trace only the inner line, not the outer rule
        self.assertIn("innermost line only, never the doubled outer rule", build.SCRIPT)
        self.assertNotIn("the doubled outer line", build.SCRIPT)

    def test_compact_controls_picker_and_posters(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        # icon-only add-to-calendar/share buttons, inline label
        for gone in ('<span>iCal</span>', '<span>Google</span>', '<span>Share</span>'):
            assert gone not in page
        assert 'aria-label="Add to Apple Calendar (iCal)"' in page
        assert 'querySelector("span")' not in build.SCRIPT
        # top month heading replaced by a picker; poster months hide it and use the printed month name
        assert '<h2>' not in build.TEMPLATE
        assert 'openMonthPicker' in page and 'monthname' in page and 'monthpick' in page
        assert 'var thisM =' in page and 'Last month' in page
        # chooser and prev/next only list real monthly poster months; list rows still all upcoming nights
        assert 'var posterMonths = Object.keys(posters)' in page
        assert 'var pickMonths = posterMonths;' in page
        assert 'pickMonths.forEach(function (m)' in page
        assert 'for (var m = firstM; m <= lastM; m++)' not in page
        assert 'if (!posterMonths.length || posterMonths.indexOf(mi) < 0) return false;' in page
        assert '/^(\\d{4})-(0[1-9]|1[0-2])$/.exec(k)' in page
        assert 'box.appendChild(makeCard(n, true))' in build.SCRIPT and 'if (ended(n)) return;' in build.SCRIPT
        # popup stays inside the frame (opens below when full height does not fit above)
        assert 'h <= above' in page and 'vTop = Math.max(vTop, 0);' in page
        # red day/month outlines pulse; the selected printed event box draws at 110% (owner, 12-16)
        assert '@keyframes vcr-pulse' in page and '.hit.today' in page
        assert 'pct = 110' in page and 'pct = 100' not in page
        # start time and price are in the shared card for upcoming shows only; no global flag
        assert 'SHOW_PRICES' not in page
        assert 'function priceText(n)' in page and '.night .act .chip.price' in page
        assert '(past ? "" : " · " + clock(n.start))' in page and 'if (!past) {' in page
        assert '.daylist.pop .price' not in page and 'monthprice' not in page

    def test_image_sizes_recorded_and_emitted_for_real_aspect_box(self):
        from pathlib import Path as P
        # parser: local JPEG poster is 480x600; synthetic PNG + WebP headers parse too
        jpg = build.ROOT / "posters" / "2026-12-11_deaf-club-prize-100-psychic-dreams-violent-streets.jpg"
        self.assertEqual(build.image_size_file(jpg), (480, 600))
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + (321).to_bytes(4, "big") + (654).to_bytes(4, "big")
        self.assertEqual(build.image_size_bytes(png), (321, 654))
        webp = b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + b"\x00" * 8 + (799).to_bytes(3, "little") + (599).to_bytes(3, "little")
        self.assertEqual(build.image_size_bytes(webp), (800, 600))
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            out = P(d)
            (out / "posters").mkdir()
            (out / "posters" / "tiny.png").write_bytes(png)
            n1 = build.Night(uid="a@t", title="A", start="2027-01-01T19:00:00-05:00",
                             end="2027-01-01T22:00:00-05:00", page_url="u", ticket_url=None,
                             label=None, image=None, poster="posters/tiny.png")
            n2 = build.Night(uid="b@t", title="B", start="2027-01-02T19:00:00-05:00",
                             end="2027-01-02T22:00:00-05:00", page_url="u", ticket_url=None,
                             label=None, image="https://images.squarespace-cdn.com/x.jpg",
                             image_w=900, image_h=600)
            n3 = build.Night(uid="c@t", title="C", start="2027-01-03T19:00:00-05:00",
                             end="2027-01-03T22:00:00-05:00", page_url="u", ticket_url=None,
                             label=None, image="https://images.squarespace-cdn.com/y.jpg")
            build.fill_image_sizes([n1, n2, n3], out, fetch_remote=False,
                                   previous={"c@t": {"image": n3.image, "image_w": 777, "image_h": 555}})
            self.assertEqual((n1.poster_w, n1.poster_h), (321, 654))
            self.assertEqual((n2.image_w, n2.image_h), (900, 600))
            self.assertEqual((n3.image_w, n3.image_h), (777, 555))
            page = build.build_html([n1, n2, n3], build.SITE_URL, NOW)
            self.assertIn('"poster_w": 321, "poster_h": 654', page)
            self.assertIn('"image_w": 900, "image_h": 600', page)
            self.assertIn('"image_w": 777, "image_h": 555', page)
            self.assertNotIn("SHOW_PRICES", build.build_html([n1], build.SITE_URL, NOW))

    def test_past_month_posters_and_extra_dec20_night(self):
        # Oct/Nov/Dec poster images are present in the branch posters.json with valid grids.
        posters = build.load_posters(build.ROOT)
        assert {'2026-10', '2026-11', '2026-12'} <= set(posters)
        assert posters['2026-10']['first'] == '2026-09-27'
        assert posters['2026-11']['first'] == '2026-11-01'
        assert posters['2026-12']['first'] == '2026-11-29'
        # The second Dec 20 night comes from extra_nights.json (Instagram), not the feed.
        extra = build.load_extra_nights()
        assert len(extra) == 1
        assert extra[0].start[:10] == '2026-12-20'
        assert 'Trace Mountains' in extra[0].title
        with tempfile.TemporaryDirectory() as d:
            feed = Path(d) / 'feed.json'
            feed.write_text(json.dumps({'upcoming': [dict(
                id='eye', title='EYEHATEGOD / Ice Queen / Carnwennan', fullUrl='/events/eyehategod',
                startDate=1797797400000, endDate=1797813600000, body='')], 'past': []}))
            assert build.main(['--feed', str(feed), '--out', str(Path(d) / 'site'), '--force']) == 0
            events = json.loads((Path(d) / 'site' / 'events.json').read_text('utf-8'))
            dec20 = [n for n in events['nights'] if n['start'][:10] == '2026-12-20']
            assert len(dec20) == 2 and any('Trace Mountains' in n['title'] for n in dec20)

    def test_pulse_borders_match_existing_edges(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        sel = '.hit:focus-visible, .hit.sel { outline:3px solid var(--accent); outline-offset:-3px;'
        today = '.hit.today { outline:3px solid var(--accent); outline-offset:-3px;'
        assert sel in page and today in page
        # pulse only fades opacity; edges keep their own existing colour/width
        key = page[page.index('@keyframes vcr-pulse'):]
        key = key[:key.index('}') + 1]
        assert 'opacity' in key and 'border-color' not in key and 'outline-color' not in key and 'box-shadow' not in key
        assert '0%, 35%, 65%, 100% { opacity:.55; }' in key   # same 2.8s rate, 3x longer fade
        assert 'border:4px solid rgba(224,37,27,.55); border-radius:4px' in page  # month text edges (thicker, 12-16)

    def test_eventbrite_facts_show_only_doors_21_plus_summary_and_sold_out(self):
        self.assertEqual(build.doors_text("2027-02-07T15:00:00-05:00"), "Doors 3 PM")
        self.assertEqual(build.doors_text("2026-11-27T18:30:00-05"), "Doors 6:30 PM")
        self.assertIsNone(build.doors_text(None))
        got = build.eventbrite_fields({"props": {"pageProps": {"context": {
            "basicInfo": {"summary": "Vibe -  a  b"},
            "goodToKnow": {"highlights": {"ageRestriction": "age_21_plus", "doorTime": None}},
            "salesStatus": {"salesStatus": "sold_out"}}}}})
        self.assertEqual(got, {"doors": None, "age": "21+", "about": "Vibe - a b", "sold_out": True, "prices": [], "start": None})
        # every other age limit is dropped from the card
        got = build.eventbrite_fields({"props": {"pageProps": {"context": {
            "goodToKnow": {"highlights": {"ageRestriction": "under_18_with_guardian"}}}}}})
        self.assertIsNone(got["age"])
        self.assertIsNone(build.eventbrite_fields([1]))

    def test_only_one_shared_card_builder_is_used(self):
        # rows and day popup both append makeCard; no other card/night builder exists
        self.assertEqual(build.SCRIPT.count("function makeCard("), 1)
        self.assertFalse(hasattr(build, "night_card"))
        self.assertFalse(hasattr(build, "price_text"))
        self.assertFalse(hasattr(build, "flyer_px"))
        self.assertIn("box.appendChild(makeCard(n, true))", build.SCRIPT)
        self.assertIn("ol.appendChild(makeCard(n))", build.SCRIPT)
        for gone in ("Lineup", "<details", "Doors 3 PM", "Eventbrite"):
            self.assertNotIn(gone, build.SCRIPT[build.SCRIPT.index("function makeCard("):build.SCRIPT.index("function renderList()")])

    def test_day_links_open_the_calendar_on_that_day(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        assert 'function gotoHash(h)' in page and 'nofun-cal-goto' in page
        assert 'if (!gotoHash(location.hash)) render();' in page
        # the Squarespace block passes its own hash in, and forwards later hash changes
        block = (ROOT / "squarespace" / "code-block.html").read_text("utf-8")
        assert '+ location.hash;' in block and '"nofun-cal-goto"' in block

    def test_prices_flyer_size_and_card_text(self):
        ctx = {"seo": {"offersSchema": [{"lowPrice": "18.73", "highPrice": "18.73"}]}}
        self.assertEqual(build.offer_prices(ctx), [18.73])
        ctx = {"seo": {"offersSchema": [{"lowPrice": "18", "highPrice": "23"}]}}
        self.assertEqual(build.offer_prices(ctx), [18, 23])
        # JS priceText mirrors the old price_text rules: prices, then label, then known price
        script = build.SCRIPT
        self.assertIn("if (n.prices && n.prices.length) return n.prices.map(function (p) {", script)
        self.assertIn('replace(/\\.00$/, "")', script)
        self.assertIn("if (n.label && (/\\$|free/i.test(n.label))) return n.label;", script)
        self.assertIn("// price-like labels ($10, FREE, From $18); skip non-price labels", script)
        self.assertIn('return typeof n.price === "number" && n.price ? "$" + n.price : "";', script)
        self.assertTrue(build.same_words("Lydia Lunch: Murderous Again!", "lydia lunch murderous again"))
        self.assertTrue(build.same_words("Rare DM + Architrave", "Rare DM and Architrave"))
        self.assertTrue(build.same_words("Show w/ Band", "Show with Band."))
        self.assertFalse(build.same_words("Super Dark presents Efrim", "Efrim Manuel Menuck live"))
        self.assertEqual(build.money(18.73), "$18.73")
        self.assertEqual(build.money(15.0), "$15")

    def test_eventbrite_start_time_replaces_listing_time_same_day(self):
        n = build.Night(uid="t@t", title="Trace Mountains", start="2026-12-20T20:00:00-05:00",
                        end="2026-12-20T23:00:00-05:00", page_url="u", ticket_url="https://www.eventbrite.com/e/x",
                        label=None, image=None)
        build.apply_eventbrite(n, {"start": "2026-12-20T19:00:00", "prices": [22.57]})
        self.assertEqual(n.start, "2026-12-20T19:00:00-05:00")
        self.assertEqual(n.end, "2026-12-20T22:00:00-05:00")   # listing's three hours kept
        self.assertEqual(n.prices, [22.57])
        # a listing on another day never moves the show
        m = build.Night(uid="u@t", title="Show", start="2026-12-20T20:00:00-05:00",
                        end="2026-12-20T23:00:00-05:00", page_url="u", ticket_url="x", label=None, image=None)
        build.apply_eventbrite(m, {"start": "2026-12-21T19:00:00"})
        self.assertEqual(m.start, "2026-12-20T20:00:00-05:00")

    def test_eventbrite_other_night_clears_link_and_skips_facts(self):
        n = build.Night(uid="jan29@t", title="Hellseeker Goth Nite", start="2027-01-29T20:00:00-05:00",
                        end="2027-01-29T23:00:00-05:00", page_url="u",
                        ticket_url="https://www.eventbrite.com/e/hellseeker-goth-night-w-modele-tickets-2004815908350",
                        label=None, image=None)
        got = {"start": "2026-12-18T20:00:00", "doors": "Doors 8 PM", "age": "21+",
               "about": "Hellseeker Goth Nite with a performance by MODELE", "sold_out": True, "prices": [13.08]}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.apply_eventbrite(n, got)
        self.assertIsNone(n.ticket_url)
        self.assertIsNone(n.price)
        self.assertEqual(n.prices, [])
        self.assertFalse(n.sold_out)
        self.assertIsNone(n.doors)
        self.assertIsNone(n.age)
        self.assertIsNone(n.about)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("2026-12-18", lines[0])
        self.assertIn("2027-01-29", lines[0])

    def test_eventbrite_date_guard_normalizes_timezone_and_tolerates_bad_starts(self):
        n = build.Night(uid="mid@t", title="Midnight Show", start="2027-01-29T00:30:00-05:00",
                        end="2027-01-29T03:00:00-05:00", page_url="u",
                        ticket_url="https://www.eventbrite.com/e/midnight", label=None, image=None)
        # same local date, sent as UTC (05:30Z on the 29th)
        build.apply_eventbrite(n, {"start": "2027-01-29T05:30:00+00:00", "prices": [10]})
        self.assertEqual(n.ticket_url, "https://www.eventbrite.com/e/midnight")
        self.assertEqual(n.prices, [10.0])
        # 00:30 UTC on the 30th is still 7:30 PM on the 29th in New York -> same night
        n2 = build.Night(uid="mid2@t", title="Midnight Show", start="2027-01-29T19:30:00-05:00",
                         end="2027-01-29T22:00:00-05:00", page_url="u",
                         ticket_url="https://www.eventbrite.com/e/midnight", label=None, image=None)
        build.apply_eventbrite(n2, {"start": "2027-01-30T00:30:00+00:00", "prices": [10]})
        self.assertEqual(n2.ticket_url, "https://www.eventbrite.com/e/midnight")
        # malformed night start keeps today's behavior (does not abort or clear the safe ticket link)
        n3 = build.Night(uid="bad@t", title="Bad Start", start="not-a-date",
                         end="2027-01-29T22:00:00-05:00", page_url="u",
                         ticket_url="https://www.eventbrite.com/e/midnight", label=None, image=None)
        build.apply_eventbrite(n3, {"start": "2026-12-18T20:00:00", "prices": [10]})
        self.assertEqual(n3.ticket_url, "https://www.eventbrite.com/e/midnight")
        self.assertEqual(n3.prices, [10.0])

    def test_eventbrite_same_night_keeps_link_and_applies_facts(self):
        n = build.Night(uid="same@t", title="Hellseeker Goth Nite", start="2027-01-29T20:00:00-05:00",
                        end="2027-01-29T23:00:00-05:00", page_url="u",
                        ticket_url="https://www.eventbrite.com/e/hellseeker-goth-night-w-modele-tickets-2004815908350",
                        label=None, image=None)
        got = {"start": "2027-01-29T19:30:00", "doors": "Doors 7 PM", "age": "21+",
               "about": "Hellseeker Goth Nite with a performance by MODELE", "sold_out": True, "prices": [13.08]}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.apply_eventbrite(n, got)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(n.ticket_url, "https://www.eventbrite.com/e/hellseeker-goth-night-w-modele-tickets-2004815908350")
        self.assertEqual(n.start, "2027-01-29T19:30:00-05:00")
        self.assertEqual(n.price, 13.08)
        self.assertEqual(n.prices, [13.08])
        self.assertTrue(n.sold_out)
        self.assertEqual(n.doors, "Doors 7 PM")
        self.assertEqual(n.age, "21+")

    def test_same_ticket_link_with_a_tracking_tag_is_one_show(self):
        mk = lambda title, link: build.Night(uid=title, title=title, start="2027-03-15T19:00:00-04:00", end="2027-03-15T23:00:00-04:00",
                                             page_url="https://x/" + title[:3], ticket_url=link, label=None, image=None)
        eb = mk("Crisis Isolation Presents: United By Fate", "https://www.eventbrite.com/e/t-1")
        feed = mk("Cheap Heat / Taker / Killing Dream", "https://www.eventbrite.com/e/t-1?aff=ebdsoporgprofile")
        self.assertEqual(len(build.merge_sources([eb], [feed], [])), 1)

    def test_sources_merge_eventbrite_then_feed_then_instagram(self):
        feed = build.Night(uid="sq@t", title="Trace: Mountains w/ Mallory", start="2026-12-20T20:00:00-05:00",
                           end="2026-12-20T23:00:00-05:00", page_url="https://www.nofuntroy.com/events/t",
                           ticket_url=None, label=None, image="https://images.squarespace-cdn.com/a.jpg")
        eb = build.Night(uid="eb-1@eventbrite", title="Trace Mountains / Mallory Hawk", start="2026-12-20T19:00:00-05:00",
                         end="2026-12-20T22:00:00-05:00", page_url="https://www.eventbrite.com/e/t",
                         ticket_url="https://www.eventbrite.com/e/t", label=None, image=None)
        ig = build.Night(uid="ig@t", title="Trace Mountains", start="2026-12-20T20:00:00-05:00",
                         end="2026-12-20T23:00:00-05:00", page_url="https://www.instagram.com/p/x/",
                         ticket_url=None, label="$18 adv / $23 door", image=None, poster="posters/trace.jpg")
        out = build.merge_sources([eb], [feed], [ig])
        self.assertEqual(len(out), 1)
        m = out[0]
        self.assertEqual(m.title, "Trace Mountains / Mallory Hawk")   # Eventbrite's title
        self.assertEqual(m.start, "2026-12-20T19:00:00-05:00")         # Eventbrite's time
        self.assertEqual(m.uid, "sq@t")                                # the feed's uid and page keep the poster picks
        self.assertEqual(m.page_url, "https://www.nofuntroy.com/events/t")
        self.assertEqual(m.ticket_url, "https://www.eventbrite.com/e/t")
        self.assertEqual(m.label, "$18 adv / $23 door")                # Instagram fills what nobody else has
        self.assertEqual(m.image, "https://images.squarespace-cdn.com/a.jpg")
        self.assertEqual(m.poster, "posters/trace.jpg")               # the Instagram poster still shows
        # a show only Instagram lists is added; a different day never matches
        other = build.Night(uid="ig2@t", title="Solo Night", start="2027-01-02T20:00:00-05:00",
                            end="2027-01-02T23:00:00-05:00", page_url="u", ticket_url=None, label=None, image=None)
        self.assertEqual(len(build.merge_sources([], [feed], [other])), 2)
        self.assertEqual(len(build.merge_sources([eb], [], [])), 1)

    def test_only_closures_span_days(self):
        for n in self.nights:
            hours = (datetime.fromisoformat(n.end) - datetime.fromisoformat(n.start)).total_seconds() / 3600
            if "CLOSED" in n.title.upper():
                self.assertGreater(hours, 30, n.title)
            else:
                self.assertLessEqual(hours, 30, n.title)
        vcr = next(n for n in self.nights if "The Fly" in n.title)
        self.assertEqual(vcr.start[:10], "2026-12-01")
        self.assertEqual(vcr.end[:16], "2026-12-01T23:00")

    def test_titles_are_escaped(self):
        feed = {"upcoming": [{"id": "x", "title": "<script>alert(1)</script>", "fullUrl": "/events/x",
                              "startDate": 1797033600000, "endDate": 1797048000000, "body": ""}]}
        page = build.build_html(build.nights_from_feed(feed), build.SITE_URL, NOW)
        self.assertNotIn("<script>alert(1)", page)

    def test_feed_starts_yesterday_and_moves_on_by_itself(self):
        def night(uid, start, end):
            return dataclasses.replace(self.nights[0], uid=uid, start=start, end=end)
        nights = [night("old", "2026-12-26T18:30:00-05:00", "2026-12-26T23:00:00-05:00"),
                  night("late", "2026-12-26T21:00:00-05:00", "2026-12-27T02:00:00-05:00"),
                  night("yesterday", "2026-12-27T18:00:00-05:00", "2026-12-27T23:30:00-05:00"),
                  night("break", "2026-12-20T12:00:00-05:00", "2026-12-28T12:00:00-05:00"),
                  night("next", "2027-03-01T18:00:00-05:00", "2027-03-01T23:00:00-05:00")]
        at = lambda day, hour: datetime(2026, 12, day, hour, 30, tzinfo=build.TZ)
        ids = lambda now: [n.uid for n in build.in_feed(nights, now)]
        self.assertEqual(ids(at(28, 0)), ["late", "yesterday", "break", "next"])
        self.assertEqual(ids(at(28, 23)), ["late", "yesterday", "break", "next"])     # already the 29th in UTC
        self.assertEqual(ids(at(29, 10)), ["break", "next"])
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            self.assertTrue(build.write_site(nights, out, build.SITE_URL, False, at(28, 10)))
            self.assertFalse(build.write_site(nights, out, build.SITE_URL, False, at(28, 12)))
            self.assertTrue(build.write_site(nights, out, build.SITE_URL, False, at(29, 10)))
            self.assertEqual((out / "calendar.ics").read_text("utf-8").count("BEGIN:VEVENT"), 2)
            self.assertEqual(len(json.loads((out / "events.json").read_text("utf-8"))["nights"]), 5)

    def test_unchanged_nights_write_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            self.assertTrue(build.write_site(self.nights, out, build.SITE_URL, False, NOW))
            self.assertFalse(build.write_site(self.nights, out, build.SITE_URL, False, NOW))
            self.assertTrue((out / "calendar.ics").exists())

    def test_upcoming_time_price_and_past_omits_in_one_shared_card(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        self.assertNotIn("SHOW_PRICES", page)
        start = build.SCRIPT.index("function makeCard(")
        end = build.SCRIPT.index("function renderList()", start)
        segment = build.SCRIPT[start:end]
        # date line gets a start time only for upcoming shows
        self.assertIn('(past ? "" : " · " + clock(n.start))', segment)
        # price and TICKETS live in the action row only when !past
        self.assertIn("if (!past) {", segment)
        self.assertIn("var pt = priceText(n);", segment)
        self.assertIn('if (pt) act.appendChild(el("span", "chip price", pt));', segment)
        self.assertIn('} else if (n.sold_out) act.appendChild(el("span", "chip soldout", "SOLD OUT"));', segment)
        self.assertIn("if (!past && n.ticket_url)", segment)
        # past cards get no time, no price, no ticket, no Past label
        self.assertIn("if (past) li.classList.add(\"was\");", segment)
        self.assertNotIn("Past show", segment)
        # only the one shared builder exists in the page script
        self.assertEqual(build.SCRIPT.count("function makeCard("), 1)
        self.assertFalse(hasattr(build, "night_card"))
        self.assertFalse(hasattr(build, "price_text"))
    def test_poster_month_is_embedded_and_bad_entries_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "posters").mkdir()
            (out / "posters" / "2026-12.jpg").write_bytes(b"jpg")
            good = {"src": "posters/2026-12.jpg", "first": "2026-11-29", "w": 1186, "h": 1524,
                    "xs": [31, 192, 347, 506, 670, 832, 998, 1156], "ys": [512, 666, 818, 970, 1118, 1290]}
            bad = dict(good, src="https://example.com/x.jpg")
            missing = dict(good, src="posters/2027-01.jpg")
            (out / "posters" / "posters.json").write_text(
                json.dumps({"2026-12": good, "2027-01": missing, "2027-02": bad}), "utf-8")
            posters = build.load_posters(out)
            self.assertEqual(list(posters), ["2026-12"])
            self.assertTrue(posters["2026-12"]["src"].startswith("posters/2026-12.jpg?v="))
            self.assertTrue(build.write_site(self.nights, out, build.SITE_URL, False, NOW))
            page = (out / "index.html").read_text("utf-8")
            self.assertIn('id="posters"', page)
            self.assertIn("posters/2026-12.jpg?v=", page)
            self.assertIn("renderPoster", page)
            # a new poster changes the look, so the page is rebuilt even when the nights are the same
            (out / "posters" / "2026-12.jpg").write_bytes(b"jpg2")
            self.assertTrue(build.write_site(self.nights, out, build.SITE_URL, False, NOW))

    def test_picked_posters_and_bigger_shows(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "posters").mkdir()
            a, b, c = self.nights[0], self.nights[1], self.nights[2]
            ka = f"{a.start[:10]}/{build.listing_id(a.page_url)}"
            kb = f"{b.start[:10]}/{build.listing_id(b.page_url)}"
            (out / "posters" / "picked.jpg").write_bytes(b"jpg")
            (out / "posters" / "picks.json").write_text(json.dumps({"version": 1, "months": {}, "listings": {
                ka: {"src": "posters/picked.jpg", "file": "x.jpg", "picked_at": ""},
                kb: {"src": None, "file": None, "picked_at": ""}}}), "utf-8")
            (out / "posters" / "popular.json").write_text(json.dumps({ka: {"likes": 500}, kb: {"price": 12}}), "utf-8")
            c_image = c.image
            self.assertTrue(build.write_site(self.nights, out, build.SITE_URL, False, NOW))
            self.assertTrue(a.poster.startswith("posters/picked.jpg?v="))
            self.assertTrue(a.big)
            self.assertIsNone(b.image)       # picked "no poster"
            self.assertFalse(b.big)          # $12 is under the line
            self.assertEqual(c.image, c_image)  # nobody picked: keeps the site's flyer
            page = (out / "index.html").read_text("utf-8")
            self.assertIn('posters/picked.jpg?v=', page)   # picked poster rides in the night data JSON
            self.assertIn('<ol class="list" id="list"></ol>', page)  # rows are rendered from that data by makeCard

    def test_closed_days_cannot_be_selected(self):
        from build import Night
        closed = Night(uid="closed@t", title="CLOSED FOR WINTER BREAK",
                      start="2027-01-01T12:00:00-05:00", end="2027-01-03T12:00:00-05:00",
                      page_url="https://www.nofuntroy.com/events/closed-for-winter-break",
                      ticket_url=None, label="CLOSED FOR WINTER BREAK", image=None)
        show = Night(uid="show@t", title="Open Mic", start="2027-01-04T20:00:00-05:00",
                     end="2027-01-04T23:00:00-05:00", page_url="https://www.nofuntroy.com/events/open-mic",
                     ticket_url=None, label=None, image=None)
        page = build.build_html([closed, show], build.SITE_URL, NOW)
        self.assertIn("CLOSED FOR WINTER BREAK", page)
        # closedDays covers all three days; poster buttons and grid cells get disabled markers
        self.assertIn("var byDay = {}, closedDays = {}", build.SCRIPT)
        self.assertIn("for (var cd = new Date(s); cd <= ce; cd.setDate(cd.getDate() + 1)) closedDays[key(cd)] = true;", build.SCRIPT)
        self.assertIn('b.setAttribute("aria-disabled", "true");', build.SCRIPT)
        self.assertIn('b.setAttribute("aria-label", NAMES[d.getMonth()] + " " + d.getDate() + ": closed");', build.SCRIPT)
        self.assertIn("b.tabIndex = -1;", build.SCRIPT)
        self.assertIn('+ (closed ? " closed" : "")', build.SCRIPT)
        self.assertIn(".hit.closed { pointer-events:none; cursor:default; }", page)
        self.assertIn("if (usable.length && !closed) {", build.SCRIPT)
        self.assertIn("if (selected && closedDays[selected]) selected = null;", build.SCRIPT)
        # the closed span still draws on the plain grid
        self.assertIn('var sp = el("a", "span" + (n.closed ? " closed" : ""));', build.SCRIPT)

    def test_closed_days_json_marks_dec_27_closed(self):
        # the repo's data file lists Dec 27, and the page merges it into closedDays like a /closed/i listing
        self.assertIn("2026-12-27", json.loads((ROOT / "closed_days.json").read_text("utf-8")))
        self.assertIn("2026-12-27", build.load_closed_days())
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        self.assertIn('<script id="closed" type="application/json">["2026-12-27"]</script>', page)
        self.assertIn("forEach(function (k) { closedDays[k] = true; });", build.SCRIPT)
        # bad entries are dropped; an explicit list overrides the file
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "c.json"
            f.write_text('["2026-12-27", "nope", 5, "2026-12-27"]', "utf-8")
            self.assertEqual(build.load_closed_days(f), ["2026-12-27"])
            self.assertEqual(build.load_closed_days(Path(td) / "missing.json"), [])
        page = build.build_html(self.nights, build.SITE_URL, NOW, closed_days=[])
        self.assertIn('<script id="closed" type="application/json">[]</script>', page)

    def test_poster_closed_list_disables_those_cells(self):
        # a month's "closed" list (read from the printed CLOSED on its cells) makes those cells closed
        grid = {"src": "posters/2026-12.jpg?v=x", "first": "2026-11-29", "w": 1440, "h": 1848,
                "xs": [38, 233, 421, 614, 813, 1010, 1212, 1404], "ys": [621, 808, 992, 1176, 1356, 1564]}
        page = build.build_html(self.nights, build.SITE_URL, NOW,
                                posters={"2026-12": dict(grid, closed=["2026-12-24", "2026-12-25"])})
        self.assertIn('"closed": ["2026-12-24", "2026-12-25"]', page)
        # the page folds those days into closedDays, the same map the closed listings use
        self.assertIn("(posters[m].closed || []).forEach(function (k) { closedDays[k] = true; });", build.SCRIPT)
        self.assertIn("closed = !!closedDays[k];", build.SCRIPT)
        # a closed poster cell gets no click, hover or pop-up, and is out of the tab order
        self.assertIn('b.setAttribute("aria-disabled", "true");', build.SCRIPT)
        self.assertIn("b.tabIndex = -1;", build.SCRIPT)
        self.assertIn(".hit.closed { pointer-events:none; cursor:default; }", page)
        self.assertIn("if (selected && closedDays[selected]) selected = null;", build.SCRIPT)

    def test_poster_closed_list_is_read_from_posters_json_under_a_pick(self):
        grid = {"src": "posters/2026-12.jpg", "first": "2026-11-29", "w": 1440, "h": 1848,
                "xs": [38, 233, 421, 614, 813, 1010, 1212, 1404], "ys": [621, 808, 992, 1176, 1356, 1564]}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "posters").mkdir()
            (out / "posters" / "2026-12.jpg").write_bytes(b"jpg")
            (out / "posters" / "posters.json").write_text(json.dumps({"2026-12": dict(grid, closed=["2026-12-24"])}), "utf-8")
            taps = {"first": "2026-11-29", "w": 1440, "h": 1848, "xs": grid["xs"], "ys": grid["ys"], "placed": "hand"}
            (out / "posters" / "picks.json").write_text(json.dumps({"version": 1, "listings": {}, "months": {
                "2026-12": {"src": "posters/2026-12.jpg", "file": None, "picked_at": "", "taps": taps}}}), "utf-8")
            # the pick replaces the entry, but the closed list still comes from posters.json
            self.assertEqual(build.load_posters(out)["2026-12"]["closed"], ["2026-12-24"])

    def test_pick_with_no_listing_prints_line(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "posters").mkdir()
            a = self.nights[0]
            ka = f"{a.start[:10]}/{build.listing_id(a.page_url)}"
            (out / "posters" / "picked.jpg").write_bytes(b"jpg")
            (out / "posters" / "picks.json").write_text(json.dumps({"version": 1, "months": {}, "listings": {
                ka: {"src": "posters/picked.jpg", "file": "x.jpg", "picked_at": ""},
                "2027-01-01/ghost-show": {"src": None, "file": None, "picked_at": ""}}}), "utf-8")
            # a single-listing night's bare-night fallback key is valid too (no false warning)
            (out / "posters" / "fallback.jpg").write_bytes(b"jpg")
            (out / "posters" / "picks.json").write_text(json.dumps({"version": 1, "months": {}, "listings": {
                f"{a.start[:10]}/": {"src": "posters/fallback.jpg", "file": "f.jpg", "picked_at": ""},
                "2027-01-01/ghost-show": {"src": None, "file": None, "picked_at": ""}}}), "utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                build.apply_picks(self.nights, out)
            self.assertEqual(err.getvalue(), "picks.json: no listing for 2027-01-01/ghost-show\n")
            self.assertTrue(a.poster.startswith("posters/fallback.jpg?v="))   # bare key still applies

            # exact key wins over the bare-night fallback, and neither warns
            (out / "posters" / "picks.json").write_text(json.dumps({"version": 1, "months": {}, "listings": {
                ka: {"src": "posters/picked.jpg", "file": "x.jpg", "picked_at": ""},
                f"{a.start[:10]}/": {"src": "posters/fallback.jpg", "file": "f.jpg", "picked_at": ""}}}), "utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                build.apply_picks(self.nights, out)
            self.assertEqual(err.getvalue(), "")
            self.assertTrue(a.poster.startswith("posters/picked.jpg?v="))

    def test_month_poster_from_picks(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "posters").mkdir()
            (out / "posters" / "2027-01.jpg").write_bytes(b"jpg")
            taps = {"first": "2026-12-27", "w": 100, "h": 130, "xs": [0, 14, 28, 42, 56, 70, 84, 98],
                    "ys": [40, 55, 70, 85, 100, 115], "placed": "auto"}
            (out / "posters" / "picks.json").write_text(json.dumps({"version": 1, "listings": {}, "months": {
                "2027-01": {"src": "posters/2027-01.jpg", "file": None, "picked_at": "", "taps": taps}}}), "utf-8")
            self.assertEqual(list(build.load_posters(out)), ["2027-01"])

    def test_no_posters_means_plain_grid(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(build.load_posters(Path(d)), {})
            page = build.build_html(self.nights, build.SITE_URL, NOW)
            self.assertIn('<script id="posters" type="application/json">{}</script>', page)

    def test_recent_past_nights_are_kept_and_old_ones_dropped(self):
        ms = lambda y, m, d, h: int(datetime(y, m, d, h, tzinfo=build.TZ).timestamp() * 1000)
        up = next(e for e in FEED["upcoming"] if e["startDate"] > NOW.timestamp() * 1000)
        feed = {"upcoming": [up, {"id": "x", "title": "Old", "fullUrl": "/events/old",
                                  "startDate": ms(2026, 1, 2, 19), "endDate": ms(2026, 1, 2, 23)}][:1],
                "past": [{"id": "p1", "title": "Last week", "fullUrl": "/events/p1",
                          "startDate": ms(2026, 12, 4, 19), "endDate": ms(2026, 12, 4, 23)},
                         {"id": "p2", "title": "Long ago", "fullUrl": "/events/p2",
                          "startDate": ms(2026, 6, 1, 19), "endDate": ms(2026, 6, 1, 23)},
                         dict(up)]}
        nights = build.nights_from_feed(feed, now=NOW)
        self.assertIn("Last week", [n.title for n in nights])
        self.assertNotIn("Long ago", [n.title for n in nights])
        self.assertEqual(len(nights), 2)  # the upcoming night listed twice counts once
        page = build.build_html(nights, build.SITE_URL, NOW)
        self.assertIn('"title": "Last week"', page)       # recent past night stays in the data for the grid popup
        self.assertIn('"start": "2026-12-04T19:00:00-05:00"', page)
        self.assertNotIn("upcoming nights", page)

    def test_feed_with_only_past_nights_keeps_old_site(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "feed.json"
            f.write_text(json.dumps({"upcoming": [], "past": FEED["upcoming"][:2]}))
            self.assertEqual(build.main(["--feed", str(f), "--out", str(Path(d) / "site")]), 3)

    def test_bad_feed_keeps_old_site(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text("not json")
            self.assertEqual(build.main(["--feed", str(bad), "--out", str(Path(d) / "site")]), 2)
            self.assertFalse((Path(d) / "site").exists())


    def test_month_title_hover_fills_counters_and_whole_bar(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        # titleShape fills enclosed counters (D/B/R) so the hover letters are solid
        self.assertIn("Fill the enclosed counters (D, B, R) so the letters fill whole, not hollow strokes.", build.SCRIPT)
        self.assertIn("if (!m[x] && outside[x]) continue;", build.SCRIPT)
        # desktop hover target covers the whole title bar (25%-97%), including D and R
        self.assertIn(".monthpick { left:25%; top:2%; width:72%; height:9.2%; }", page)

    def test_hover_fill_and_phone_past_months(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        # mouse hover: one translucent red silhouette of the traced edges, full cell (100%), days and month title
        self.assertIn('cvHov = el("canvas", "lines hov")', build.SCRIPT)
        self.assertIn("HOV = 1.0", build.SCRIPT)
        self.assertIn("g.globalAlpha = s.alpha || 0.34;", build.SCRIPT)
        self.assertIn("scale: 1, alpha: 0.92", build.SCRIPT)   # month title: its letters turn red in place
        self.assertIn("hoverable(b, k);", build.SCRIPT)
        self.assertIn('hoverable(monthPick, "title");', build.SCRIPT)
        self.assertIn('e.pointerType === "mouse"', build.SCRIPT)
        self.assertIn(".hit:hover::after, .monthpick:hover::after", page)   # fallback when the poster can't be read
        # touch screens: the back button quietly says PAST in the nav's own style, and reacts to a tap
        self.assertIn('prev.appendChild(el("span", "pastlbl", "Past"));', build.SCRIPT)
        self.assertIn("@media (hover:none), (max-width:640px) {", page)
        self.assertNotIn("past-nudge", page)
        self.assertIn(".grid.poster .mnav .navbtn:not(:disabled):active", page)

    def test_todays_shows_are_upcoming(self):
        # "upcoming" is decided by the venue-local end date against today: a night dated today stays listed
        self.assertIn("function ended(n) { return n.end.slice(0, 10) < today; }", build.SCRIPT)
        self.assertIn("if (ended(n)) return;", build.SCRIPT)
        self.assertIn("var past = ended(n);", build.SCRIPT)
        self.assertIn("if (ended(n) || !n.ticket_url) return;", build.SCRIPT)
        self.assertNotIn("Date.parse(n.end) < Date.now()", build.SCRIPT)
        # a night dated 2026-12-20 is in the data the list is built from, with its venue-local times
        tonight = dataclasses.replace(self.nights[0], uid="today@test", title="Tonight Test",
                                      start="2026-12-20T19:00:00-05:00", end="2026-12-20T23:00:00-05:00")
        page = build.build_html([tonight], build.SITE_URL, datetime(2026, 12, 20, 12, 0, tzinfo=build.TZ))
        self.assertIn('"start": "2026-12-20T19:00:00-05:00"', page)
        self.assertIn('"end": "2026-12-20T23:00:00-05:00"', page)

    def test_calendar_block_sticks_to_the_chosen_day(self):
        page = build.build_html(self.nights, build.SITE_URL, NOW)
        self.assertIn('<div class="calpar" id="calpar">', page)          # parent ends where the upcoming list starts
        self.assertIn(".calpar > .grid.pin { position:sticky; top:var(--stick-top, 0px);", page)
        self.assertIn(".calpar > .grid.pin { position:relative; top:auto; }", page)   # desktop side-by-side: no sticking
        self.assertIn("function pinGrid()", build.SCRIPT)
        self.assertIn("Math.min(0, M - top, window.innerHeight - M - bottom)", build.SCRIPT)
        self.assertIn('addEventListener("resize", function () { askView(); pinGrid(); });', build.SCRIPT)


class SmallPictures(unittest.TestCase):
    def test_a_big_poster_gets_one_small_copy_and_a_missing_or_light_one_none(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("no Pillow here")
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            out = Path(tmp)
            (out / "posters").mkdir()
            Image.effect_noise((1400, 1750), 60).save(out / "posters/a.png")
            Image.new("RGB", (20, 20)).save(out / "posters/tiny.webp", lossless=True)
            rel = build.small_copy(out, "posters/a.png?v=1")
            with Image.open(out / rel) as im:
                self.assertEqual(im.size, (640, 800))
            made = (out / rel).stat().st_mtime_ns
            self.assertEqual(build.small_copy(out, "posters/a.png"), rel)
            self.assertEqual((out / rel).stat().st_mtime_ns, made)          # made once
            self.assertIsNone(build.small_copy(out, "posters/tiny.webp"))
            self.assertIsNone(build.small_copy(out, "posters/gone.jpg"))


if __name__ == "__main__":
    unittest.main()
