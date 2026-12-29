import unittest

import numpy as np
import torch

from trajectory_net import Stage, CHANNELS, specs, times
from resolve_ids import trajectories, predict, extrapolate
from held import cases
from measure import metrics


class MotionTests(unittest.TestCase):
    def test_reference_permutations(self):
        torch.set_num_threads(2)
        torch.manual_seed(28)
        model = Stage(CHANNELS, 2).eval()
        with torch.no_grad():
            x = torch.rand(12, 32, 96)
            y = trajectories(model, x)
            torch.testing.assert_close(y.flip(-1), trajectories(model, x.flip(-1)))
            torch.testing.assert_close(
                y.flip(1), trajectories(model, x[[1, 0, 2, 3, 4, 5, 6, 8, 7, 10, 9, 11]])
            )

    def test_seeds(self):
        train = list(specs(60219, 160))
        self.assertTrue(set(s["seed"] for s in train).isdisjoint(s["seed"] for s in cases()))
        for s in train + list(cases()):
            t = times(s)
            self.assertEqual(len(t), 32)
            self.assertEqual(t, sorted(t))
            self.assertEqual(t[0], 0)
            self.assertLessEqual(max(t), 31)

    def test_invalid_video(self):
        with self.assertRaises(ValueError):
            predict(None, None, np.zeros((31, 256, 256, 3), np.uint8), [])

    def test_forecast(self):
        records = [[dict(centre=[2 * t, k] if t < 4 else None) for k in range(2)] for t in range(9)]
        extrapolate(records)
        self.assertEqual(records[6][1]["predicted_centre"], [12.0, 1.0])
        self.assertIsNone(records[6][1]["centre"])
        self.assertIsNone(records[7][1]["predicted_centre"])
        extrapolate(records, [4])
        self.assertIsNone(records[3][0]["predicted_centre"])
        with self.assertRaises(ValueError):
            extrapolate(records, [1])

    def test_gap(self):
        labels = np.full((8, 256, 4), 2, np.uint8)
        labels[[0, 1, 5, 6, 7], :20, :2] = 1
        pred = labels.copy()
        pred[3, :15, :2] = 1
        pred[5] = 2
        scores = metrics(labels, pred, None)
        self.assertEqual(
            (scores["gaps"], scores["returns"], scores["false"], scores["missed"]), (1, 1, 1, 1)
        )
