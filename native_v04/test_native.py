import unittest
import numpy as np
import torch

from role import Stage
from shape_net import Shapes
from track import registration, track, remember
from private_eval import visibility
from compare import score


class NativeTests(unittest.TestCase):
    def test_camera(self):
        obstacles = np.zeros((7, 16, 24), bool)
        for i in range(7):
            obstacles[i, 3:13, 2 + i : 10 + i] = True
        shifts, stable = registration(obstacles)
        np.testing.assert_array_equal(stable, obstacles)
        np.testing.assert_array_equal(shifts[:, 1], np.arange(3, -4, -1))
        self.assertFalse(registration(obstacles & False)[1].any())

    def test_memory(self):
        labels = np.ones((8, 12, 12), np.uint8)
        mask = labels.astype(bool)
        self.assertEqual(remember(labels, mask, np.zeros((8, 4))), 1)
        self.assertEqual(remember(labels, mask, np.eye(4)[[2] * 8]), 3)
        self.assertIsNone(remember(labels, ~mask, np.zeros((8, 4))))
        labels[:4] = 2
        self.assertIsNone(remember(labels, mask, np.zeros((8, 4))))

    def test_cut(self):
        torch.set_num_threads(2)
        net = Shapes().eval()
        role = Stage(4, 3).eval()
        frames = np.random.default_rng(9).integers(0, 256, (16, 48, 64, 3), dtype=np.uint8)
        joined = track(net, role, frames, [9])
        parts = [track(net, role, v) for v in np.split(frames, 2)]
        for index in range(3):
            np.testing.assert_array_equal(joined[index], np.concatenate([p[index] for p in parts]))
        self.assertEqual([r["track"] for r in joined[3]], [1] * 8 + [2] * 8)
        with self.assertRaises(ValueError):
            track(net, role, frames, [1])

    def test_same_shape(self):
        ids = np.full((8, 256, 10), 2, np.uint8)
        ids[[0, 1, 5, 6, 7], :20, :2] = 1
        objects = [dict(identity=i, shape="sphere", material="wood") for i in (1, 2)]
        labels = np.ones_like(ids)
        report = score(ids, objects, dict(v03=labels, v04=labels), ids == 1)
        self.assertEqual(report["v03"]["target_returns"], 0)
        self.assertEqual(report["v04"]["target_returns"], 1)
        self.assertEqual(report["v04"]["scored_hidden"], 0)

    def test_private(self):
        seen = np.ones(32, bool)
        seen[10:18] = False
        self.assertEqual(visibility("1" * 10 + "0" * 8 + "1" * 14, seen)["returns"], 1)
        with self.assertRaises(ValueError):
            visibility("1" * 31, seen)
