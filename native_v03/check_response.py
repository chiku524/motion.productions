"""CPU regression checks for optional opaque shading, including an independent sample."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import torch
from appearance import OPAQUE, load_response, sample, reference, Response, targets, train
from materials import shader
from tempfile import TemporaryDirectory
from camera import Camera, Object, render
from learn import load_field


class ResponseTests(unittest.TestCase):
    def test_components(self):
        n, e, light, b = sample(4096, torch.Generator().manual_seed(87311))
        a, v, c, d = targets(n, e, light).split(1, -1)
        env = 3 * b.roll(1, 0)
        expected = torch.stack(
            [shader(m, None, None, n, e, light, b, lambda r: env) for m in OPAQUE], -2
        )
        torch.testing.assert_close(
            a + v * b[:, None] + (c + d * b[:, None]) * env[:, None], expected
        )

    @torch.inference_mode(False)
    @patch("appearance.CHECKPOINT_INTERVAL", 1)
    def test_resume(self):
        for objective in ("components", "lobes"):
            with self.subTest(objective=objective):
                self.resume_fit(objective)

    def resume_fit(self, objective):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "response"
            control = Path(folder) / "control"
            with (
                patch("appearance.print", side_effect=InterruptedError),
                self.assertRaises(InterruptedError),
            ):
                train(path, "cpu", 3, False, objective, 902)
            with self.assertRaisesRegex(ValueError, "objective"):
                train(path, "cpu", 3, True, "rgb", 902)
            with self.assertRaisesRegex(ValueError, "seed"):
                train(path, "cpu", 3, True, objective, 903)
            with patch("appearance.print"):
                train(control, "cpu", 3, False, objective, 902)
                train(path, "cpu", 3, True, objective, 902)
            before = load_response(control / "response.pt", "cpu")
            after = load_response(path / "response.pt", "cpu")
            for a, b in zip(before.parameters(), after.parameters(), strict=True):
                self.assertTrue(torch.equal(a, b))

    def test_accuracy(self):
        inputs = sample(16384, torch.Generator().manual_seed(127856))
        target = reference(*inputs)
        err = (response(*inputs) - target).abs()
        torch.manual_seed(631)
        before = (Response()(*inputs) - target).abs()
        for j in range(len(OPAQUE)):
            self.assertLess(err[:, j].mean().item(), 0.003)
            self.assertLess(err[:, j].mean().item(), before[:, j].mean().item() / 50)
            self.assertLess(err[:, j].quantile(0.99).item(), 0.012)

    def test_highlight(self):
        eye = torch.tensor([0.0, 0.0, 1.0])
        side = torch.tensor([1.0, 0.0, 0.0])
        black = torch.zeros(3)
        direct = response(eye, eye, eye, black)
        grazing = response(eye, eye, side, black)
        self.assertGreater((direct[1] - grazing[1]).mean().item(), 0.65)
        self.assertGreater((direct[1] - direct[0]).mean().item(), 0.6)

    def test_fallback(self):
        for finish in ("glass", "wood", "plastic", "metal", "rubber"):
            obj = Object(1, "sphere", (0, 0.55, 0), 0.55, (0.2, 0.6, 0.8), finish)
            a, ids, z = render(geometry, Camera(), [obj], size=64)
            b, pred, w = render(geometry, Camera(), [obj], size=64, response=response)
            self.assertTrue(torch.equal(ids, pred) and torch.equal(z, w))
            if finish not in OPAQUE:
                self.assertTrue(torch.equal(a, b))
            else:
                err = (a - b)[ids > 0].abs().mean().item()
                self.assertGreater(err, 0.0)
                self.assertLess(err, 0.005)


if __name__ == "__main__":
    torch.set_num_threads(4)
    geometry = load_field(Path(sys.argv.pop(1)), "cpu")
    response = load_response(Path(sys.argv.pop(1)), "cpu")
    with torch.inference_mode():
        unittest.main()
