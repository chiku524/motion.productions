"""Visibility interval and shape agreement regression checks."""

import unittest

import numpy as np

from return_metrics import events, evaluate
from review_take import report
from shape_net import CLASSES


class ReturnTests(unittest.TestCase):
    def setUp(self):
        self.obj = dict(identity=1, shape="sphere", color="red", material="metal")
        self.ids = np.zeros((6, 256, 2), dtype=np.uint8)
        self.ids[[0, 3, 4, 5], :12] = 1
        self.ids[2, :11] = 1
        self.pred = np.zeros_like(self.ids)
        self.pred[1, :12] = CLASSES.index("sphere")
        self.pred[4, :6] = CLASSES.index("sphere")

    def test_internal_only(self):
        self.assertEqual(list(events(np.array([0, 24, 0, 2, 0, 24, 0]), 24)), [])
        gaps = list(events(np.array([24, 0, 25, 0, 26]), 24))
        self.assertEqual([after.tolist() for _, _, after in gaps], [[2], [4]])

    def test_thresholds(self):
        _, data = report(self.ids, [self.obj], self.pred)
        (row,) = data["gaps"]
        self.assertEqual(row["hidden"], [2, 2])
        self.assertEqual(row["after"], [4, 5, 6])
        self.assertEqual(row["observer"]["first"], 5)
        self.assertEqual(row["observer"]["false_frames"], 1)
        self.assertEqual(data["agreement"][4], 0.5)
        self.assertIsNone(data["subjects"][0]["recall"][1])
        _, empty = report(self.ids * 0, [self.obj], self.pred * 0)
        self.assertEqual(empty["agreement"], [None] * 6)

    def test_ambiguous(self):
        objects = [self.obj, dict(self.obj, identity=2)]
        (row,) = evaluate(self.ids, objects, {"test": self.pred})
        self.assertIsNone(row["test"]["false_frames"])
        with self.assertRaisesRegex(ValueError, "subject IDs"):
            report(self.ids, [self.obj, self.obj], self.pred)
        with self.assertRaisesRegex(ValueError, "dimensions"):
            evaluate(self.ids, objects, {"test": self.pred[:-1]})


if __name__ == "__main__":
    unittest.main()
