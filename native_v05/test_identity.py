import unittest

import numpy as np
import torch

from identify import match
from matcher import Matcher, raster
from shape_net import Shapes
from benchmark import score
from approved import evaluate
from suite import cases


class IdentityTests(unittest.TestCase):
    def test_swap_and_time(self):
        torch.set_num_threads(2)
        torch.manual_seed(478)
        model = Matcher().eval()
        observer = Shapes().eval()
        video = np.random.default_rng(2).integers(0, 256, (10, 64, 96, 3), dtype=np.uint8)
        boxes = [[2, 5, 24, 55], [51, 10, 87, 49]]
        normal = match(observer, model, video, boxes)
        swapped = match(observer, model, video, boxes[::-1])
        np.testing.assert_array_equal(normal, np.array([0, 2, 1])[swapped])
        order = [0, 9, 8, 7, 6, 5, 4, 3, 2, 1]
        np.testing.assert_array_equal(normal[order], match(observer, model, video[order], boxes))

    def test_invalid_selection(self):
        a = [0, 0, 4, 4]
        for boxes in ([a], [a, a], [a, [0, 0, 6, 16]], [a, [3, 3, 3, 6]]):
            with self.assertRaises(ValueError):
                raster(boxes, 10, 10, "cpu")

    def test_metric(self):
        ids = np.zeros((10, 256, 16), np.uint8)
        ids[:, :, :6] = 1
        ids[:, :, 8:] = 2
        pred = ids.copy()
        pred[0] = 0
        r = score(ids, pred, 5)
        self.assertEqual((r["visible"], r["hits"], r["both"], r["cut_hits"]), (18, 18, 1, 2))
        pred[4:] = np.array([0, 2, 1])[pred[4:]]
        r = score(ids, pred, 5)
        self.assertEqual((r["hits"], r["both"], r["cut_hits"]), (6, 0, 0))

    def test_private_points(self):
        ids = np.ones((32, 288, 512), np.uint8)
        ids[:, :, 256:] = 2
        notes = [[[0.1, 0.1], [0.8, 0.8]] for _ in range(31)]
        notes[2][1] = None
        self.assertEqual(evaluate(ids, notes), dict(visible=61, correct=61, hidden=1, false=1))
        notes[3][1] = [1.0, 0.0]
        with self.assertRaises(ValueError):
            evaluate(ids, notes)

    def test_split(self):
        seeds = set(range(50923, 50923 + 320))
        for suite in (cases(True), cases(), cases(reverse=True), cases(blind=True)):
            for spec in suite:
                self.assertNotIn(spec["seed"], seeds)
                seeds.add(spec["seed"])
