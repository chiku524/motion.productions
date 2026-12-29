"""Regression checks for the optional learned temporal observer."""

import unittest
import numpy as np
import torch

from return_net import network, windows
from shape_net import Shapes, classify


class ContextTests(unittest.TestCase):
    def test_window(self):
        x = torch.arange(12).view(12, 1, 1, 1)
        self.assertEqual(
            windows(x, torch.tensor([0, 11])).flatten().tolist(),
            [0, 0, 2, 0, 5, 0, 9, 11, 9, 11, 6, 11, 2, 11],
        )

    def test_cut_and_mask(self):
        torch.set_num_threads(2)
        net = Shapes().eval()
        model = network().eval()
        video = np.random.default_rng(731).integers(0, 256, (10, 48, 64, 3), dtype=np.uint8)
        params = dict(temporal=True, return_model=model)
        joined = classify(net, video, cuts=[9], **params)
        alone = np.concatenate([classify(net, v, **params) for v in np.split(video, [8])])
        np.testing.assert_array_equal(joined, alone)
        np.testing.assert_array_equal(joined == 0, classify(net, video) == 0)
        for opts in (
            {},
            {"temporal": True, "extended": True},
            {"temporal": True, "multiscale": True},
        ):
            with self.assertRaises(ValueError):
                classify(net, video, return_model=model, **opts)


class StationaryTests(unittest.TestCase):
    def test_partial_return(self):
        from stationary import stationary_memory

        labels = np.zeros((12, 16, 24), np.uint8)
        labels[:, :, 8:16] = 2
        labels[:4, 4:12, :8] = 1
        labels[6:8, 4:12, 16:19] = 2
        labels[8:, 4:12, 16:] = 1
        out = stationary_memory(labels)
        np.testing.assert_array_equal(out == 0, labels == 0)
        self.assertTrue((out[6:8, 4:12, 16:19] == 1).all())
        np.testing.assert_array_equal(out[:, :, 8:16], labels[:, :, 8:16])
        np.testing.assert_array_equal(stationary_memory(labels, [7]), labels)
        labels[:4, 4:12, :8] = 3
        np.testing.assert_array_equal(stationary_memory(labels), labels)
        np.testing.assert_array_equal(stationary_memory(labels * 0), labels * 0)
