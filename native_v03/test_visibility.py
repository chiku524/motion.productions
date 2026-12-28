"""Small CPU regression checks, no external checkpoints."""

import unittest
from unittest.mock import Mock, patch
import numpy as np
import torch
from observe import moving_pixels, trajectory
from observer import Observer, publish


class VisibilityTests(unittest.TestCase):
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
