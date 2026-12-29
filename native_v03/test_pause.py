"""A subject can pause while camera, lighting and focus keep running."""

from dataclasses import replace
import unittest

import numpy as np
from direct import parse, shutter_samples, timeline, unframed
from take import check_plan
from inspect_timing import fit, floor_stability, inspect


class PauseTests(unittest.TestCase):
    def test_floor_cut(self):
        video = np.zeros((24, 96, 96, 3), dtype=np.uint8)
        self.assertIsNone(inspect(None, video)["timing"])
        video[:, -14:, ::2] = 60
        video[-1] += 20
        self.assertGreater(floor_stability(video), 0.99)
        video[-1] = video[-1, :, ::-1].copy()
        self.assertIsNone(inspect(None, video)["timing"])

    def test_timing_fit(self):
        for pace in ("quickly ", "", "slowly "):
            for hold in ("", " pausing from frame 10 to 16"):
                plan = parse(f"A red ball {pace}rolls left with a smooth stop{hold}")
                masks = np.zeros((plan.frames, 256, 256), dtype=bool)
                for i in range(plan.frames):
                    x = round(210 - 180 * plan.travel(i))
                    masks[i, 100:125, x : x + 18] = True
                estimate = fit(masks)
                self.assertEqual(estimate["pause_frames"], plan.pause)
                self.assertEqual(estimate["direction"], "left")
                self.assertEqual(estimate["easing"], "stop")
                paired = masks.copy()
                paired[:, 100:120, :16] = True
                self.assertIsNone(fit(paired))
                masks[8] = False
                self.assertIsNone(fit(masks))
        self.assertIsNone(fit(np.ones((32, 96, 96), dtype=bool)))
        with self.assertRaises(ValueError):
            fit(np.ones((33, 96, 96), dtype=bool))

    def test_range(self):
        for pace, frames in [("quickly ", 24), ("", 32), ("slowly ", 64)]:
            for a, b in [(2, 3), (frames - 2, frames - 1), (6, 5 + frames // 2)]:
                plan = parse(f"A red ball {pace}rolls left pausing from frame {a} to {b}")
                for easing in ("linear", "start", "stop", "start and stop"):
                    shot = replace(plan, easing=easing)
                    times = np.linspace(0, frames - 1, 8 * (frames - 1) + 1)
                    p = np.array([shot.travel(t) for t in times])
                    self.assertEqual((p[0], p[-1]), (0, 1))
                    self.assertTrue((np.diff(p) >= 0).all())
                    self.assertTrue((np.diff(p[::8]) == 0).sum() == b - a)
                    self.assertEqual(shot.travel(a - 1.25), shot.travel(b - 0.75))

    def test_exposure(self):
        for action in (
            "rolls left",
            "rolls clockwise around a green cube",
            "rolls behind a blue cylinder and in front of a yellow cone",
        ):
            plan = parse(
                f"A red wooden ball {action} pausing from frame 13 to 20 "
                "under light moving from left to right with a fixed camera "
                "then cut to a tracking camera at frame 16"
            )
            shots = list(timeline(plan))
            plain = list(unframed(replace(plan, pause=None)))
            for i in (0, 31):
                self.assertEqual(shots[i][1], plain[i][1])
            self.assertNotEqual(shots[14][0], shots[15][0])
            self.assertNotEqual(plan.light_at(12), plan.light_at(19))
            for i in range(12, 20):
                self.assertEqual(shots[i][1], shots[12][1])
                for _, _, cast in shutter_samples(plan, i, shots[i][0]):
                    self.assertEqual(cast, shots[12][1])
            with self.assertRaisesRegex(ValueError, "pause"):
                check_plan({"frames": [{}] * 32}, plan, "256x256", "square")

    def test_invalid(self):
        for action in (
            "stands still",
            "bounces right",
            "collides with a blue ball",
            "stands behind a red cone",
        ):
            with self.assertRaisesRegex(ValueError, "Pauses"):
                parse(f"A red ball {action} pausing from frame 10 to 18")
        for pair in ("1 to 4", "3 to 3", "4 to 3", "4 to 16", "20 to 24", "12 to 25"):
            with self.assertRaisesRegex(ValueError, "Pause"):
                parse(f"A blue cube quickly moves left pausing from frame {pair}")


if __name__ == "__main__":
    unittest.main()
