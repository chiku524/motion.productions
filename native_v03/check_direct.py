"""Scene parser, plan and visibility regression cases."""

import json
from pathlib import Path
import unittest
import tempfile
from take import modules, take
from direct import DISCOVERIES, PALETTE, parse, timeline
from registry_snapshot import EXPORT, derive, derive_looks
from looks import LOOKS, apply_grade
import torch


class LanguageChecks(unittest.TestCase):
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
