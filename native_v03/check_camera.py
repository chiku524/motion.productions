"""Independent pinhole geometry and identity checks on the local checkpoint."""

from pathlib import Path
import sys
import unittest
import torch
from camera import Camera, Object, render
from camera_demo import stage, RED
from learn import load_field
from direct import parse, timeline


class CameraChecks(unittest.TestCase):
    def test_framing(self):
        for prompt in (
            "a red ball collides with a blue ball with a tracking camera",
            "a red cube moves left with a pan right camera",
            "an orange ball bounces right with a dolly in camera",
            "blue cone passes behind a red cube with a tracking camera",
        ):
            frames = list(timeline(parse(prompt)))
            self.assertEqual(len({c.fov for c, _ in frames}), 1)
            for i in [0, 8, 16, 24, 31]:
                camera, objects = frames[i]
                _, ids, _ = render(model, camera, objects, 64)
                self.assertFalse(ids[:, [0, -1]].any() or ids[[0, -1]].any())
                self.assertTrue(ids.any())

    def test_forward_and_rejection(self):
        camera = Camera((2.0, 1.0, 5.0), (1.0, 0.5, 3.0))
        eye, rays = camera.rays(65, "cpu")
        target = torch.tensor(camera.target) - eye
        torch.testing.assert_close(rays[32, 32], target / target.norm())
        torch.testing.assert_close(rays.norm(dim=-1), torch.ones(65, 65))
        with self.assertRaises(ValueError):
            Camera((0, 1, 0), (0, 0, 0)).rays(64, "cpu")

    def test_range(self):
        cam = Camera((0, 1, 6), (0, 1, 0))
        ball = Object(9, "sphere", (0, 1, 0), 0.5, RED)
        _, ids, z = render(model, cam, [ball], 65)
        self.assertEqual(ids[32, 32], 9)
        self.assertAlmostEqual(z[32, 32].item(), 5.5, delta=0.001)
        with self.assertRaises(ValueError):
            render(model, cam, [ball, ball], 65)

    def test_independent_silhouette(self):
        # Exact ray/sphere discriminant. Exclude grazing rays within 0.1% radius.
        for i in (0, 4, 7, 13, 30):
            cam, objects = stage("truck", i / 31)
            eye, d = cam.rays(80, "cpu")
            _, ids, depth = render(model, cam, objects, 80)
            for obj in objects:
                v = torch.tensor(obj.center) - eye
                along = d @ v
                discriminant = obj.radius**2 - v.square().sum() + along.square()
                confident = discriminant.abs() > 0.002 * obj.radius**2
                self.assertTrue(
                    torch.equal(ids[confident] == obj.identity, discriminant[confident] > 0)
                )
                inside = discriminant > 0.01
                truth = along[inside] - discriminant[inside].sqrt()
                torch.testing.assert_close(depth[inside], truth, atol=0.001, rtol=0.0)

    def test_stable_ids(self):
        for i in (0, 9, 16, 23, 31):
            cam, objects = stage("occlusion", i / 31)
            a, ids, z = render(model, cam, objects, 64)
            b, reverse_ids, w = render(model, cam, list(reversed(objects)), 64)
            torch.testing.assert_close(a, b)
            torch.testing.assert_close(z, w)
            self.assertTrue(torch.equal(ids, reverse_ids))
            self.assertEqual((ids == 1).any().item(), i != 16)
            self.assertTrue((ids == 2).any())


if __name__ == "__main__":
    torch.set_num_threads(4)
    model = load_field(Path(sys.argv.pop(1)), "cpu")
    unittest.main()
