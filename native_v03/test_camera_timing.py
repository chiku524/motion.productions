"""Verify that camera movement has an independent clock in each shot."""

from dataclasses import replace
import unittest

from direct import parse, shutter_samples, timeline, validate_blur
from take import check_plan


class CameraTimingTests(unittest.TestCase):
    def test_travel(self):
        for mode in ("pan left", "truck right", "dolly in", "arc"):
            plan = parse(f"A red ball stands still with a {mode} camera moving from frame 5 to 20")
            shots = list(timeline(plan))
            base = list(timeline(replace(plan, camera_windows=())))
            validate_blur(plan)
            validate_blur(replace(plan, camera_windows=()))
            self.assertEqual(shots[0][0].eye, base[0][0].eye)
            self.assertEqual(shots[-1][0].target, base[-1][0].target)
            self.assertEqual(
                [k + 1 for k in range(1, 32) if shots[k] != shots[k - 1]], list(range(6, 21))
            )
            self.assertEqual(plan.camera_progress(11.5), 0.5)
            for i in (2, 20):
                for _, cam, _ in shutter_samples(plan, i, shots[i][0]):
                    self.assertEqual(cam, shots[i][0])

    def test_separate_clocks(self):
        p = parse(
            "A green wooden ball rolls left pausing from frame 11 to 21 "
            "under light moving from front to back with a truck left camera moving from frame 2 to 8 "
            "then cut to a fixed camera at frame 10 "
            "then cut to a truck left camera at frame 15 moving from frame 16 to 23"
        )
        shots = list(timeline(p))
        self.assertEqual(
            [s[1] for s in shots], [s[1] for s in timeline(replace(p, camera_windows=()))]
        )
        self.assertEqual(shots[1][0].eye, shots[15][0].eye)
        self.assertEqual(shots[7][0].eye, shots[22][0].eye)
        self.assertNotEqual(shots[15][0], shots[20][0])
        self.assertEqual(shots[15][1], shots[20][1])
        self.assertNotEqual(p.light_at(15), p.light_at(20))
        for i in (8, 9, 13, 14):
            for _, cam, _ in shutter_samples(p, i, shots[i][0]):
                self.assertEqual(cam, shots[i][0])
        self.assertEqual(p.schedule()[-1]["move_frames"], [16, 23])
        with self.assertRaisesRegex(ValueError, "schedule"):
            check_plan({"frames": [{}] * 32, "pause_frames": [11, 21]}, p, "256x256", "square")

    def test_rejected(self):
        for camera in ("tracking", "smooth tracking", "fixed", "three-quarter left"):
            with self.assertRaisesRegex(ValueError, "Time only"):
                parse(
                    f"A yellow sphere moves right with a {camera} camera moving from frame 2 to 21"
                )
        for text in (
            "4 to 4",
            "7 to 5",
            "5 to 33",
            "4 to 10 then cut to a fixed camera at frame 10",
        ):
            with self.assertRaisesRegex(ValueError, "within"):
                parse(f"A blue cube moves right with a dolly in camera moving from frame {text}")
        with self.assertRaisesRegex(ValueError, "within"):
            parse(
                "A red sphere moves left then cut to a pan right camera at frame 16 moving from frame 12 to 24"
            )


if __name__ == "__main__":
    unittest.main()
