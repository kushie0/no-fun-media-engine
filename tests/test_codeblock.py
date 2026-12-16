"""The Squarespace code-block snippet: the calendar fills the screen on the real store page."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CodeBlock(unittest.TestCase):
    def setUp(self):
        self.src = (ROOT / "squarespace" / "code-block.html").read_text("utf-8")

    def test_handles_height_and_popup_messages(self):
        for marker in ('d.type === "nofun-cal-height"', 'd.type === "nofun-cal-where"',
                       'd.type === "nofun-cal-reveal"', 'type: "nofun-cal-view"',
                       'frame.contentWindow.postMessage'):
            self.assertIn(marker, self.src)

    def test_full_width_releases_only_a_sole_fluid_grid_clip(self):
        # The live /store block sits in a Squarespace Fluid Engine grid with overflow-x: clip;
        # the snippet must release that grid's clip when the calendar is its only block.
        self.assertIn("var sole = !!(grid && grid.querySelectorAll(\".fe-block\").length === 1)", self.src)
        self.assertIn("if (!sole || !grid.contains(clips[i])) return;", self.src)
        self.assertIn("clips[j].style.overflowX = \"visible\"", self.src)
        self.assertIn("frame.style.width = vw + \"px\"; frame.style.marginLeft = -r.left + \"px\"", self.src)

    def test_keeps_the_embed_self_contained_and_same_origin_only(self):
        self.assertIn('var ORIGIN = "https://kushie0.github.io";', self.src)
        self.assertIn('var PAGE = "https://kushie0.github.io/no-fun-media-engine/";', self.src)
        self.assertNotIn("<script src=", self.src)
        self.assertNotIn("http://", self.src)


if __name__ == "__main__":
    unittest.main()
