"""Compare the accelerated primitive solver to the iterative field evaluation."""

from pathlib import Path
from dataclasses import replace
import sys
import unittest
import torch
from geometry import SHAPES
from camera import Camera, Object, intersect, render, refract, render_sequence
from surface import (
    fitted_hit,
    first_hit,
    valid_fit,
    soft_visibility,
    key_visibility,
    floor_visibility,
    disk_directions,
)
from learn import load_field


class RayChecks(unittest.TestCase):
    def test_joint_visibility(self):
        key = torch.tensor([0.0, 1.0, 0.0])
        directions = disk_directions(key)
        points = torch.tensor([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
        caster = Object(1, "sphere", (0.0, 1.0, 0.0), 0.35, (1.0, 1.0, 1.0))
        glass = replace(caster, material="glass")
        opaque = replace(caster, identity=2, center=(0.0, 2.0, 0.0))
        for objs, expected in [([], 1.0), ([glass], 0.76), ([opaque], 0.0), ([opaque, glass], 0.0)]:
            got = key_visibility(model, objs, points, directions)
            torch.testing.assert_close(got, torch.tensor([[expected], [1.0]]))
        for objs, expected in [
            ([glass], 0.76),
            ([caster, opaque], 0.32),
            ([glass, opaque], 0.32),
            ([opaque, glass], 0.32),
        ]:
            got = floor_visibility(model, objs, points, key)
            torch.testing.assert_close(got, torch.tensor([[expected], [1.0]]))

    def test_dynamic_shadow(self):
        cam = Camera((0.0, 1.0, 6.0), (0.0, 1.0, 0.0))
        receiver = Object(1, "cube", (0.0, 1.0, -1.0), 1.0, (1.0, 1.0, 1.0), "rubber")
        caster = Object(2, "sphere", (0.8, 1.4, 1.0), 0.3, (1.0, 0.0, 0.0))
        light = (0.8, 0.4, 1.0)
        opts = dict(size=97, light=light, fast=True, shadows=True)
        with self.assertRaisesRegex(ValueError, "studio"):
            render(model, cam, [receiver, caster], size=32, object_shadows=True)
        base, ids, depth = render(model, cam, [receiver, caster], **opts)
        alone = render(model, cam, [receiver], **opts)[0]
        opts["object_shadows"] = True
        shadow, ids2, depth2 = render(model, cam, [receiver, caster], **opts)
        self.assertEqual(ids[48, 48], 1)
        self.assertAlmostEqual(shadow[48, 48, 0].item(), 0.32, places=4)
        self.assertGreater((base - shadow)[48, 48, 0], 0.5)
        self.assertTrue(torch.equal(depth, depth2) and torch.equal(ids, ids2))
        unaffected = (ids == 0) & (base == alone).all(-1)
        self.assertTrue(unaffected.any())
        torch.testing.assert_close(base[unaffected], shadow[unaffected])
        torch.testing.assert_close(shadow, render(model, cam, [caster, receiver], **opts)[0])
        self.assertTrue(torch.equal(alone, render(model, cam, [receiver], **opts)[0]))
        moved = replace(caster, center=(-0.8, 1.4, 1.0))
        frames = [(cam, [receiver, b]) for b in [caster, moved, caster]]
        seq = list(render_sequence(model, frames, **opts))
        for (view, cast), state in zip(frames, seq, strict=True):
            torch.testing.assert_close(render(model, view, cast, **opts), state)
        self.assertGreater(seq[1][0][48, 48, 0], 0.8)

    def test_shadow_projection(self):
        x = torch.linspace(-3, 3, 601)
        points = torch.stack([x, torch.zeros_like(x), torch.zeros_like(x)], -1)
        ball = Object(1, "sphere", (0.0, 1.0, 0.0), 0.38, (1.0, 0.0, 0.0))
        for sign in [-1.0, 1.0]:
            key = torch.nn.functional.normalize(torch.tensor([0.7 * sign, 1.0, 0.0]), dim=0)
            shade = 1 - soft_visibility(model, ball, points, key).squeeze()
            # Projecting a sphere parallel to the light gives centre x = -h*Lx/Ly.
            self.assertAlmostEqual(float((shade * x).sum() / shade.sum()), -0.7 * sign, delta=0.025)
            self.assertGreater(shade.max(), 0.6)
            self.assertGreater(((shade > 0.1) & (shade < 0.6)).sum(), 8)

    def test_snell(self):
        incident = torch.tensor([0.5, 0.0, -(3**0.5) / 2])
        n = torch.tensor([0.0, 0.0, 1.0])
        ray, ok = refract(incident, n, 1 / 1.5)
        self.assertTrue(ok)
        self.assertAlmostEqual(float(ray[0]), 1 / 3, places=5)
        outgoing, ok = refract(ray, n, 1.5)
        self.assertTrue(ok)
        torch.testing.assert_close(outgoing, incident)
        _, ok = refract(torch.tensor([0.8, 0.0, -0.6]), n, 1.5)
        self.assertFalse(ok)

    def test_transmission(self):
        cam = Camera((0.0, 1.0, 6.0), (0.0, 1.0, 0.0))
        pane = Object(2, "cube", (0.0, 1.0, 1.0), 0.5, (1.0, 1.0, 1.0), "glass")
        ball = Object(1, "sphere", (0.0, 1.0, -1.0), 0.36, (1.0, 0.0, 0.0))
        a, ids, _ = render(model, cam, [pane, ball], 65, fast=True, shadows=True)
        b, _, _ = render(model, cam, [ball, pane], 65, fast=True, shadows=True)
        clear, _, _ = render(model, cam, [pane], 65, fast=True, shadows=True)
        torch.testing.assert_close(a, b)
        self.assertTrue(torch.isfinite(a).all())
        self.assertEqual(ids[32, 32], 2)
        self.assertGreater(a[32, 32, 0] - clear[32, 32, 0], 0.35)

    def test_caps_and_parallel_misses(self):
        origins = torch.tensor(
            [[0.0, 3.0, 0.0], [2.0, 3.0, 0.0], [0.0, -3.0, 0.0], [0.2, -3.0, 0.2]]
        )
        d = torch.tensor([[0.0, -1.0, 0.0], [0.0, -1.0, 0.0], [0.0, 1.0, 0.0], [0.0, 1.0, 0.0]])
        for shape in SHAPES:
            t = first_hit(model, shape, origins, d)
            self.assertTrue(torch.isinf(t[1]))
            self.assertAlmostEqual(t[0].item(), 2.0, delta=0.005)
            self.assertAlmostEqual(t[2].item(), 2.0, delta=0.005)
            self.assertTrue(torch.isfinite(t[3]))
        self.assertTrue(torch.isinf(first_hit(model, "cube", origins, -d)).all())

    def test_poses(self):
        g = torch.Generator().manual_seed(63317)
        for i, shape in enumerate(SHAPES):
            for _ in range(8):
                dx, yaw, pitch, size = torch.rand(4, generator=g).tolist()
                obj = Object(
                    1,
                    shape,
                    (dx - 0.5, 1.0, 0.0),
                    0.45 + 0.38 * size,
                    (1, 1, 1),
                    yaw=yaw * 5,
                    pitch=pitch * 2 - 1,
                )
                eye, d = Camera((2.0, 1.8, 4.5), (0.0, 1.0, 0.0)).rays(64, "cpu")
                a, z, _, n = intersect(model, obj, eye, d)
                b, w, p, r = fitted_hit(model, obj, eye, d)
                self.assertLessEqual((a ^ b).sum().item(), 2)
                self.assertLess(model(p[b])[:, i].abs().max().item(), 0.0001)
                self.assertLess((z - w)[a & b].abs().max().item(), 0.0002)
                self.assertLess((n - r)[a & b].abs().mean().item(), 0.01)
                self.assertTrue((r[b] * d[b]).sum(-1).max() <= 0.0001)

    def test_linear_cone_ray(self):
        # Ray on a parallel to a cone generator.
        slope = model.scale[8] / model.scale[6]
        d = torch.nn.functional.normalize(torch.tensor([-slope, -1.0, 0.0]), dim=0)
        origin = torch.tensor([1.0, 1.0, 0.0])
        t = first_hit(model, "cone", origin, d)
        self.assertTrue(torch.isfinite(t))
        self.assertLess(model(origin + t * d)[3].abs().item(), 0.00001)


if __name__ == "__main__":
    torch.set_num_threads(4)
    model = load_field(Path(sys.argv.pop(1)), "cpu")
    valid_fit(model)
    with torch.inference_mode():
        unittest.main()
