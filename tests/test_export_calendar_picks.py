"""Run: python -m unittest discover -s tests"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import calendar_picks  # noqa: E402
import build  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "export_calendar_picks", ROOT / "scripts" / "posters" / "export_calendar_picks.py")
export = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(export)

MAGICK = shutil.which("magick")


def make_image(path: Path, color: str, size: str = "600x900") -> None:
    subprocess.run([MAGICK, "-size", size, f"xc:{color}", str(path)], check=True)


def snapshot(out: Path) -> dict[str, bytes]:
    return {str(p.relative_to(out)): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()}


@unittest.skipUnless(MAGICK, "ImageMagick (magick) is required")
class ExportCalendarPicks(unittest.TestCase):
    def test_export_new_changed_noposter_and_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            images = root / "local" / "picks" / "posters"
            images.mkdir(parents=True)
            out = root / "gh-pages"
            (out / "posters").mkdir(parents=True)
            # old public state: a stale pick (removed now) and a changed pick
            make_image(out / "posters" / "2026-12-01_stale-show.jpg", "blue")
            make_image(out / "posters" / "2026-12-02_changed-show.jpg", "yellow")
            old_picks = {"version": 1, "updated": "2026-12-14T00:00:00-05:00", "months": {}, "listings": {
                "2026-12-01/stale-show": {
                    "night": "2026-12-01", "listing_id": "stale-show", "file": "stale.jpg",
                    "src": "posters/2026-12-01_stale-show.jpg", "picked_at": "2026-12-14T00:00:00-05:00"},
                "2026-12-02/changed-show": {
                    "night": "2026-12-02", "listing_id": "changed-show", "file": "changed_old.jpg",
                    "src": "posters/2026-12-02_changed-show.jpg", "picked_at": "2026-12-14T00:00:00-05:00"}}}
            (out / "posters" / "picks.json").write_text(json.dumps(old_picks), "utf-8")
            (out / "posters" / "popular.json").write_text(
                json.dumps({"2026-12-02/changed-show": {"likes": 99}}), "utf-8")
            (out / "events.json").write_text(json.dumps({"nights": [
                {"start": "2026-12-01T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/stale-show"},
                {"start": "2026-12-02T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/changed-show"},
                {"start": "2026-12-03T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/new-show"},
                {"start": "2026-12-04T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/no-poster-show"}]}), "utf-8")
            # review page picks: one new (with likes and a caption price), one changed image, one no-poster
            make_image(images / "new_pick.jpg", "red")
            make_image(images / "changed_new.jpg", "green")
            picks = {"version": 1, "updated": "2026-12-19T10:00:00-05:00", "months": {}, "listings": {
                "2026-12-03/new-show": {
                    "night": "2026-12-03", "listing_id": "new-show", "file": "new_pick.jpg",
                    "src": "posters/2026-12-03_new-show.jpg", "picked_at": "2026-12-19T10:00:00-05:00",
                    "likes": 42, "caption": "Tickets $15 adv / $20 door", "ownerUsername": "private_acct"},
                "2026-12-02/changed-show": {
                    "night": "2026-12-02", "listing_id": "changed-show", "file": "changed_new.jpg",
                    "src": "posters/2026-12-02_changed-show.jpg", "picked_at": "2026-12-19T10:05:00-05:00"},
                "2026-12-04/no-poster-show": {
                    "night": "2026-12-04", "listing_id": "no-poster-show", "file": None,
                    "src": None, "picked_at": "2026-12-19T10:10:00-05:00"}}}
            picks_path = root / "local" / "picks" / "calendar_picks.json"
            picks_path.write_text(json.dumps(picks), "utf-8")

            rc = export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)])
            self.assertEqual(rc, 0)

            # exactly the two picked posters; the stale file is gone
            names = sorted(p.name for p in (out / "posters").iterdir() if p.suffix == ".jpg")
            self.assertEqual(names, ["2026-12-02_changed-show.jpg", "2026-12-03_new-show.jpg"])
            for name in names:
                dims = subprocess.check_output(
                    [MAGICK, "identify", "-format", "%m %w %h %[colorspace]", str(out / "posters" / name)],
                    text=True)
                fmt, w, h, space = dims.split()
                self.assertEqual(fmt, "JPEG")
                self.assertLessEqual(int(w), 480)
                self.assertLessEqual(int(h), 720)
                self.assertEqual(space, "sRGB")

            got = calendar_picks.load(out / "posters" / "picks.json")
            self.assertEqual(got["updated"], "2026-12-19T10:00:00-05:00")
            self.assertEqual(set(got["listings"]), {
                "2026-12-03/new-show", "2026-12-02/changed-show", "2026-12-04/no-poster-show"})
            self.assertEqual(got["listings"]["2026-12-03/new-show"]["src"], "posters/2026-12-03_new-show.jpg")
            self.assertEqual(got["listings"]["2026-12-03/new-show"]["file"], "new_pick.jpg")
            self.assertEqual(got["listings"]["2026-12-03/new-show"]["picked_at"], "2026-12-19T10:00:00-05:00")
            self.assertIsNone(got["listings"]["2026-12-04/no-poster-show"]["src"])
            self.assertIsNone(got["listings"]["2026-12-04/no-poster-show"]["file"])
            # only the v1 fields; no picker/account metadata leaks into the public picks
            for entry in got["listings"].values():
                self.assertEqual(set(entry), {"night", "listing_id", "file", "src", "picked_at"})

            # popular.json refreshed: new likes/caption price, old likes kept for the retained pick
            popular = json.loads((out / "posters" / "popular.json").read_text("utf-8"))
            self.assertEqual(popular["2026-12-03/new-show"], {"likes": 42, "price": 20})
            self.assertEqual(popular["2026-12-02/changed-show"], {"likes": 99})
            self.assertNotIn("2026-12-01/stale-show", popular)

            # public output carries no emails, tokens, local paths or private account names
            published = ((out / "posters" / "picks.json").read_text("utf-8")
                         + (out / "posters" / "popular.json").read_text("utf-8"))
            for bad in ("@", "token", "/Users/", "D:\\", "private_acct", "ownerUsername"):
                self.assertNotIn(bad, published)

    def test_unmatched_pick_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            images = root / "images"
            images.mkdir()
            out = root / "out"
            (out / "posters").mkdir(parents=True)
            (out / "events.json").write_text(json.dumps({"nights": [
                {"start": "2026-12-02T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/real-show"}]}), "utf-8")
            make_image(images / "real.jpg", "red")
            picks = {"version": 1, "updated": "2026-12-19T10:00:00-05:00", "months": {}, "listings": {
                "2026-12-02/moved-page-address": {
                    "night": "2026-12-02", "listing_id": "moved-page-address", "file": "real.jpg",
                    "src": "posters/2026-12-02_moved-page-address.jpg", "picked_at": "2026-12-19T10:00:00-05:00"}}}
            picks_path = root / "picks.json"
            picks_path.write_text(json.dumps(picks), "utf-8")
            summary = export.export(picks_path, images, out)
            self.assertTrue(any("2026-12-02/moved-page-address" in u for u in summary["unmatched"]))

    def test_aborts_on_invalid_or_empty_picks_before_pruning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            images = root / "images"
            images.mkdir()
            out = root / "out"
            (out / "posters").mkdir(parents=True)
            make_image(out / "posters" / "2026-12-01_old-show.jpg", "blue")
            old_picks = {"version": 1, "updated": "2026-12-14T00:00:00-05:00", "months": {}, "listings": {
                "2026-12-01/old-show": {
                    "night": "2026-12-01", "listing_id": "old-show", "file": "old.jpg",
                    "src": "posters/2026-12-01_old-show.jpg", "picked_at": "2026-12-14T00:00:00-05:00"}}}
            (out / "posters" / "picks.json").write_text(json.dumps(old_picks), "utf-8")
            before = snapshot(out)
            picks_path = root / "picks.json"
            cases = [
                ("missing", None),
                ("bad json", "{not json"),
                ("wrong version", json.dumps({"version": 2, "listings": {}, "months": {}})),
                ("empty", json.dumps({"version": 1, "listings": {}, "months": {}})),
                ("bad key", json.dumps({"version": 1, "listings": {"nope": {}}, "months": {}})),
                ("file src mismatch", json.dumps({"version": 1, "months": {}, "listings": {
                    "2026-12-02/x": {"night": "2026-12-02", "listing_id": "x", "file": "x.jpg",
                                     "src": None, "picked_at": "2026-12-19T00:00:00-05:00"}}})),
                ("src file mismatch", json.dumps({"version": 1, "months": {}, "listings": {
                    "2026-12-02/x": {"night": "2026-12-02", "listing_id": "x", "file": None,
                                     "src": "posters/2026-12-02_x.jpg", "picked_at": "2026-12-19T00:00:00-05:00"}}})),
            ]
            for label, text in cases:
                if text is not None:
                    picks_path.write_text(text, "utf-8")
                elif picks_path.exists():
                    picks_path.unlink()
                rc = export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)])
                self.assertNotEqual(rc, 0, label)
                self.assertEqual(snapshot(out), before, label)

    def test_missing_image_or_bad_conversion_aborts_without_pruning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            images = root / "images"
            images.mkdir()
            out = root / "out"
            (out / "posters").mkdir(parents=True)
            # old state with a stale pick and a changed pick whose old file still exists
            make_image(out / "posters" / "2026-12-01_stale-show.jpg", "blue")
            make_image(out / "posters" / "2026-12-02_changed-show.jpg", "yellow")
            old_picks = {"version": 1, "updated": "2026-12-14T00:00:00-05:00", "months": {}, "listings": {
                "2026-12-01/stale-show": {
                    "night": "2026-12-01", "listing_id": "stale-show", "file": "stale.jpg",
                    "src": "posters/2026-12-01_stale-show.jpg", "picked_at": "2026-12-14T00:00:00-05:00"},
                "2026-12-02/changed-show": {
                    "night": "2026-12-02", "listing_id": "changed-show", "file": "changed_old.jpg",
                    "src": "posters/2026-12-02_changed-show.jpg", "picked_at": "2026-12-14T00:00:00-05:00"}}}
            (out / "posters" / "picks.json").write_text(json.dumps(old_picks), "utf-8")
            (out / "events.json").write_text(json.dumps({"nights": [
                {"start": "2026-12-01T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/stale-show"},
                {"start": "2026-12-02T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/changed-show"},
                {"start": "2026-12-03T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/new-show"}]}), "utf-8")
            before = snapshot(out)
            picks_path = root / "picks.json"
            make_image(images / "new.jpg", "red")

            # a new pick whose image is missing must fail, not drop the entry or prune the stale file
            picks_path.write_text(json.dumps({"version": 1, "months": {}, "listings": {
                "2026-12-03/new-show": {"night": "2026-12-03", "listing_id": "new-show",
                                       "file": "missing.jpg", "src": "posters/2026-12-03_new-show.jpg",
                                       "picked_at": "2026-12-19T00:00:00-05:00"}}}), "utf-8")
            self.assertNotEqual(export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)]), 0)
            self.assertEqual(snapshot(out), before)

            # a changed pick cannot fall back to its old public image if --images lacks it
            picks_path.write_text(json.dumps({"version": 1, "months": {}, "listings": {
                "2026-12-02/changed-show": {"night": "2026-12-02", "listing_id": "changed-show",
                                            "file": "changed_new.jpg", "src": "posters/2026-12-02_changed-show.jpg",
                                            "picked_at": "2026-12-19T00:00:00-05:00"}}}), "utf-8")
            self.assertNotEqual(export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)]), 0)
            self.assertEqual(snapshot(out), before)

            # a bad conversion fails before pruning
            (images / "bad.jpg").write_text("not an image", encoding="utf-8")
            picks_path.write_text(json.dumps({"version": 1, "months": {}, "listings": {
                "2026-12-03/new-show": {"night": "2026-12-03", "listing_id": "new-show",
                                       "file": "bad.jpg", "src": "posters/2026-12-03_new-show.jpg",
                                       "picked_at": "2026-12-19T00:00:00-05:00"}}}), "utf-8")
            self.assertNotEqual(export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)]), 0)
            self.assertEqual(snapshot(out), before)

            # an unchanged pick may fall back to its existing public image when --images is empty
            picks_path.write_text(json.dumps({"version": 1, "months": {}, "listings": {
                "2026-12-02/changed-show": old_picks["listings"]["2026-12-02/changed-show"]}}), "utf-8")
            self.assertEqual(export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)]), 0)
            self.assertTrue((out / "posters" / "2026-12-02_changed-show.jpg").is_file())
            self.assertFalse((out / "posters" / "2026-12-01_stale-show.jpg").exists())  # stale pick removed now

    def test_month_poster_keeps_dimensions_and_rescales_taps_together(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            images = root / "images"
            images.mkdir()
            out = root / "out"
            (out / "posters").mkdir(parents=True)
            make_image(images / "month.webp", "purple", "600x800")
            taps = {"first": "2026-11-29", "w": 300, "h": 400,
                    "xs": [10, 50, 100, 150, 200, 250, 280, 300],
                    "ys": [40, 100, 160, 220, 280, 340], "placed": "hand"}
            picks = {"version": 1, "updated": "2026-12-19T10:00:00-05:00",
                     "listings": {"2026-12-11/show": {
                         "night": "2026-12-11", "listing_id": "show", "file": None,
                         "src": None, "picked_at": "2026-12-19T10:00:00-05:00"}},
                     "months": {"2026-12": {"file": "month.webp", "src": "posters/2026-12.jpg",
                                            "picked_at": "2026-12-19T10:00:00-05:00", "taps": taps}}}
            picks_path = root / "picks.json"
            picks_path.write_text(json.dumps(picks), "utf-8")
            self.assertEqual(export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)]), 0)
            dims = subprocess.check_output(
                [MAGICK, "identify", "-format", "%m %w %h", str(out / "posters" / "2026-12.jpg")], text=True).split()
            self.assertEqual(dims, ["JPEG", "600", "800"])   # own dimensions kept (no 480x720 resize)
            got = calendar_picks.load(out / "posters" / "picks.json")["months"]["2026-12"]
            self.assertEqual((got["taps"]["w"], got["taps"]["h"]), (600, 800))
            self.assertEqual(got["taps"]["xs"], [20, 100, 200, 300, 400, 500, 560, 600])
            self.assertEqual(got["taps"]["ys"], [80, 200, 320, 440, 560, 680])

    def test_roundtrip_best_rejected_dual_untouched_month_and_render(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            images = root / "local" / "picks" / "posters"
            images.mkdir(parents=True)
            out = root / "out"
            (out / "posters").mkdir(parents=True)
            events = {"nights": [
                {"start": "2026-12-11T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/best-show"},
                {"start": "2026-12-12T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/rejected-show"},
                {"start": "2026-12-13T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/dual-one"},
                {"start": "2026-12-13T22:00:00-05:00", "page_url": "https://nofuntroy.com/events/dual-two"},
                {"start": "2026-12-14T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/untouched-show"},
                {"start": "2026-12-15T20:00:00-05:00", "page_url": "https://nofuntroy.com/events/kept-show"}]}
            (out / "events.json").write_text(json.dumps(events), "utf-8")
            # an old pick that stays untouched (no source needed in --images)
            make_image(out / "posters" / "2026-12-15_kept-show.jpg", "yellow")
            kept_entry = {"night": "2026-12-15", "listing_id": "kept-show", "file": "kept_old.jpg",
                          "src": "posters/2026-12-15_kept-show.jpg", "picked_at": "2026-12-14T00:00:00-05:00"}
            old_picks = {"version": 1, "updated": "2026-12-14T00:00:00-05:00", "months": {},
                         "listings": {"2026-12-15/kept-show": kept_entry}}
            (out / "posters" / "picks.json").write_text(json.dumps(old_picks), "utf-8")

            for name, color, size in (("best.jpg", "red", "600x900"), ("dual1.jpg", "green", "600x900"),
                                      ("dual2.jpg", "blue", "600x900"), ("month_src.jpg", "purple", "600x800")):
                make_image(images / name, color, size)
            taps = {"first": "2026-11-29", "w": 600, "h": 800,
                    "xs": [20, 100, 200, 300, 400, 500, 560, 600],
                    "ys": [80, 200, 320, 440, 560, 680], "placed": "hand"}
            picks = {"version": 1, "updated": "2026-12-19T10:00:00-05:00",
                     "listings": {
                         "2026-12-11/best-show": {"night": "2026-12-11", "listing_id": "best-show",
                            "file": "best.jpg", "src": "posters/2026-12-11_best-show.jpg",
                            "picked_at": "2026-12-19T10:00:00-05:00"},
                         "2026-12-12/rejected-show": {"night": "2026-12-12", "listing_id": "rejected-show",
                            "file": None, "src": None, "picked_at": "2026-12-19T10:00:00-05:00"},
                         "2026-12-13/dual-one": {"night": "2026-12-13", "listing_id": "dual-one",
                            "file": "dual1.jpg", "src": "posters/2026-12-13_dual-one.jpg",
                            "picked_at": "2026-12-19T10:00:00-05:00"},
                         "2026-12-13/dual-two": {"night": "2026-12-13", "listing_id": "dual-two",
                            "file": "dual2.jpg", "src": "posters/2026-12-13_dual-two.jpg",
                            "picked_at": "2026-12-19T10:00:00-05:00"},
                         "2026-12-15/kept-show": kept_entry},
                     "months": {"2026-12": {"file": "month_src.jpg", "src": "posters/2026-12.jpg",
                                            "picked_at": "2026-12-19T10:00:00-05:00", "taps": taps}}}
            picks_path = root / "local" / "picks" / "calendar_picks.json"
            picks_path.write_text(json.dumps(picks), "utf-8")
            self.assertEqual(export.main(["--picks", str(picks_path), "--images", str(images), "--out", str(out)]), 0)

            got = calendar_picks.load(out / "posters" / "picks.json")
            self.assertEqual(set(got["listings"]), {
                "2026-12-11/best-show", "2026-12-12/rejected-show", "2026-12-13/dual-one",
                "2026-12-13/dual-two", "2026-12-15/kept-show"})
            self.assertIsNone(got["listings"]["2026-12-12/rejected-show"]["file"])
            self.assertIsNone(got["listings"]["2026-12-12/rejected-show"]["src"])
            self.assertEqual(got["months"]["2026-12"]["taps"], taps)

            def night(uid, title, start, end, page, image):
                return build.Night(uid=uid, title=title, start=start, end=end, page_url=page,
                                   ticket_url=None, label=None, image=image)
            ns = [
                night("u1", "Best Show", "2026-12-11T20:00:00-05:00", "2026-12-11T23:00:00-05:00",
                      "https://nofuntroy.com/events/best-show", "https://cdn/best.jpg"),
                night("u2", "Rejected Show", "2026-12-12T20:00:00-05:00", "2026-12-12T23:00:00-05:00",
                      "https://nofuntroy.com/events/rejected-show", "https://cdn/rejected.jpg"),
                night("u3", "Dual One", "2026-12-13T20:00:00-05:00", "2026-12-13T22:00:00-05:00",
                      "https://nofuntroy.com/events/dual-one", "https://cdn/d1.jpg"),
                night("u4", "Dual Two", "2026-12-13T22:00:00-05:00", "2026-12-14T01:00:00-05:00",
                      "https://nofuntroy.com/events/dual-two", "https://cdn/d2.jpg"),
                night("u5", "Untouched Show", "2026-12-14T20:00:00-05:00", "2026-12-14T23:00:00-05:00",
                      "https://nofuntroy.com/events/untouched-show", "https://cdn/untouched.jpg"),
                night("u6", "Kept Show", "2026-12-15T20:00:00-05:00", "2026-12-15T23:00:00-05:00",
                      "https://nofuntroy.com/events/kept-show", "https://cdn/kept.jpg"),
            ]
            build.apply_picks(ns, out)
            self.assertTrue(ns[0].poster.startswith("posters/2026-12-11_best-show.jpg?v="))
            self.assertIsNone(ns[1].poster)                        # rejected-only: no poster, no site flyer
            self.assertIsNone(ns[1].image)
            self.assertTrue(ns[2].poster.startswith("posters/2026-12-13_dual-one.jpg?v="))
            self.assertTrue(ns[3].poster.startswith("posters/2026-12-13_dual-two.jpg?v="))
            self.assertNotEqual(ns[2].poster.split("?")[0], ns[3].poster.split("?")[0])
            self.assertIsNone(ns[4].poster)                        # unpicked: keeps the site flyer fallback
            self.assertEqual(ns[4].image, "https://cdn/untouched.jpg")
            self.assertTrue(ns[5].poster.startswith("posters/2026-12-15_kept-show.jpg?v="))
            posters = build.load_posters(out)
            self.assertIn("2026-12", posters)
            self.assertEqual(posters["2026-12"]["xs"], taps["xs"])
            self.assertTrue(posters["2026-12"]["src"].startswith("posters/2026-12.jpg?v="))
            html = build.build_html(ns, build.SITE_URL, datetime(2026, 12, 19, 10, 0, tzinfo=build.TZ), posters)
            self.assertIn("posters/2026-12.jpg?v=", html)
            self.assertIn("posters/2026-12-11_best-show.jpg?v=", html)
            self.assertIn("https://cdn/untouched.jpg", html)
