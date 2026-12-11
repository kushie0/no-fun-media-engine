"""Run: python -m unittest discover -s tests"""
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
        self.assertEqual(page.count('class="night"'), 25)

    def test_month_view_is_wired(self):
        from datetime import datetime
        page = build.build_html(self.nights, build.SITE_URL, datetime.now(tz=build.TZ))
        self.assertIn('data-view="month"', page)
        self.assertIn('id="grid"', page)
        self.assertEqual(page.count('class="night"'), len(self.nights))
        for n in self.nights:
            self.assertIn(f'data-uid="{n.uid}"', page)
        self.assertNotIn("{style}", page)
        self.assertNotIn("{script}", page)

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

    def test_unchanged_nights_write_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            self.assertTrue(build.write_site(self.nights, out, build.SITE_URL, False, NOW))
            self.assertFalse(build.write_site(self.nights, out, build.SITE_URL, False, NOW))
            self.assertTrue((out / "calendar.ics").exists())

    def test_bad_feed_keeps_old_site(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text("not json")
            self.assertEqual(build.main(["--feed", str(bad), "--out", str(Path(d) / "site")]), 2)
            self.assertFalse((Path(d) / "site").exists())


if __name__ == "__main__":
    unittest.main()
