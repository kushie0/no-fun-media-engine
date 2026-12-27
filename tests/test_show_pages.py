"""Run: python -m unittest discover -s tests"""
import dataclasses
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build  # noqa: E402
import show_pages as sp  # noqa: E402

NOW = datetime(2026, 12, 11, 16, 0, tzinfo=build.TZ)
SITE = "https://shows.example/cal/"


def night(uid="a", title="Pony in the Pancake / The AMs", start="2026-12-26T18:30:00-05:00", **more):
    return build.Night(uid=uid, title=title, start=start, end=start[:11] + "23:00:00-05:00", page_url="https://www.nofuntroy.com/events/x",
                       **{"ticket_url": None, "label": None, "image": None, **more})


class Head(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.meta, self.links, self.ld, self.tag, self.names = {}, {}, "", "", set()
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a, self.tag = dict(attrs), tag
        self.names |= set(a)
        if tag == "meta":
            self.meta[a.get("property") or a.get("name") or a.get("http-equiv")] = a.get("content")
        if tag == "link":
            self.links[a["rel"]] = a["href"]
        self.json = tag == "script" and a.get("type") == "application/ld+json"

    def handle_data(self, data):
        if self.tag == "script" and getattr(self, "json", False):
            self.ld += data


class Pages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def make(self, *nights, now=NOW):
        book = sp.give_addresses(list(nights), sp.read_book(self.out))
        sp.write(list(nights), book, self.out, SITE, now, build.build_ics)
        return {p.name: p.read_text("utf-8") for p in (self.out / "shows").glob("*.html")}

    def test_a_show_has_a_page_with_a_link_preview_and_event_data(self):
        n = night(poster="posters/x.png?v=1", poster_w=1000, poster_h=1250, prices=[18.73, 24], doors="Doors 6 PM", ticket_url="https://www.eventbrite.com/e/1", about="A <b>holiday</b> show")
        page = self.make(n)["2026-12-26-pony-in-the-pancake-the-ams.html"]
        h = Head(page)
        self.assertEqual(h.meta["og:image"], SITE + "posters/x.png?v=1")
        self.assertEqual(h.meta["og:description"], "Sat, Dec 26, 2026 · 6:30 PM · Doors 6 PM · $18.73 / $24 · No Fun, Troy NY")
        self.assertEqual(h.links["canonical"], SITE + n.page)
        e = json.loads(h.ld)
        self.assertEqual((e["startDate"], e["location"]["address"]["streetAddress"], e["offers"]["price"]), (n.start, "275 River St", "18.73"))
        self.assertIn("A &lt;b&gt;holiday&lt;/b&gt; show", page)
        self.assertIn(">TICKETS</a>", page)

    def test_nothing_in_a_listing_can_become_code(self):
        bad = '"><script>alert(1)</script></title>'
        page = self.make(night(title=bad, about=bad, label=bad + "$5", image='https://x/"onerror="1.jpg', ticket_url='https://e/"onclick="1'))
        text = next(v for k, v in page.items() if k != "2026-12-26.html")
        self.assertEqual(text.count("<script"), 2)
        self.assertEqual([x for x in Head(text).names if x.startswith("on")], [])
        self.assertEqual(json.loads(Head(text).ld)["name"], bad)

    def test_a_night_with_one_show_leads_to_it_and_two_are_listed(self):
        a, b, c = night(), night("b", "EYEHATEGOD", "2026-12-20T18:30:00-05:00"), night("c", "Trace Mountains", "2026-12-20T20:00:00-05:00", venue="Hangar on the Hudson, 675 River St, Troy, NY")
        pages = self.make(a, b, c)
        self.assertIn("url=2026-12-26-pony", Head(pages["2026-12-26.html"]).meta["refresh"])
        two = pages["2026-12-20.html"]
        self.assertTrue("2026-12-20-eyehategod.html" in two and "2026-12-20-trace-mountains.html" in two and "refresh" not in Head(two).meta)
        self.assertEqual(json.loads(Head(pages["2026-12-20-trace-mountains.html"]).ld)["location"]["name"], "Hangar on the Hudson")
        self.assertIn("LOCATION:Hangar on the Hudson", (self.out / "shows/2026-12-20-trace-mountains.ics").read_text())
        locs = re.findall("<loc>(.*?)</loc>", (self.out / "sitemap.xml").read_text())
        self.assertEqual(len(locs), 5)
        self.assertNotIn(SITE + "shows/2026-12-26.html", locs)

    def test_a_given_address_keeps_working(self):
        self.make(night())
        n = night(title="Pony in the Pancake Holiday Show")
        self.make(n)
        self.assertEqual(n.page, "shows/2026-12-26-pony-in-the-pancake-the-ams.html")                 # a new title: same address
        n = night(start="2027-01-30T18:30:00-05:00")
        pages = self.make(n)
        self.assertEqual(n.page, "shows/2027-01-30-pony-in-the-pancake-the-ams.html")                 # a new date: the old one leads there
        self.assertIn("url=2027-01-30-pony", Head(pages["2026-12-26-pony-in-the-pancake-the-ams.html"]).meta["refresh"])
        n = night()
        pages = self.make(n)                                                                           # and back again
        self.assertNotIn("refresh", Head(pages[Path(n.page).name]).meta)
        n = night("from-eventbrite")
        self.make(n)
        self.assertEqual(n.page, "shows/2026-12-26-pony-in-the-pancake-the-ams.html")                 # another source's id for the same show

    def test_a_show_taken_off_says_so_and_a_past_one_stays(self):
        a, b = night(), night("b", "Other", "2026-12-27T19:00:00-05:00")
        self.make(a, b)
        pages = self.make(b)
        gone = pages["2026-12-26-pony-in-the-pancake-the-ams.html"]
        self.assertIn("not on the calendar right now", gone)
        self.assertEqual(Head(gone).meta["robots"], "noindex")
        self.assertIn("not on the calendar right now", pages["2026-12-26.html"])
        pages = self.make(night("n", "New year", "2027-03-01T19:00:00-05:00"), now=datetime(2027, 2, 1, tzinfo=build.TZ))
        self.assertIn("Other", pages["2026-12-27-other.html"])

    def test_same_title_twice_on_a_night_and_closures(self):
        a, b, c = night("a", "Open Mic"), night("b", "Open Mic", "2026-12-26T22:00:00-05:00"), night("c", "CLOSED FOR WINTER BREAK", "2027-01-01T12:00:00-05:00")
        self.make(a, b, c)
        self.assertEqual([a.page, b.page, c.page], ["shows/2026-12-26-open-mic.html", "shows/2026-12-26-open-mic-2.html", None])

    def test_a_day_with_shows_never_says_nothing_is_listed(self):
        self.assertRegex(build.SCRIPT, r'if \(ol\.childNodes\.length\) box\.appendChild\(ol\);\n\s*else box\.appendChild\(el\("p", "none"')

    def test_slugs(self):
        self.assertEqual(sp.slug("Björk & The AM’s / $5!"), "bjork-and-the-ams-5")
        self.assertLessEqual(len(sp.slug("word " * 40)), 50)
        self.assertEqual(sp.slug("???"), "show")

    def test_the_calendar_links_each_show_and_a_broken_book_stops_the_build(self):
        self.addCleanup(setattr, build, "SHOW_PAGE_LINKS", build.SHOW_PAGE_LINKS)
        build.SHOW_PAGE_LINKS = True
        n = night()
        build.write_site([n], self.out, SITE, False, NOW)
        index = (self.out / "index.html").read_text("utf-8")
        self.assertIn('"page": "shows/2026-12-26-pony-in-the-pancake-the-ams.html"', index.replace('":"', '": "'))
        self.assertFalse(build.write_site([dataclasses.replace(n)], self.out, SITE, False, NOW))
        (self.out / n.page).unlink()                                                                  # an upload that left the pages out
        self.assertTrue(build.write_site([dataclasses.replace(n)], self.out, SITE, False, NOW) and (self.out / n.page).exists())
        (self.out / "shows/links.json").write_text("{cut")
        with self.assertRaises(ValueError):
            build.write_site([dataclasses.replace(n)], self.out, SITE, True, NOW)


class Switch(unittest.TestCase):
    def test_links_to_show_pages_can_be_hidden_and_brought_back(self):
        was = build.SHOW_PAGE_LINKS
        self.addCleanup(setattr, build, "SHOW_PAGE_LINKS", was)
        with tempfile.TemporaryDirectory() as tmp:
            out, page = Path(tmp), "shows/2026-12-26-pony-in-the-pancake-the-ams.html"
            for on in (True, False, True):                                       # no --force: turning it is enough for a new build
                build.SHOW_PAGE_LINKS = on
                self.assertTrue(build.write_site([night(ticket_url="https://www.eventbrite.com/e/1")], out, SITE, False, NOW))
                index = (out / "index.html").read_text("utf-8")
                self.assertEqual(page in index, on)
                self.assertEqual(page in (out / "sitemap.xml").read_text("utf-8"), on)
                self.assertIn("https://www.eventbrite.com/e/1", index)
                self.assertTrue((out / page).exists() and (out / page).with_suffix(".ics").exists() and (out / "shows/2026-12-26.html").exists())   # links already sent


if __name__ == "__main__":
    unittest.main()
