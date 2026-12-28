"""Small CPU regression checks, no external checkpoints."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import numpy as np
import torch
from observe import (
    moving_pixels,
    trajectory,
    mark_center,
    select_colour,
    colour_support,
    sphere_scores,
    strongest,
    require_presence,
    estimate,
    compensate,
)
from looks import LOOKS, apply_grade
from observer import COLORS, Observer, SphereObserver, nearest_colours, rgb, publish, train
from camera import Object
from reflector_guard import save_guard, load_guard, non_spherical_metal


class VisibilityTests(unittest.TestCase):
    def test_floor_training_configuration(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "geometry.pt"
            path.write_bytes(b"fixture")
            with self.assertRaisesRegex(ValueError, "sphere"):
                train(path, folder, "cpu", 1, True, floors=True)
            with self.assertRaisesRegex(ValueError, "finishes"):
                train(path, folder, "cpu", 1, True, sphere=True, floors=True, paired_shadows=True)
            torch.save(dict(floors=True, paired_shadows=True), folder / "latest.pt")
            with self.assertRaisesRegex(ValueError, "matching training data"):
                train(path, folder, "cpu", 1, True, sphere=True, floors=True)
            for saved in (False, True):
                torch.save(dict(floors=saved), folder / "latest.pt")
                with self.assertRaisesRegex(ValueError, "matching training data"):
                    train(path, folder, "cpu", 1, True, sphere=True, floors=not saved)

    def test_reflection_resume(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "geometry.pt"
            path.write_bytes(b"fixture")
            with self.assertRaisesRegex(ValueError, "varied"):
                train(path, folder, "cpu", 1, True, sphere=True, reflections=True)
            torch.save(dict(varied=True, backlight=True), folder / "latest.pt")
            with self.assertRaisesRegex(ValueError, "matching training data"):
                train(path, folder, "cpu", 1, True, sphere=True, varied=True)
            for saved in (False, True):
                torch.save(dict(varied=True, reflections=saved), folder / "latest.pt")
                with self.assertRaisesRegex(ValueError, "matching training data"):
                    train(
                        path,
                        folder,
                        "cpu",
                        1,
                        True,
                        sphere=True,
                        varied=True,
                        reflections=not saved,
                    )

    def test_reflector_sidecar(self):
        objects = [
            Object(i, shape, (0, 1, 0), 1, (1, 1, 1), finish)
            for i, shape, finish in [
                (1, "sphere", "metal"),
                (2, "cube", "metal"),
                (3, "cone", "plastic"),
            ]
        ]
        labels = torch.arange(4).view(1, 2, 2)
        mask = non_spherical_metal(labels, objects)
        self.assertTrue(torch.equal(mask, labels == 2))
        with TemporaryDirectory() as tmp:
            clip = Path(tmp) / "take.mp4"
            clip.write_bytes(b"first")
            save_guard(clip, mask)
            np.testing.assert_array_equal(load_guard(clip, mask.shape), mask.numpy())
            with self.assertRaisesRegex(ValueError, "Invalid reflector"):
                load_guard(clip, (2, 1, 2))
            clip.write_bytes(b"second")
            with self.assertRaisesRegex(ValueError, "different video"):
                load_guard(clip, mask.shape)

    def test_guard_filters_verification(self):
        model = SphereObserver().eval()
        video = np.zeros((4, 32, 64, 3), dtype=np.uint8)
        logits = torch.full((4, 32, 64), -2.0)
        logits[:, 10:20, 20:30] = 4.0
        with patch.object(model, "segment", return_value=logits):
            baseline = sphere_scores(model, video)
            guarded = sphere_scores(model, video, (logits > 0).numpy())
            self.assertEqual(baseline[0]["green"], 4)
            self.assertEqual(guarded[0]["green"], 0)
            self.assertEqual(guarded[2]["green"], -2)
            interior = np.zeros_like(video[..., 0], dtype=bool)
            interior[:, 11:19, 21:29] = True
            self.assertEqual(sphere_scores(model, video, interior)[0]["green"], 4)
            self.assertEqual(sphere_scores(model, video, interior, edge_margin=True)[0]["green"], 0)
            self.assertEqual(baseline, sphere_scores(model, video))

    def test_known_grade(self):
        original = torch.randint(
            256, (3, 127, 115, 3), generator=torch.Generator().manual_seed(987)
        )
        for preset in LOOKS["grades"]:
            encoded = apply_grade(original.float() / 255, preset).mul(255).round().byte().numpy()
            saved = encoded.copy()
            recovered = compensate(encoded, preset, "cpu")
            np.testing.assert_array_equal(encoded, saved)
            np.testing.assert_allclose(recovered, original.numpy(), atol=1)
        self.assertIs(compensate(saved, None, "cpu"), saved)
        with self.assertRaisesRegex(ValueError, "grade"):
            compensate(saved, "unfamiliar", "cpu")
        with self.assertRaisesRegex(ValueError, "8-bit"):
            compensate(saved.astype(float), "noir", "cpu")

    def test_training_guard(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            path = folder / "geometry.pt"
            path.write_bytes(b"fixture")
            with self.assertRaisesRegex(ValueError, "varied"):
                train(path, folder, "cpu", 1, True, sphere=True, hard_negatives=True)
            with self.assertRaisesRegex(ValueError, "finishes"):
                train(path, folder, "cpu", 1, True, sphere=True, finishes=[path, path])
            with self.assertRaisesRegex(ValueError, "shape-negatives"):
                train(path, folder, "cpu", 1, True, sphere=True, varied=True, shape_negatives=True)
            torch.save({"varied": True, "shape_negatives": True}, folder / "latest.pt")
            with self.assertRaisesRegex(ValueError, "matching training data"):
                train(path, folder, "cpu", 1, True, sphere=True, varied=True)
            torch.save(
                {"varied": True, "material_sources": ["wood", "metal"]}, folder / "latest.pt"
            )
            for finishes in (None, [path, path]):
                with self.assertRaisesRegex(ValueError, "matching training data"):
                    train(path, folder, "cpu", 1, True, sphere=True, varied=True, finishes=finishes)
            for stored, requested in [(True, False), (False, True)]:
                state = {"varied": True}
                if stored:
                    state["hard_negatives"] = True
                torch.save(state, folder / "latest.pt")
                with self.assertRaisesRegex(ValueError, "matching training data"):
                    train(
                        path,
                        folder,
                        "cpu",
                        1,
                        True,
                        sphere=True,
                        varied=True,
                        hard_negatives=requested,
                    )

    def test_nearest_colours(self):
        cues = torch.tensor([rgb(c) for c in COLORS])
        other = nearest_colours(cues)
        self.assertTrue((other != cues).any(1).all())
        for a, b in (("teal", "cyan"), ("magenta", "purple"), ("yellow", "orange")):
            torch.testing.assert_close(other[COLORS.index(a)], cues[COLORS.index(b)])

    def test_reject_ambiguous_colour(self):
        for a, b in [(0, 0), (7, 1), (12, 9), (24, 24)]:
            self.assertIsNone(select_colour({"cyan": a, "teal": b}, 32))
        self.assertEqual(select_colour({"cyan": 4, "teal": 18}, 32), "teal")
        self.assertEqual(select_colour({"cyan": 8, "teal": 12}, 32), "teal")

    def test_colour_counts(self):
        model = SphereObserver().eval()
        video = np.zeros((4, 32, 64, 3), dtype=np.uint8)
        counts = colour_support(model, video)
        self.assertEqual(sphere_scores(model, video)[0], counts)
        for name in COLORS:
            expected = (estimate(model, video, name).sum((1, 2)) >= 12).sum()
            self.assertEqual(counts[name], expected)

    def test_median_evidence(self):
        self.assertIsNone(require_presence("white", None))
        self.assertIsNone(require_presence(None, "white"))
        self.assertEqual(require_presence("cyan", "teal"), "cyan")
        self.assertIsNone(strongest({"red": 1, "blue": 1}))
        self.assertIsNone(strongest({"red": 0, "blue": -1}))
        self.assertEqual(strongest({"red": 2, "blue": 1}), "red")
        # A single large response cannot override three absent frames.
        model = SphereObserver().eval()
        video = np.zeros((4, 256, 256, 3), dtype=np.uint8)
        logits = torch.full((4, 256, 256), -1.0)
        logits[0, :, :] = 50
        with patch.object(model, "segment", return_value=logits):
            counts, fixed, scaled = sphere_scores(model, video)
        self.assertEqual(counts["red"], 1)
        self.assertEqual(fixed, scaled)
        self.assertEqual(scaled["red"], -1)

    def test_truck_occlusion(self):
        t = np.linspace(0, 1, 32)
        x = 186 - 116 * (3 * t * t - 2 * t**3)
        masks = np.zeros((32, 256, 256), dtype=bool)
        for i, centre in enumerate(x.round().astype(int)):
            if not 12 <= i <= 19:
                masks[i, 100:110, centre - 5 : centre + 5] = True
        track = trajectory(masks, tracking=True, infer_easing=True)
        self.assertEqual(track["easing"], "start and stop")
        np.testing.assert_allclose(np.array(track["fit_xy"])[12:20, 0], x[12:20], atol=0.5)
        self.assertFalse(masks[12:20].any())

    def test_wide_frames(self):
        model = SphereObserver().eval()
        for w, h in ((256, 256), (512, 288), (832, 480)):
            frames = np.zeros((5, h, w, 3), dtype=np.uint8)
            frames[2, 117:125, w - 21 : w - 13] = 255
            self.assertTrue(moving_pixels(frames)[2, 120, w - 16])
            mark_center(frames[0], (w - 16, h - 20))
            self.assertEqual(frames[0, h - 20, w - 16].tolist(), [255, 170, 0])
            with torch.inference_mode():
                out = model(torch.rand(1, h, w, 3), torch.rand(1, 3))
            self.assertEqual(out.shape, (1, h, w))

    def test_disappear_and_return(self):
        frames = np.zeros((24, 256, 256, 3), dtype=np.uint8)
        frames[:, 100:140, 50:80] = 200
        for i, frame in enumerate(frames):
            if 4 <= i <= 8 or 14 <= i <= 18:
                continue
            x = 10 + i * 10
            frame[120:130, x : x + 10] = 200
        masks = moving_pixels(frames)
        self.assertFalse(masks[5].any())
        self.assertFalse(masks[16].any())
        # A single noisy frame cannot pull the estimate away from the path.
        masks[13, 50:70, 30:55] = True
        points = trajectory(masks)
        self.assertNotIn(13, points["support"])
        np.testing.assert_allclose(points["fit_xy"][5], [65, 125], atol=1e-5)
        np.testing.assert_allclose(points["fit_xy"][16], [175, 125], atol=1e-5)
        self.assertFalse(masks[16].any())

    def test_unreliable(self):
        frames = np.full((8, 256, 256, 3), 128, dtype=np.uint8)
        frames[3, 128, 128] = 230
        self.assertFalse(moving_pixels(frames).any())
        masks = np.zeros(frames.shape[:-1], dtype=bool)
        self.assertIsNone(trajectory(masks))
        masks[:, 100:150, 20:60] = True
        self.assertIsNone(trajectory(masks))
        masks[3:5] = False
        track = trajectory(masks, tracking=True)
        np.testing.assert_allclose(track["fit_xy"][3], [40, 125], atol=1e-5)
        self.assertNotIn(3, track["support"])
        for sample in (frames[:2], frames[:, ::2], frames.astype(float)):
            with self.assertRaises(ValueError):
                moving_pixels(sample)

    def test_observers(self):
        for chroma, context in ((False, False), (True, False), (True, True)):
            m = Observer(chroma, context)
            frames = torch.rand(2, 80, 80, 3)
            cue = torch.rand(2, 3)
            y = m(frames, cue)
            self.assertEqual(y.shape, (2, 80, 80))
            self.assertTrue(torch.isfinite(y).all())

    @patch("observer.time.sleep")
    def test_transient_lock(self, delay):
        temp = Mock()
        temp.replace.side_effect = [PermissionError(), None]
        publish(temp, "latest.pt")
        delay.assert_called_once()
        self.assertEqual(temp.replace.call_count, 2)
        temp.replace.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            publish(temp, "latest.pt")


if __name__ == "__main__":
    unittest.main()
