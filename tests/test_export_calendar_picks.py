"""Run: python -m unittest discover -s tests"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import calendar_picks  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "export_calendar_picks", ROOT / "scripts" / "posters" / "export_calendar_picks.py")
export = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(export)

MAGICK = shutil.which("magick")


def make_image(path: Path, color: str) -> None:
    subprocess.run([MAGICK, "-size", "600x900", f"xc:{color}", str(path)], check=True)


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
