"""Small CPU regression checks, no external checkpoints."""

import unittest
from unittest.mock import Mock, patch
import numpy as np
import torch
from observe import moving_pixels, trajectory, mark_center
from observer import Observer, SphereObserver, publish


class VisibilityTests(unittest.TestCase):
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
