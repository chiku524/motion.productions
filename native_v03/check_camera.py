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
from lens import Lens, disk, distance, validate_focus
from ambient import Ambient, dense, obstruction, sphere
from ground import Ground, differential
from environments import EnvironmentResponse, MAPS, validate_environment


class CameraChecks(unittest.TestCase):
    def test_reflection_environments(self):
        body = Object(1, "sphere", (0, 1, 0), 1, RED, "metal")
        cam = Camera()
        for material in ("metal", "glass", "plastic", "rubber", "wood"):
            objects = [replace(body, material=material)]
            before, labels, depth = render(model, cam, objects, 64, fast=True)
            for name in MAPS:
                response = EnvironmentResponse(None, name)
                rgb, ids, z = render(model, cam, objects, 64, fast=True, response=response)
                self.assertTrue(torch.equal(ids, labels) and torch.equal(depth, z))
                self.assertTrue(torch.equal(rgb[ids == 0], before[ids == 0]))
                self.assertEqual(
                    torch.equal(rgb, before), name == "studio" or material in ("rubber", "wood")
                )
        with self.assertRaisesRegex(ValueError, "Rough"):
            validate_environment([replace(body, roughness=0.2)], "sunset")
        with self.assertRaisesRegex(ValueError, "require"):
            validate_environment([replace(body, material="rubber")], "softbox")
        with self.assertRaisesRegex(ValueError, "Unknown"):
            validate_environment([body], "missing")

    def test_nearby_reflection_replaces_environment(self):
        n = torch.tensor([0.0, 0.0, 1.0])
        light = torch.tensor([0.0, 1.0, 0.0])
        base = torch.ones(3)
        reflected = torch.tensor([0.2, 0.4, 0.6])
        shade = EnvironmentResponse(None, "sunset").shade
        args = ("metal", None, None, n, n, light, base)
        self.assertFalse(torch.equal(shade(*args), reflected))
        torch.testing.assert_close(shade(*args, lambda direction: reflected), reflected)

    def test_transmission_footprints(self):
        x = torch.tensor([0.0, 1.0, 2.0, 40.0, 40.0, 41.0, 90.0, 92.0, 96.0])
        uv = torch.stack([x, x], -1)[None]
        mask = torch.ones_like(uv[..., 0], dtype=torch.bool)
        mask[:, 6] = False
        torch.testing.assert_close(
            differential(uv, mask, 1)[0, :, 0],
            torch.tensor([1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 4.0, 4.0]),
        )
        ground = Ground("oak", "cpu")
        world = torch.rand(12, 12, 3)
        valid = torch.zeros(12, 12, dtype=torch.bool)
        self.assertFalse(ground(world, tiled=True, valid=valid).any())
        valid[::2, ::2] = True
        sparse = ground(world, tiled=True, valid=valid)
        torch.testing.assert_close(
            sparse[valid], ground(world, tiled=True, valid=~torch.zeros_like(valid))[valid]
        )
        self.assertFalse(sparse[~valid].any())

    def test_floor_cache(self):
        ground = Ground("oak", "cpu")
        frames = [stage("occlusion", t) for t in (0, 0.5, 1)]
        options = dict(size=48, light=(-0.58, 0.79, 0.64), fast=True, shadows=True, ground=ground)
        outputs = render_sequence(model, frames, **options)
        for (camera, objects), cached in zip(frames, outputs, strict=True):
            expected = render(model, camera, objects, **options)
            for actual, reference in zip(cached, expected, strict=True):
                torch.testing.assert_close(actual, reference)
        glass = [Object(1, "sphere", (0, 1, 0), 1, RED, "glass")]
        rgb, ids, z = render(model, Camera(), glass, **options)
        grid, before, depth = render(model, Camera(), glass, **{**options, "ground": None})
        self.assertTrue(torch.equal(ids, before) and torch.equal(z, depth))
        self.assertTrue(torch.isfinite(rgb).all() and (rgb - grid)[ids == 1].abs().mean() > 0.001)
        with self.assertRaisesRegex(ValueError, "fitted solver"):
            render(model, Camera(), glass, **{**options, "fast": False})
        with self.assertRaisesRegex(ValueError, "Unknown floor"):
            Ground("missing", "cpu")

    def test_floor_rim(self):
        net = Ambient().eval()
        points = torch.tensor([[x, 0.0, 0.0] for x in (0.9999, 1.0, 1.0001, 1.005)])
        for shape in ("cube", "cone", "cylinder"):
            obj = Object(1, shape, (0, 1, 0), 1, (1, 1, 1))
            exact = dense(model, shape, points - torch.tensor(obj.center), 4096, 0.917)
            actual = obstruction(net, obj, points, model).flatten()
            torch.testing.assert_close(actual, exact, rtol=0, atol=0.02)

    def test_floor_occlusion(self):
        net = Ambient().eval()
        points = torch.tensor(
            [[0.0, 0.0, 0.0], [0.5, 0.0, 0.4], [2.0, 0.0, -0.25], [5.0, 0.0, 0.0]]
        )
        obj = Object(1, "sphere", (0.0, 1.01, 0.0), 1.0, RED)
        local = points - torch.tensor(obj.center)
        torch.testing.assert_close(
            obstruction(net, obj, points).flatten(),
            dense(model, "sphere", local, 8192),
            atol=0.003,
            rtol=0,
        )
        for shape in ("cube", "cone", "cylinder"):
            body = replace(obj, shape=shape)
            values = obstruction(net, body, points)
            self.assertTrue(((values >= 0) & (values <= 1)).all())
            self.assertAlmostEqual(float(values[-1].detach()), float(sphere(local)[-1]))
            torch.testing.assert_close(values, obstruction(net, body, points.flip(-1)))
            tall = replace(body, center=(0.0, 5.1, 0.0))
            torch.testing.assert_close(
                obstruction(net, tall, points).flatten(), sphere(points - torch.tensor(tall.center))
            )

    def test_fill_only(self):
        net = Ambient().eval()
        plan = parse("a red ball passes behind a blue cube")
        frames = list(timeline(plan))[::10]
        options = dict(fast=True, shadows=True, object_shadows=True)
        cached = render_sequence(model, frames, 64, plan.light, ambient=net, **options)
        for result, (cam, cast) in zip(cached, frames, strict=True):
            base, ids, z = render(model, cam, cast, 64, plan.light, **options)
            rgb, i, d = result
            self.assertTrue(torch.equal(ids, i) and torch.equal(z, d))
            self.assertTrue(torch.equal(base[ids != 0], rgb[ids != 0]))
            self.assertTrue((rgb <= base).all() and (rgb < base).any())
            torch.testing.assert_close(
                result, render(model, cam, cast, 64, plan.light, ambient=net, **options)
            )
        with self.assertRaisesRegex(ValueError, "opaque"):
            render(model, cam, [replace(cast[0], material="glass")], 64, ambient=net, **options)
        with self.assertRaisesRegex(ValueError, "studio"):
            render(model, cam, cast, 64, ambient=net)

    def test_tiled_lens(self):
        offsets = tuple(disk(0.16))[:4]
        cam = Lens(aperture_offset=offsets)
        cast = [self.mirror, self.ball]
        options = dict(fast=True, object_reflections=True)
        result = render(model, cam, cast, 64, **options)
        for i, point in enumerate(offsets):
            view = replace(cam, aperture_offset=point)
            expected = render(model, view, cast, 64, **options)
            row, col = divmod(i, 2)
            for a, b in zip(result, expected, strict=True):
                torch.testing.assert_close(a[row::2, col::2], b[row::2, col::2])
        with self.assertRaises(ValueError):
            validate_focus(parse("a red ball stands still"), None, None, True)

    def test_joint_disk(self):
        points = torch.tensor(list(disk(0.2, 20)))
        for j in range(5):
            sample = points.view(2, 5, 2, 2)[:, j]
            self.assertEqual(float(sample.sum(1).abs().max()), 0)
            self.assertAlmostEqual(float(sample[0, 0] @ sample[1, 0]), 0, places=7)
            self.assertAlmostEqual(float(sample.square().sum(-1).mean()), 0.02, places=6)

    def test_convergence(self):
        for camera in [Camera(), Camera((2.0, 2.3, 5.0), (0.0, 0.3, -1.0))]:
            eye, d = camera.rays((93, 51), "cpu")
            forward = torch.nn.functional.normalize(eye.new_tensor(camera.target) - eye, dim=0)
            start = Lens(camera.eye, camera.target, camera.fov, 4.0)
            torch.testing.assert_close(start.rays((93, 51), "cpu"), (eye, d), rtol=0, atol=0)
            disk_points = list(disk(0.18))
            self.assertEqual(len(disk_points), 16)
            self.assertTrue(all(x * x + y * y < 0.18**2 for x, y in disk_points))
            self.assertEqual(sum(x for x, _ in disk_points), 0.0)
            self.assertEqual(sum(y for _, y in disk_points), 0.0)
            for xy in disk_points:
                origin, ray = replace(start, aperture_offset=xy).rays((93, 51), "cpu")
                delta = origin - eye
                self.assertAlmostEqual(float(delta @ forward), 0, places=5)
                for depth in [2.0, 4.0, 7.0]:
                    central = eye + d * (depth / (d @ forward))[..., None]
                    hit = origin + ray * ((depth - delta @ forward) / (ray @ forward))[..., None]
                    # On the focal plane the disparity is zero. On either
                    # side it grows linearly in object space and flips sign.
                    torch.testing.assert_close(
                        hit, central + delta * (1 - depth / 4), atol=4e-6, rtol=1e-6
                    )

    def test_focus_order(self):
        plan = parse("a red ball stands behind a green cube")
        cam, objects = next(timeline(plan))
        a, b = [distance(cam, objects, k, 0.0) for k in ("first", "second")]
        self.assertGreater(a, b)
        self.assertAlmostEqual(distance(cam, objects, "first-to-second", 0.5), 2 / (1 / a + 1 / b))
        self.assertAlmostEqual(distance(cam, objects, "second-to-first", 1), a)
        for focus, r in [
            (None, 0.1),
            ("third", 0.1),
            ("first-to-third", 0.1),
            ("first", 0.0),
            ("first", float("nan")),
            ("first", 0.3),
        ]:
            with self.assertRaises(ValueError):
                validate_focus(plan, focus, r)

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
