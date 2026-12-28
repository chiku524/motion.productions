"""Verify that camera movement has an independent clock in each shot."""

from dataclasses import replace
import unittest

from direct import parse, shutter_samples, timeline, validate_blur
from take import check_plan


class CameraTimingTests(unittest.TestCase):
    def test_light(self):
        for path, axis in (("left to right", 0), ("back to front", 2)):
            prefix = f"A red ball quickly rolls left under light moving from {path}"
            timed = parse(
                prefix + " from frame 6 to 18 with a dolly in camera moving from frame 3 to 11"
            )
            full = parse(prefix + " with a dolly in camera moving from frame 3 to 11")
            self.assertEqual(list(timeline(timed)), list(timeline(full)))
            self.assertEqual(timed.light_at(4.8), full.light_at(0))
            self.assertEqual(timed.light_at(17.2), full.light_at(23))
            self.assertEqual(timed.light_at(11)[axis], 0)
            self.assertLess(timed.light_at(10.8)[axis], timed.light_at(11.2)[axis])
            for suffix in (" from frame 2 to 25", " from frame 7 to 7"):
                with self.assertRaisesRegex(ValueError, "Light timing"):
                    parse(prefix + suffix)
            with self.assertRaisesRegex(ValueError, "light timing"):
                check_plan(
                    {"frames": [{}] * 24, "camera_schedule": timed.schedule()},
                    timed,
                    "256x256",
                    "square",
                )

    def test_focus(self):
        shot = "A blue wooden cube stands behind a green cone"
        fixed = parse(shot + " focusing on the second subject")
        self.assertEqual(fixed.resolve_focus(None), "second")
        with self.assertRaisesRegex(ValueError, "conflicts"):
            fixed.resolve_focus("first")
        rack = shot + " shifting focus from the first to the second subject"
        full = parse(rack)
        self.assertEqual(full.resolve_focus("first-to-second"), "first-to-second")
        self.assertEqual(full.focus_time(15.5), 0.5)
        timed = parse(rack + " from frame 8 to 18 with golden hour grading")
        self.assertEqual(timed.focus_time(6.8), 0)
        self.assertEqual(timed.focus_time(7.25), 0.025)
        self.assertEqual(timed.focus_time(12), 0.5)
        self.assertEqual(timed.focus_time(17.2), 1)
        self.assertEqual(timed.look["preset"], "golden_hour")
        with self.assertRaisesRegex(ValueError, "timing"):
            check_plan({"frames": [{}] * 32, "look": timed.look}, timed, "256x256", "square")
        for invalid in (
            rack + " from frame 2 to 33",
            rack + " from frame 3 to 3",
            rack.replace("second", "first"),
            shot + " focusing on the third subject",
        ):
            with self.assertRaisesRegex(ValueError, "Focus"):
                parse(invalid)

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
