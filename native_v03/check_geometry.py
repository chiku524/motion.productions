import unittest
import torch
from geometry import SHAPES, view, distance, rotation, rays


class GeometryTests(unittest.TestCase):
    def test_center(self):
        for shape in SHAPES:
            mask, z, n = view(shape, size=65)
            self.assertTrue(mask[32, 32])
            self.assertAlmostEqual(z[32, 32].item(), 3.5 if shape == "cone" else 3, places=4)
            self.assertEqual(z[0, 0].item(), 0)
            self.assertTrue(torch.all(n[~mask] == 0))

    def test_rotated_surfaces(self):
        for shape in SHAPES:
            m, z, n = view(shape, 0.7, 0.35, size=64)
            o, d = rays(64, "cpu")
            p = (o + z[..., None] * d) @ rotation(0.7, 0.35, "cpu")
            self.assertGreater(m.sum(), 200)
            self.assertTrue((n[m][:, 2] >= -0.01).all())
            self.assertLess(distance(p[m], shape).abs().max(), 0.00011)
            torch.testing.assert_close(n[m].norm(dim=-1), torch.ones_like(z[m]))

    def test_sphere_vs_analytic(self):
        o, _ = rays(128, "cpu")
        r2 = o[..., :2].square().sum(-1)
        mask, z, n = view("sphere", size=128)
        self.assertLessEqual((mask ^ (r2 <= 1)).sum().item(), 8)
        known = r2 < 0.99
        self.assertLess((z[known] - (4 - (1 - r2[known]).sqrt())).abs().max(), 0.001)
        torch.testing.assert_close(n[known][:, :2], o[known][:, :2], atol=0.0003, rtol=0)

    def test_unknown_shape(self):
        with self.assertRaises(ValueError):
            view("unknown", size=4)


if __name__ == "__main__":
    torch.set_num_threads(4)
    unittest.main()
