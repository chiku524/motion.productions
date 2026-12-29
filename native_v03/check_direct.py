"""Scene parser, plan and visibility regression cases."""

import json
import math
import numpy as np
from dataclasses import asdict, replace
from pathlib import Path
import unittest
import tempfile
from take import check_plan, modules, take
from direct import DISCOVERIES, PALETTE, parse, timeline, circular_roll, shutter_samples
from registry_snapshot import EXPORT, derive, derive_looks
from looks import LOOKS, apply_grade
import torch


class LanguageChecks(unittest.TestCase):
    def test_stage_controls(self):
        subject = "A large blue metal sphere stands still"
        self.assertEqual(
            parse(subject + " on a slate floor with sunset reflections").discovery_names, ()
        )
        named = parse(
            "A sunset ball passes behind a slate cube on a stone floor with sunset reflections"
        )
        self.assertEqual(named.discovery_names, ("sunset", "slate"))
        self.assertEqual(parse(subject).stage_settings(), (None, "studio"))
        self.assertEqual(parse(subject).stage_settings("oak", "overcast"), ("oak", "overcast"))
        for name in ("softbox", "studio", "sunset", "overcast", "sunset-fill", "filled sunset"):
            env = "sunset-fill" if name == "filled sunset" else name
            plan = parse(subject + " on the slate floor with " + name + " reflections")
            self.assertEqual(plan.stage_settings(), ("slate", env))
            self.assertEqual(plan.stage_settings("slate", env), ("slate", env))
        for bad in (
            " on a tile floor",
            " with sunset reflections with overcast reflections",
            " on a stone floor on an oak floor",
            " with neon reflections",
        ):
            with self.assertRaises(ValueError):
                parse(subject + bad)
        with self.assertRaisesRegex(ValueError, "plastic"):
            parse("A red rubber sphere stands still with overcast reflections").stage_settings()
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "take"
            prompt = subject + " on an oak floor with sunset reflections"
            for opts in (dict(environment="studio"), dict(floor="stone")):
                with self.assertRaisesRegex(ValueError, "conflict"):
                    take(prompt, dst, **opts)
                self.assertFalse(dst.exists())

    def test_three_quarter(self):
        base = "A large violet cube moves right"
        front = list(timeline(parse(base)))
        a = parse(base + " with a three-quarter left camera")
        b = parse(base + " with a three quarter right camera")
        left, right = list(timeline(a)), list(timeline(b))
        for (_, cast), (cam_left, one), (cam_right, two) in zip(front, left, right, strict=True):
            self.assertEqual(cast, one)
            self.assertEqual(cast, two)
            self.assertLess(cam_left.eye[0], 0)
            self.assertAlmostEqual(cam_left.eye[0], -cam_right.eye[0])
            self.assertEqual(cam_left.eye[1:], cam_right.eye[1:])
            self.assertAlmostEqual(math.dist(cam_left.eye, cam_left.target), 6)
            self.assertAlmostEqual(cam_left.fov, cam_right.fov)
        cut = parse(
            base
            + " with a three-quarter left camera then cut to a three-quarter right camera at frame 16"
        )
        self.assertEqual(list(timeline(cut)), left[:15] + right[15:])
        for _, cam, _ in shutter_samples(cut, 15, right[15][0]):
            self.assertEqual(cam, right[15][0])
        with self.assertRaisesRegex(ValueError, "Passes"):
            parse("A red ball passes behind a blue cube with a three-quarter left camera")
        with self.assertRaisesRegex(ValueError, "different camera"):
            parse(
                base
                + " with a three quarter right camera then cut to a three-quarter right camera at frame 8"
            )

    def test_saved_controls(self):
        plan = parse("A red sphere passes behind a blue cube under light moving from left to right")
        frames = [
            dict(
                camera=asdict(cam),
                objects=[{k: v for k, v in asdict(o).items() if v is not None} for o in cast],
                light=plan.light_at(i),
            )
            for i, (cam, cast) in enumerate(timeline(plan))
        ]
        meta = json.loads(json.dumps(dict(frames=frames)))
        check_plan(meta, plan, "256x256", "square")
        with self.assertRaisesRegex(ValueError, "framing"):
            check_plan(meta, plan, "256x256", "fit")
        row = meta["frames"][13]
        for field in ("camera", "objects", "light"):
            original = row.pop(field)
            with self.assertRaisesRegex(ValueError, field + " in frame 14"):
                check_plan(meta, plan, "256x256", "square")
            row[field] = original
        row["objects"].reverse()
        with self.assertRaisesRegex(ValueError, "objects in frame 14"):
            check_plan(meta, plan, "256x256", "square")

    def test_smooth_tracking(self):
        with self.assertRaisesRegex(ValueError, "moving"):
            parse("A blue sphere stands still with a smooth tracking camera")
        linear = parse("A yellow ball moves right with a smooth tracking camera")
        for (a, cast), (b, control) in zip(
            timeline(linear), timeline(replace(linear, camera="tracking")), strict=True
        ):
            self.assertEqual(cast, control)
            np.testing.assert_allclose(a.eye, b.eye, atol=1e-10)
            np.testing.assert_allclose(a.target, b.target, atol=1e-10)

    def test_smooth_tracking_cut(self):
        plan = parse(
            "A white wooden sphere bounces right with a fixed camera then cut to a smooth tracking camera at frame 11",
            spin=True,
        )
        cut = list(timeline(plan))
        for name, indices in [("fixed", range(10)), ("smooth tracking", range(10, 32))]:
            single = replace(plan, camera=name, cuts=())
            frames = list(timeline(single))
            for i in indices:
                self.assertEqual(cut[i], frames[i])
                cam, objects = cut[i]
                self.assertEqual(
                    list(shutter_samples(plan, i, cam)), list(shutter_samples(single, i, cam))
                )
        smooth = replace(plan, camera="smooth tracking", cuts=())
        raw = replace(smooth, camera="tracking")
        for i in (10, 11, 12, 17):
            cam = cut[i][0]
            for (t, c, cast), (tm, _, control) in zip(
                shutter_samples(smooth, i, cam), shutter_samples(raw, i, cam), strict=True
            ):
                self.assertEqual(t, tm)
                self.assertEqual(cast, control)
                self.assertEqual(c.fov, cam.fov)
                self.assertLess(abs(c.target[1] - cam.target[1]), 0.1)

    def test_bounce_spin(self):
        for prompt in ("a white sphere bounces right", "a red wooden ball moves left"):
            with self.assertRaisesRegex(ValueError, "wooden"):
                parse(prompt, spin=True)
        for direction in ("left", "right"):
            for amount in (12, 43, 90):
                prompt = (
                    f"a small white wooden ball bounces {direction} with a {amount} percent rebound"
                )
                plan = parse(prompt, spin=True)
                control = list(timeline(parse(prompt)))
                frames = list(timeline(plan))
                for (cam, (s,)), (view, (base,)) in zip(frames, control, strict=True):
                    self.assertEqual(cam, view)
                    self.assertEqual(replace(s, roll=None), base)
                # Integrating r d(omega) = 5/2 d(vx) gives this independent
                # angle check at all sample times, including across impacts.
                x0 = frames[0][1][0].center[0]
                dx = frames[1][1][0].center[0] - x0
                for i, (cam, objects) in enumerate(frames):
                    for t, _, (s,) in [(i, cam, objects), *shutter_samples(plan, i, cam)]:
                        self.assertAlmostEqual(s.roll, 2.5 * (s.center[0] - x0 - t * dx) / s.radius)

    def test_shutter_times(self):
        plan = parse("red ball moves right then cut to a tracking camera at frame 17")
        frames = list(timeline(plan))
        for index in (0, 15, 16, 31):
            camera = frames[index][0]
            samples = list(shutter_samples(plan, index, camera))
            if index in (0, 31):
                self.assertFalse(samples)
                continue
            np.testing.assert_allclose([t - index for t, _, _ in samples], [-0.2, -0.1, 0.1, 0.2])
            for time, view, cast in samples:
                self.assertEqual(view.fov, camera.fov)
                self.assertAlmostEqual(cast[0].center[0], 3 * time / 31 - 1.5)
                if index == 15:
                    self.assertEqual(camera, view)
                else:
                    self.assertEqual(view.target, cast[0].center)
        with self.assertRaises(ValueError):
            list(shutter_samples(plan, 15, camera, 4))
        with self.assertRaisesRegex(ValueError, "Motion blur"):
            list(shutter_samples(parse("red ball stands still"), 15, camera))
        for prompt in ("red ball bounces left", "red ball collides with blue ball"):
            self.assertEqual(len(list(shutter_samples(parse(prompt), 15, camera))), 4)

    def test_circle_contact(self):
        for size in ("small", "medium", "large"):
            ball, block = parse(
                f"a {size} orange wooden ball rolls clockwise around a large white cube"
            ).objects
            for angle in np.linspace(-math.tau, math.tau, 35):
                pose = circular_roll(ball, block, angle)
                q = np.array(pose.orientation)
                np.testing.assert_allclose(q.T @ q, np.eye(3), atol=1e-12)
                self.assertAlmostEqual(np.linalg.det(q), 1.0)
                x, y, z = pose.center
                self.assertEqual(y, ball.radius)
                self.assertGreater(
                    math.hypot(x, z) - ball.radius - block.radius * math.sqrt(2), 0.11999
                )
                # Track the same material point through the contact instant.
                local = q.T @ [0, -y, 0]

                def world(a):
                    b = circular_roll(ball, block, a)
                    return np.asarray(b.center) + np.array(b.orientation) @ local

                h = 1e-5
                self.assertLess(np.linalg.norm(world(angle + h) - world(angle - h)) / (2 * h), 1e-7)

    def test_circle_path(self):
        for pace, count in (("quickly", 24), ("", 32), ("slowly", 64)):
            for direction, sign in (("clockwise", -1), ("counterclockwise", 1)):
                prompt = f"a small red ball {pace} rolls {direction} around a blue cone with a smooth start and stop"
                frames = list(timeline(parse(prompt + " then cut to tracking camera at frame 10")))
                self.assertEqual(len(frames), count)
                self.assertEqual(frames[0][1][0].center, frames[-1][1][0].center)
                self.assertNotEqual(frames[0][1][0].orientation, frames[-1][1][0].orientation)
                self.assertGreater(sign * frames[1][1][0].center[0], 0)
                fixed = list(timeline(parse(prompt)))
                for i, (cam, cast) in enumerate(frames):
                    self.assertEqual(cast, fixed[i][1])
                    if i >= 9:
                        self.assertEqual(cam.target, cast[0].center)
        for text in (
            "red cube rolls clockwise around blue cone",
            "red ball rolls clockwise around blue cube and orange ball",
            "red ball rolls clockwise around blue cube from left to right",
        ):
            with self.assertRaises(ValueError):
                parse(text)
        obj = frames[0][1][0]
        with self.assertRaises(ValueError):
            replace(obj, roll=0.0)
        with self.assertRaises(ValueError):
            replace(obj, orientation=((1, 0, 0), (0, 1, 0), (0, 0, -1)))

    def test_depth_lighting(self):
        stem = "a red wooden sphere rolls left under light "
        for side, sign in (("left", -1), ("right", 1)):
            self.assertEqual(parse(stem + "from the back " + side).light, (sign * 0.8, 0.75, -0.65))
            with self.assertRaises(ValueError):
                parse(stem + "moving from " + side + " to back")
        for src, dest in (("front", "back"), ("back", "front")):
            p = parse(stem + f"moving from {src} to {dest}")
            keys = [p.light_at(i) for i in range(p.frames)]
            self.assertEqual(keys[0], parse(stem + "from the " + src).light)
            self.assertEqual(keys[-1], parse(stem + "from the " + dest).light)
            self.assertTrue(all(k[:2] == (0.0, 0.75) for k in keys))
            self.assertEqual(keys, sorted(keys, reverse=src == "front"))

    def test_take_routing(self):
        cases = {
            "a blue plastic cube stands still": {"response"},
            "a blue glass sphere moves right": set(),
            "a red wooden ball rolls behind a rough green metal cylinder": {
                "texture",
                "reflection",
            },
            "a red ball bounces left with a high rebound": {"response", "controller"},
            "a satin yellow metal sphere collides with a red metal sphere": {
                "response",
                "reflection",
            },
        }
        for text, expected in cases.items():
            self.assertEqual(set(modules(parse(text))), expected | {"geometry"})

    def test_take_output(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            prompt = "a red ball moves left"
            with self.assertRaises(FileExistsError):
                take(prompt, out)
            with self.assertRaises(FileNotFoundError):
                take(prompt, out / "missing", weights=out)
            self.assertFalse((out / "missing").exists())

    def test_stationary_pairs(self):
        for relation in ("behind", "in front of"):
            text = f"a large red sphere stands {relation} a large blue cube"
            for mode in (
                "fixed",
                "truck left",
                "truck right",
                "dolly in",
                "dolly out",
                "pan left",
                "pan right",
            ):
                rows = list(timeline(parse(text + " with a " + mode + " camera")))
                a, b = rows[0][1]
                self.assertLess(a.center[0], b.center[0])
                self.assertEqual(a.center[2] < b.center[2], relation == "behind")
                self.assertGreater(abs(a.center[2] - b.center[2]), a.radius + b.radius)
                self.assertTrue(all(objects == [a, b] for cam, objects in rows))
                self.assertEqual(len({cam.fov for cam, _ in rows}), 1)
                self.assertEqual(rows[0][0] == rows[-1][0], mode == "fixed")
            linked = text.replace("stands ", "stands directly ")
            rows = list(
                timeline(
                    parse(
                        linked + " with a truck right camera then cut to a fixed camera at frame 15"
                    )
                )
            )
            self.assertTrue(all(a.center[0] == b.center[0] == 0 for cam, (a, b) in rows))
            self.assertNotEqual(rows[13][0].eye, rows[14][0].eye)
            self.assertEqual(rows[14][0], rows[-1][0])

    def test_synchronised_views(self):
        for subject in (
            "red sphere bounces right with a low rebound",
            "blue ball collides with an orange ball",
            "small green sphere slowly passes behind a large cyan cube with a smooth start",
        ):
            a = list(timeline(parse(subject)))
            b = list(timeline(parse(subject + " with a tracking camera")))
            cut = parse(
                subject
                + " then cut to a tracking camera at frame 9 then cut to a static camera at frame 21"
            )
            edited = list(timeline(cut))
            self.assertEqual(edited, a[:8] + b[8:20] + a[20:])
            self.assertEqual([row[1] for row in edited], [row[1] for row in a])
        for bad in (
            "a fixed camera at frame 4",
            "a tracking camera at frame 1",
            "an arc camera at frame 4",
            "a tracking camera at frame 25",
            "a tracking camera at frame 9 then cut to a fixed camera at frame 8",
        ):
            with self.assertRaises(ValueError):
                parse("red cube quickly moves left then cut to " + bad)

    def test_mood_and_grade(self):
        if EXPORT.exists() and (EXPORT.parents[1] / "src/creation/builder.py").exists():
            self.assertEqual(LOOKS, derive_looks())
        prompt = "a calm sphere moves right"
        for mood, grade in LOOKS["defaults"].items():
            plan = parse(f"{prompt} in a {mood} mood")
            self.assertEqual(plan.look["preset"], grade)
            self.assertEqual(list(timeline(plan)), list(timeline(parse(prompt))))
            self.assertEqual(
                parse(f"{prompt} in a {mood} mood with neutral grading").look["preset"], "neutral"
            )
        self.assertEqual(parse(prompt + " with golden hour grading").look["preset"], "golden_hour")
        self.assertIsNone(parse(prompt).look)
        for suffix in [
            " in a fake mood",
            " with pink grading",
            " with moody grading with noir grading",
        ]:
            with self.assertRaises(ValueError):
                parse(prompt + suffix)
        rgb = torch.linspace(0, 1, 300).view(10, 10, 3)
        self.assertTrue(torch.equal(rgb, apply_grade(rgb, "neutral")))
        for preset in LOOKS["grades"]:
            x = apply_grade(rgb, preset)
            self.assertTrue((x >= 0).all() and (x <= 1).all())
            self.assertTrue((x >= 0.449 * rgb).all())

    def test_discoveries(self):
        self.assertEqual(len(DISCOVERIES), 79)
        self.assertFalse(PALETTE.keys() & DISCOVERIES.keys())
        if EXPORT.exists():
            self.assertEqual(DISCOVERIES, derive())
        for name, entry in DISCOVERIES.items():
            obj = parse(f"a small {name} cube stands still").objects[0]
            self.assertEqual(obj.color, tuple(c / 255 for c in entry["rgb"]))
        for alias, original in (("static", "fixed"), ("arc", "orbit")):
            self.assertEqual(
                parse(f"plum cube stands still with an {alias} camera"),
                parse(f"plum cube stands still with a {original} camera"),
            )

    def test_sweep(self):
        for side, other in [("left", "right"), ("right", "left")]:
            plan = parse(f"red sphere moves right under light moving from {side} to {other}")
            self.assertEqual(
                plan.light_at(0), parse(f"red sphere moves right under light from the {side}").light
            )
            self.assertEqual(
                plan.light_at(31),
                parse(f"red sphere moves right under light from the {other}").light,
            )
            with self.assertRaises(IndexError):
                plan.light_at(32)
            with self.assertRaises(ValueError):
                parse(f"red sphere moves right under light moving from {side} to {side}")

    def test_registry(self):
        src = (
            Path(__file__).resolve().parents[1]
            / "json registry exports/motion-registries-2026-02-21.json"
        )
        if not src.exists():
            self.skipTest("Repository snapshot required")
        colors = json.loads(src.read_text(encoding="utf8"))["registries"]["pure_static"][
            "primitives"
        ]["color_primaries"]
        self.assertEqual(len(colors), 16)
        for row in colors:
            obj = parse(f"A {row['name']} rubber sphere moves left").objects[0]
            self.assertEqual(tuple(round(c * 255) for c in obj.color), tuple(row[k] for k in "rgb"))
        self.assertEqual(len(PALETTE), 16)

    def test_order(self):
        a = parse("A glossy red ball passes behind a blue cube under light from the right.")
        b = parse("red plastic sphere passes behind blue cube under light from the right")
        self.assertEqual(a, b)
        self.assertGreater(a.light[0], 0)
        self.assertEqual(len(a.objects), 2)
        for _, (one, two) in timeline(a):
            self.assertEqual((one.identity, two.identity), (1, 2))
            self.assertLess(one.center[2], two.center[2])

    def test_refuse_unsupported(self):
        for phrase in (
            "a red cube bounces left",
            "a brown cone collides with a blue ball",
            "red sphere stands still with a tracking camera",
            "red ball stands behind a blue cube with a tracking camera",
            "red ball stands behind a blue cube and a pink sphere",
            "red sphere stands in front of a blue sphere then cut to an orbit camera at frame 13",
            "red sphere slowly stands directly behind a blue cube",
            "red sphere stands behind a blue cube from left to right",
            "a red ball bounces away",
            "yellow blue cube moves left",
            "a clear yellow ball moves right",
            "a red glass ball passes behind blue glass cube",
            "a red ball moves right with an orbit camera",
        ):
            with self.assertRaises(ValueError):
                parse(phrase)

    def test_camera(self):
        for side in ["left", "right"]:
            for mode in ["truck", "pan"]:
                seq = list(timeline(parse(f"orange cone stands still with a {mode} {side} camera")))
                self.assertEqual(len(seq), 32)
                start, end = seq[0][0], seq[-1][0]
                self.assertEqual(start.eye == end.eye, mode == "pan")
                self.assertEqual(end.target[0] > start.target[0], side == "right")
        for cam, objects in timeline(parse("a red ball bounces right with a tracking camera")):
            self.assertEqual(cam.target, objects[0].center)


if __name__ == "__main__":
    unittest.main()
