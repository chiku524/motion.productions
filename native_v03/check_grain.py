"""Independent rolling, grain sampling and restart checks."""

from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import torch
from camera import shade_surface
from direct import export, parse, timeline
from grain import fit, load_texture, WoodResponse

weights = None


class RollingChecks(unittest.TestCase):
    def test_no_slip(self):
        for prompt in (
            "a small orange wooden sphere slowly rolls left",
            "a large orange wooden ball rolls right with a tracking camera",
            "a red ball quickly rolls from right to centre with a smooth start and stop",
        ):
            roll = list(timeline(parse(prompt)))
            slide = timeline(parse(prompt.replace("rolls", "moves")))
            start = roll[0][1][0].center[0]
            for (cam, (o,)), (other, (s,)) in zip(roll, slide, strict=True):
                self.assertEqual(cam, other)
                self.assertEqual(replace(o, roll=None), s)
                self.assertAlmostEqual(o.center[0] - start + o.radius * o.roll, 0)
                self.assertEqual(o.center[1], o.radius)

    def test_rolling_pass(self):
        for prompt in (
            "a small blue wooden sphere rolls behind a large cyan cube with a tracking camera",
            "a red ball quickly rolls in front of a purple cone from right to left",
            "a yellow ball slowly rolls behind a red cylinder and in front of a green cube with a smooth stop",
            "a yellow ball rolls behind a blue cube and a blue cylinder then cut to a tracking camera at frame 14",
        ):
            frames = list(timeline(parse(prompt)))
            slides = timeline(parse(prompt.replace("rolls", "passes")))
            start = frames[0][1][0].center[0]
            for (cam, cast), (other, control) in zip(frames, slides, strict=True):
                self.assertEqual(cam, other)
                self.assertEqual(cast[1:], control[1:])
                ball = cast[0]
                self.assertEqual(replace(ball, roll=None), control[0])
                self.assertAlmostEqual(ball.center[0] - start + ball.radius * ball.roll, 0)

    def test_reject(self):
        for prompt in (
            "a red cube rolls right",
            "a red cylinder rolls behind a green ball",
            "a green ball rolls behind a blue cube from left to centre",
            "a green sphere rolls",
            "a green ball rolls left from right to centre",
        ):
            with self.assertRaises(ValueError):
                parse(prompt)
        with self.assertRaisesRegex(ValueError, "wooden"):
            export(None, "a red ball rolls left", None, texture=object())

    def test_rotation(self):
        if weights is None:
            self.skipTest("Run check_grain.py with texture.pt for learned grain parity")
        # Independently evaluate overhead illumination at front hemisphere samples.
        r = np.random.default_rng(850)
        x, y = r.uniform(-0.68, 0.68, (2, 2048))
        z = np.sqrt(1 - x * x - y * y)
        p = torch.tensor(np.stack((x, y, z), -1), dtype=torch.float32)
        up = p.new_tensor([0, 1, 0])
        model = WoodResponse(load_texture(weights, "cpu"))
        for _, (ball,) in list(timeline(parse("a large orange wooden sphere rolls right")))[::7]:
            a = (ball.center[0] + 1.5) / ball.radius
            u, v = np.cos(a) * x - np.sin(a) * y, np.sin(a) * x + np.cos(a) * y
            radius = np.hypot(u + 0.16 * np.sin(3 * v) + 0.42, z + 0.32)
            grain = (
                0.65 + 0.16 * np.sin(42 * radius + 2 * np.sin(4 * v)) + 0.06 * np.cos(86 * radius)
            )
            expected = 0.97 * grain * (0.19 + 0.81 * y.clip(0)) + 0.07 * y.clip(0) ** 20
            for response, limit in ((None, 0.00001), (model, 0.001)):
                red = shade_surface(ball, p, p, p, -up, up, response)[:, 0].detach().numpy()
                self.assertLess(np.abs(red - expected).mean(), limit)
        mask = torch.zeros(len(p), dtype=torch.bool)
        self.assertEqual(shade_surface(ball, p, p, p, -p, up, model, mask).count_nonzero(), 0)

    @patch("grain.INTERVAL", 1)
    def test_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "control", Path(tmp) / "restart"
            with (
                patch("grain.print", side_effect=[None, InterruptedError]),
                self.assertRaises(InterruptedError),
            ):
                fit(b, steps=3, device="cpu")
            with self.assertRaises(ValueError):
                fit(b, steps=4, device="cpu", resume=True)
            with patch("grain.print"):
                fit(b, steps=3, device="cpu", resume=True)
                fit(a, steps=3, device="cpu")
            resumed = load_texture(b / "texture.pt", "cpu").state_dict()
            for key, value in load_texture(a / "texture.pt", "cpu").state_dict().items():
                self.assertTrue(torch.equal(value, resumed[key]))


if __name__ == "__main__":
    torch.set_num_threads(2)
    weights = Path(sys.argv.pop(1))
    unittest.main()
