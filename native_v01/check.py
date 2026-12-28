"""Run explicitly with python native_v01/check.py [weights]. No downloads."""

import json
import sys
import unittest
from pathlib import Path

import torch

from model import FLOOR, FRAMES, SIZE, Native, scenes
from render import scene, render
from train import evaluate, trajectory

EXAMPLE = json.loads(Path(__file__).with_name("example.json").read_text())
WEIGHTS = Path(sys.argv.pop()) if len(sys.argv) == 2 else None


class NativeChecks(unittest.TestCase):
    def test_reference(self):
        s = scenes(128, torch.Generator().manual_seed(103))
        centers = trajectory(s)
        torch.testing.assert_close(centers[:, 0, 0], s[:, 0])
        torch.testing.assert_close(centers[:, -1, 0], s[:, 1])
        torch.testing.assert_close(centers[:, -1, 1], FLOOR - s[:, 3])
        self.assertTrue((centers[:, :, 1] + s[:, 3:4] <= FLOOR + 0.001).all())
        self.assertTrue((centers - s[:, None, 3:4] >= 0).all())

    def test_schema(self):
        for patch in [{"radius": 0}, {"start_x": float("nan")}, {"rgb": [1, 1]}, {"light": 2}]:
            with self.assertRaises(ValueError):
                scene(EXAMPLE | patch)

    def test_reference_frames(self):
        f = render(scene(EXAMPLE), None)
        self.assertEqual(tuple(f.shape), (FRAMES, SIZE, SIZE, 3))
        self.assertTrue((f[0] != f[-1]).any())

    @unittest.skipUnless(WEIGHTS, "provide a trained state dict")
    def test_saved_model(self):
        m = Native()
        m.load_state_dict(torch.load(WEIGHTS, map_location="cpu", weights_only=True))
        metrics = evaluate(m.eval(), "cpu")
        print("Independent CPU sample", metrics)
        self.assertLess(metrics["mean_center_px"], 1)
        self.assertGreater(metrics["mean_visible_iou"], 0.90)
        self.assertLess(metrics["foreground_mae"], 0.05)
        clip = render(scene(EXAMPLE), WEIGHTS)
        self.assertTrue(torch.isfinite(clip).all())
        self.assertTrue((clip[0] != clip[-1]).any())


if __name__ == "__main__":
    torch.set_num_threads(4)
    unittest.main()
