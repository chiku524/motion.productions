"""Independent pinhole geometry and identity checks on the local checkpoint."""

from pathlib import Path
import sys
import unittest
import torch
from dataclasses import replace
from camera import Camera, Object, render, reflected_objects, render_sequence
from camera_demo import stage, RED
from learn import load_field
from direct import parse, timeline


class CameraChecks(unittest.TestCase):
    def test_reflective_examples(self):
        from observer import reflective_examples

        sample = reflective_examples(model, 71036, 12)
        torch.testing.assert_close(sample, reflective_examples(model, 71036, 12), rtol=0, atol=0)
        images, truth, targets = sample
        self.assertEqual(images.shape, (12, 96, 96, 3))
        self.assertTrue(torch.isfinite(images).all())
        self.assertEqual(targets.shape, (12, 3))
        present = truth.bool().any((1, 2))
        self.assertTrue(present.any() and not present.all())

    def test_backlight_pairs(self):
        from observer import spheres

        a, y, c = spheres(model, 67001, 16)
        b, z, d = spheres(model, 67001, 16, backlight=True)
        self.assertTrue(torch.equal(y, z) and torch.equal(c, d))
        changed = (a != b).flatten(1).any(1)
        self.assertTrue(changed.any() and not changed.all())

    mirror = Object(1, "sphere", (0, 1, 0), 1, (1, 1, 1), "metal")
    ball = Object(2, "sphere", (0.95, 1, 1.8), 0.45, RED)

    def test_reflection_coverage(self):
        camera = Camera((0, 1, 6), (0, 1, 0))
        eye, d = camera.rays(128, "cpu")
        cast = [self.mirror, self.ball]
        a, i, z = render(model, camera, cast, 128, fast=True)
        b, j, w = render(model, camera, cast, 128, fast=True, object_reflections=True)
        self.assertTrue(torch.equal(i, j) and torch.equal(z, w))
        # Independent spherical mirror. Project the secondary centre onto
        # the outgoing half-ray and compare its perpendicular distance.
        radius = (-model.bias[0] / model.scale[0]).item()
        visible = i == 1
        rays = d[visible]
        origin = eye - eye.new_tensor(self.mirror.center)
        t = -(origin * rays).sum(-1)
        t = t - (t.square() - origin.square().sum() + radius**2).sqrt()
        normal = (origin + t[:, None] * rays) / radius
        outgoing = rays - 2 * (normal * rays).sum(-1, keepdim=True) * normal
        delta = eye.new_tensor(self.ball.center) - eye - t[:, None] * rays
        along = (delta * outgoing).sum(-1, keepdim=True).clamp_min(0)
        expected = torch.zeros_like(visible)
        expected[visible] = (delta - along * outgoing).norm(dim=-1) < radius * self.ball.radius
        self.assertGreater(int(expected.sum()), 20)
        self.assertTrue(torch.equal(expected, (a != b).any(-1)))

    def test_secondary_order(self):
        origin = torch.tensor([[0.0, 1.0, 1.0]]).expand(3, 3)
        rays = torch.tensor([[0.0, 0.0, 1.0], [0.0, 0.0, -1.0], [1.0, 0.0, 0.0]])
        near = replace(self.ball, center=(0, 1, 3))
        far = replace(near, identity=3, center=(0, 1, 5), color=(0.0, 1.0, 0.0))

        def trace(cast):
            return reflected_objects(
                model,
                self.mirror,
                [self.mirror, *cast],
                origin,
                rays,
                torch.tensor([0.0, 0.0, -1.0]),
                None,
                False,
            )

        hit, ref = trace([near])
        self.assertEqual(hit.tolist(), [True, False, False])
        self.assertFalse(torch.equal(ref, trace([far])[1]))
        for cast in ([near, far], [far, near]):
            torch.testing.assert_close(trace(cast), (hit, ref))

    def test_moving_reflection(self):
        plan = parse("a medium red ball passes in front of a large white metal cylinder")
        frames = list(timeline(plan))[4::8]
        options = dict(fast=True, shadows=True, object_shadows=True, object_reflections=True)
        cached = render_sequence(model, frames, 96, plan.light, **options)
        for result, (cam, cast) in zip(cached, frames, strict=True):
            torch.testing.assert_close(result, render(model, cam, cast, 96, plan.light, **options))

    def test_invalid_reflections(self):
        for cast, fast in (
            ([self.mirror], True),
            ([self.mirror, self.ball], False),
            ([self.mirror, replace(self.ball, material="glass")], True),
            ([replace(self.mirror, roughness=0.2), self.ball], True),
            ([replace(self.mirror, material="plastic"), self.ball], True),
        ):
            with self.assertRaisesRegex(ValueError, "Object reflections"):
                render(model, Camera(), cast, 32, fast=fast, object_reflections=True)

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
