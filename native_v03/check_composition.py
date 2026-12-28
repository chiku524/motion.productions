"""Test the structured planner independently of the fitted renderer."""

import unittest
from dataclasses import replace
import math
import numpy as np
from direct import parse, timeline


class CompositionChecks(unittest.TestCase):
    def test_wide_framing(self):
        cases = [
            "a red sphere passes behind a green cube and a blue cylinder with a tracking camera then cut to a fixed camera at frame 20",
            "a large orange ball bounces left with a high rebound",
            "a small yellow ball collides with a large purple ball at frame 15",
            "a large red cube stands directly behind a large cyan cone with a truck left camera",
        ]
        for text in cases:
            plan = parse(text)
            regular = list(timeline(plan))
            self.assertEqual(regular, list(timeline(plan, aspect=1)))
            for aspect in (832 / 480, 512 / 288):
                for (cam, cast), (old, original) in zip(
                    timeline(plan, aspect=aspect), regular, strict=True
                ):
                    self.assertEqual(original, cast)
                    self.assertEqual(replace(cam, fov=old.fov), old)
                    self.assertLessEqual(cam.fov, old.fov)
                    forward = np.subtract(cam.target, cam.eye)
                    forward = forward / np.linalg.norm(forward)
                    right = np.cross(forward, [0, 1, 0])
                    right = right / np.linalg.norm(right)
                    up = np.cross(right, forward)
                    for obj in cast:
                        delta = np.subtract(obj.center, cam.eye)
                        # Test the box against each inset frustum plane independently.
                        slope = 0.94 * math.tan(math.radians(cam.fov / 2))
                        for axis, scale in ((right, aspect), (up, 1)):
                            for sign in (-1, 1):
                                normal = forward * slope * scale + sign * axis
                                self.assertGreaterEqual(
                                    delta @ normal + 1e-8, obj.radius * np.abs(normal).sum()
                                )
        timed = parse(cases[2])
        for aspect in (832 / 480, 512 / 288):
            lenses = {
                next(timeline(replace(timed, impact=i), aspect=aspect))[0].fov
                for i in range(13, 26)
            }
            self.assertEqual(len(lenses), 1)
            self.assertLess(lenses.pop(), next(timeline(timed))[0].fov)
        for invalid in (0, -1, float("nan")):
            with self.assertRaises(ValueError):
                next(timeline(timed, aspect=invalid))

    def test_timed_collision(self):
        for a in ("small ", "medium ", "large ", ""):
            for b in ("small ", "medium ", "large ", ""):
                lenses = set()
                for i in range(13, 26):
                    plan = parse(
                        f"{a}red ball collides with a {b}blue ball at frame {i} then cut to a tracking camera at frame 16"
                    )
                    frames = list(timeline(plan))
                    self.assertEqual(len(frames), 32)
                    self.assertEqual(plan.impact, i)
                    lenses.add((frames[0][0].fov, frames[-1][0].fov))
                    self.assertEqual(frames[i - 1][1][0].center[0], -frames[i - 1][1][1].center[0])
                self.assertEqual(len(lenses), 1)
        for text in (
            "red ball collides with a blue ball at frame 12",
            "red ball collides with a blue ball at frame 26",
            "red ball moves left at frame 16",
        ):
            with self.assertRaises(ValueError):
                parse(text)

    def test_collision_order(self):
        first = list(timeline(parse("small red ball collides with a large pink ball")))
        second = list(
            timeline(parse("large pink ball collides with a small red ball with a tracking camera"))
        )
        for (_, pair), (_, reverse) in zip(first, second, strict=True):
            self.assertEqual([obj.radius for obj in pair], [0.25, 0.66])
            for a, b in zip(pair, reversed(reverse), strict=True):
                self.assertEqual(a.color, b.color)
                self.assertAlmostEqual(a.center[0], -b.center[0])
                self.assertAlmostEqual(a.center[1], b.center[1])

    def test_endpoints_and_rate(self):
        cases = [
            ("left", "centre", -1.5, 0),
            ("centre", "right", 0, 1.5),
            ("right", "left", 1.5, -1.5),
        ]
        for start, end, x0, x1 in cases:
            for pace, n in [("slowly", 64), ("quickly", 24), ("", 32)]:
                plan = parse(f"a small pink cylinder {pace} moves from {start} to {end}")
                frames = list(timeline(plan))
                self.assertEqual(len(frames), n)
                self.assertEqual(frames[0][1][0].center, (x0, 0.25, 0))
                self.assertEqual(frames[-1][1][0].center, (x1, 0.25, 0))
                self.assertEqual(len({cam.fov for cam, _ in frames}), 1)
                xs = [row[0].center[0] for _, row in frames]
                for a, b in zip(xs, xs[1:]):
                    self.assertAlmostEqual(b - a, (x1 - x0) / (n - 1))

    def test_depth_order(self):
        for direction in ("left to right", "right to left"):
            plan = parse(
                "a medium magenta cube passes behind a large white cylinder and "
                f"in front of a blue cone from {direction}"
            )
            self.assertEqual(plan.relations, ("behind", "in front of"))
            for _, (a, b, c) in timeline(plan):
                self.assertEqual([o.identity for o in (a, b, c)], [1, 2, 3])
                self.assertLess(a.center[2] + a.radius, b.center[2] - b.radius)
                self.assertGreater(a.center[2] - a.radius, c.center[2] + c.radius)
                self.assertEqual(b.center[0] < c.center[0], direction.startswith("left"))
                self.assertEqual((a.radius, b.radius, c.radius), (0.42, 0.66, 0.62))

    def test_implicit_repeat(self):
        plan = parse("a red ball passes behind a green cube and a blue cylinder")
        self.assertEqual(plan.relations, ("behind", "behind"))

    def test_size_persists(self):
        for suffix in (
            "bounces left",
            "stands still",
            "moves right",
            "collides with a large red sphere",
        ):
            for _, row in timeline(parse("large rubber blue ball " + suffix)):
                for o in row:
                    self.assertEqual(o.radius, 0.66)
                    self.assertGreaterEqual(o.center[1], o.radius)

    def test_easing_only_changes_subject_timing(self):
        head = "a small red sphere moves from left to right"
        tail = " under light moving from left to right with a truck left camera"
        linear = parse(head + tail)
        for mode in ("start", "stop", "start and stop"):
            plan = parse(head + " with a smooth " + mode + tail)
            shots = list(timeline(plan))
            constant = list(timeline(linear))
            self.assertEqual(shots[0][1], constant[0][1])
            self.assertEqual(shots[-1][1], constant[-1][1])
            self.assertNotEqual(shots[7][1], constant[7][1])
            for i, ((cam, _), (ref, _)) in enumerate(zip(shots, constant, strict=True)):
                self.assertEqual(cam.eye, ref.eye)
                self.assertEqual(plan.light_at(i), linear.light_at(i))

    def test_invalid(self):
        for text in (
            "small large red ball moves left",
            "red cube moves from centre to centre",
            "red sphere collides with blue ball and pink ball",
            "red cube moves right from right to left",
            "red sphere quickly bounces left",
            "red sphere bounces left with a smooth stop",
            "red ball collides with a blue ball with a smooth start",
            "red sphere moves",
            "red sphere passes behind a cube",
            "red ball passes behind a green sphere from left to centre",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)


if __name__ == "__main__":
    unittest.main()
