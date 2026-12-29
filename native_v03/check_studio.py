"""CPU checks. Supply a trained piecewise geometry.pt from the local experiment."""

from pathlib import Path
import sys
import unittest
import torch
from geometry import SHAPES, rotation
from learn import load_field
from materials import FINISHES, shader, render_row
from validate import learned_view


class StudioChecks(unittest.TestCase):
    def test_projection_and_normals(self):
        for j, name in enumerate(SHAPES):
            with self.subTest(name=name):
                mask, z, n = learned_view(model, j, 0, 0, 65, "cpu")
                self.assertAlmostEqual(z[32, 32].item(), 3.5 if name == "cone" else 3, delta=0.005)
                self.assertGreater(n[32, 32, 2], 0.35)
                self.assertFalse(mask[0, 0])
                self.assertTrue(torch.isfinite(n).all())
                self.assertTrue(
                    torch.allclose(n[mask].norm(dim=-1), torch.ones_like(z[mask]), atol=0.0001)
                )

    def test_corner(self):
        mask, _, _ = learned_view(model, 1, 0, 0, 65, "cpu")
        self.assertTrue(mask[16, 16])
        self.assertFalse(mask[14, 14])
        self.assertTrue(torch.equal(mask, mask.flip(0)))

    def test_materials(self):
        # Hold geometry fixed and vary light at previously unused poses.
        for j in range(4):
            a, b = [render_row(model, j, 0.63, -0.29, i, 64, "cpu") for i in (-1.21, 1.21)]
            self.assertTrue(torch.isfinite(a).all() and torch.isfinite(b).all())
            tiles = a.chunk(len(FINISHES), dim=1)
            for k, tile in enumerate(tiles):
                for other in tiles[:k]:
                    self.assertGreater((tile - other).abs().max().item(), 0.008)
            self.assertGreater((a[:, :64] - b[:, :64]).abs().max().item(), 0.15)

    def test_texture_is_attached(self):
        local = torch.tensor([[0.2, 0.6, 0.85]])
        n = torch.tensor([[0.0, 0.0, 1.0]])

        def wood(angle):
            r = rotation(angle, 0.2, "cpu")
            return shader("wood", local @ r, local, n @ r, n @ r, n @ r, n)

        torch.testing.assert_close(wood(0.0), wood(0.7), atol=1e-5, rtol=0)

    def test_reflection_and_transmission(self):
        n = torch.tensor([[0.0, 0.0, 1.0]])
        tilted = torch.tensor([[0.6, 0.0, 0.8]])
        p = torch.zeros(64, 3)
        p[:, 0] = torch.linspace(-1, 1, 64)

        def render(name, eye):
            return shader(name, p, p, n.expand_as(p), eye, n, torch.ones(3))

        self.assertTrue(torch.equal(render("metal", n)[0], render("metal", n)[1]))
        glass = render("glass", tilted)
        self.assertGreater((glass[:, 0].max() - glass[:, 0].min()).item(), 0.01)
        self.assertGreater(render("plastic", n).mean(), render("rubber", n).mean())


if __name__ == "__main__":
    torch.set_num_threads(4)
    model = load_field(Path(sys.argv.pop(1)), "cpu")
    with torch.inference_mode():
        unittest.main()
