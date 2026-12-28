"""Independent behaviour tests on CPU. Run with the path to the trained state dict."""

import json
from pathlib import Path
import sys
import unittest
import torch
from render import COLORS, compose, parse, pair_paths, load


class Controls(unittest.TestCase):
    def test_registry(self):
        export = (
            Path(__file__).resolve().parents[1]
            / "json registry exports/motion-registries-2026-02-21.json"
        )
        if not export.exists():
            self.skipTest("full registry export only in repository")
        rows = json.loads(export.read_text(encoding="utf8"))["registries"]["pure_static"][
            "primitives"
        ]["color_primaries"]
        self.assertEqual(COLORS, {r["name"]: [r[k] for k in "rgb"] for r in rows})

    def test_language(self):
        for color in COLORS:
            self.assertEqual(
                parse(f"A glossy {color} square bounces right.")["objects"][0]["color"], color
            )
        for bad in [
            "a burgundy ball bounces left",
            "red ball flies",
            "red ball bounces left twice",
        ]:
            with self.assertRaises(ValueError):
                parse(bad)

    def test_contact(self):
        a, b = pair_paths(True, "cpu")
        gap = b[:, 0] - a[:, 0]
        self.assertAlmostEqual(gap.min().item(), 29, places=4)
        self.assertTrue((gap[:9].diff() < 0).all() and (gap[8:].diff() > 0).all())
        for x, r in [(a, 13), (b, 16)]:
            self.assertTrue((x >= r).all() and (x <= 127 - r).all())
        torch.testing.assert_close(a[1] - a[0], b[-1] - b[-2])
        torch.testing.assert_close(b[1] - b[0], a[-1] - a[-2])

    def test_depth(self):
        for relation, channel in [("behind", 2), ("in front of", 0)]:
            frames, _ = compose(model, parse("red ball passes " + relation + " a blue square"))
            self.assertEqual(frames[8, 64, 66].argmax().item(), channel)
            for i, x in [(0, 18), (-1, 108)]:
                self.assertGreater(frames[i, 64, x, 0].item(), 0.5)

    def test_light_and_finish(self):
        def view(material, side):
            prompt = f"{material} red ball collides with blue diamond under light from the {side}"
            return compose(model, parse(prompt))[0][0]

        left, right = view("matte", "left"), view("matte", "right")
        self.assertGreater(left[64, 11, 0], right[64, 11, 0])
        self.assertGreater(right[64, 25, 0], left[64, 25, 0])
        self.assertLess(left[71, 35, 0], right[71, 35, 0])
        self.assertGreater(view("glossy", "left")[60, 15, 1], left[60, 15, 1] + 0.25)

    def test_bounce(self):
        for direction, sign in [("left", -1), ("right", 1)]:
            _, alpha = compose(model, parse("a cyan diamond bounces " + direction))
            centers = torch.stack(
                [torch.nonzero(m > 0.5).float().mean(0) for m in alpha[0, :, :, :, 0]]
            )
            self.assertTrue((sign * centers[:, 1].diff() > 0).all())
            self.assertGreater(centers[6, 0], centers[0, 0] + 60)
            self.assertLess(centers[11, 0], centers[6, 0] - 25)
            self.assertGreater(centers[-1, 0], centers[11, 0] + 25)


if __name__ == "__main__":
    torch.set_num_threads(4)
    model = load(sys.argv.pop(1), "cpu")
    unittest.main()
