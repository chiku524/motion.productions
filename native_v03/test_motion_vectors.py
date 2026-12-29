"""Projection, material rotation, occlusion and frame-boundary checks."""

from dataclasses import asdict
import math
import unittest

import numpy as np

from camera import Camera, Object
from motion_vectors import local, project, sample, sample_pair


class VectorTests(unittest.TestCase):
    def test_round_trip(self):
        camera = Camera((2, 1.5, 6), (-0.3, 0.65, 0.2), 47)
        eye, rays = camera.rays((64, 48), "cpu")
        positions = (eye + rays * 4.3).numpy().reshape(-1, 3)
        uv, z, r = project(positions, camera, (48, 64))
        y, x = np.indices((48, 64))
        np.testing.assert_allclose(uv, np.column_stack([x.ravel(), y.ravel()]), atol=2e-5)
        np.testing.assert_allclose(r, 4.3, atol=2e-6)
        self.assertTrue((z > 0).all())

    def test_rotation(self):
        def ball(**opts):
            return Object(1, "sphere", (0, 0, 0), 1, (1, 0, 0), "wood", **opts)

        matrix = local(ball(roll=math.pi / 2))
        np.testing.assert_allclose([1, 0, 0] @ matrix.T, [0, 1, 0], atol=1e-10)
        np.testing.assert_allclose(local(ball(orientation=matrix.tolist())), matrix)

    def test_mask(self):
        camera = Camera((0, 0, 4), (0, 0, 0), 90)

        def pose(x):
            return dict(
                camera=asdict(camera), objects=[asdict(Object(1, "cube", (x, 0, 0), 1, (1, 0, 0)))]
            )

        ids = np.zeros((9, 9), np.uint8)
        ids[4, 4] = 1
        depth = np.full((9, 9), 4.5)
        next_ids = np.roll(ids, 1, axis=1)
        next_depth = depth.copy()
        next_depth[4, 5] = math.hypot(4.5, 1)
        xy, uv, _, valid = sample_pair(pose(0), pose(1), ids, depth, next_ids, next_depth)
        np.testing.assert_allclose(uv - xy, [[1, 0]], atol=1e-10)
        self.assertTrue(valid[0])
        for labels, distances in [(ids, next_depth), (next_ids, next_depth * 0.1)]:
            self.assertFalse(sample_pair(pose(0), pose(1), ids, depth, labels, distances)[3][0])
        self.assertEqual(len(sample_pair(pose(0), pose(1), ids * 0, depth, ids, depth)[0]), 0)
        self.assertFalse(sample_pair(pose(0), pose(12), ids, depth, next_ids, next_depth)[3][0])

    def test_sample(self):
        image = np.arange(12).reshape(2, 2, 3)
        np.testing.assert_allclose(
            sample(image, np.array([[0.5, 0.5], [1, 1]])), [[4.5, 5.5, 6.5], [9, 10, 11]]
        )


if __name__ == "__main__":
    unittest.main()
