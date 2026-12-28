"""CPU checks for rough studio lighting and resumable training."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import torch

from direct import export, parse, metal_finishes
from materials import shader
from reflection import MetalResponse, evaluate, fit, load_reflection

weights = None


class ReflectionChecks(unittest.TestCase):
    def test_named(self):
        plan = parse(
            "a large polished blue metal sphere passes behind a satin red metallic cube and a rough green metal cone"
        )
        self.assertEqual([o.roughness for o in plan.objects], [0.08, 0.21, 0.42])
        with self.assertRaisesRegex(ValueError, "reflection"):
            metal_finishes(plan.objects, None, None, None)
        with self.assertRaisesRegex(ValueError, "global"):
            metal_finishes(plan.objects, object(), 0.11, None)
        for text in (
            "large polished green glass ball",
            "satin red sphere",
            "satin rough red metal cube",
        ):
            with self.assertRaises(ValueError):
                parse(text + " stands still")

    def test_untouched_metal(self):
        plan = parse("a rough yellow metal sphere collides with a red metal sphere")
        mapped = metal_finishes(plan.objects, object(), None, None)
        self.assertEqual(mapped[1].roughness, 0.42)
        self.assertIsNone(mapped[2])

    def test_domain(self):
        for invalid in (None, 0.034, 0.451, float("nan")):
            with self.assertRaises(ValueError):
                MetalResponse(object(), invalid)
        with self.assertRaisesRegex(ValueError, "reflection"):
            export(None, "red metal ball moves left", None, roughness=0.2)
        with self.assertRaisesRegex(ValueError, "metal"):
            export(None, "red glass ball moves left", None, reflection=object(), roughness=0.2)

    def test_fallback(self):
        up = torch.tensor([0.0, 1.0, 0.0])
        args = ("plastic", None, None, up, up, up, up)
        self.assertTrue(torch.equal(MetalResponse(None, 0.1).shade(*args), shader(*args)))

    def test_reference(self):
        if weights is None:
            self.skipTest("Supply reflection.pt")
        metrics = evaluate(
            load_reflection(weights, "cpu"), "cpu", seed=75299, count=4096, samples=1024
        )
        self.assertLess(metrics["mae"], 0.003)
        self.assertLess(metrics["p99"], 0.014)

    @patch("reflection.INTERVAL", 1)
    @patch("reflection.evaluate", return_value={})
    def test_resume(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "full", Path(tmp) / "resume"
            with (
                patch("reflection.print", side_effect=InterruptedError),
                self.assertRaises(InterruptedError),
            ):
                fit(b, steps=3, device="cpu")
            with self.assertRaises(ValueError):
                fit(b, steps=3, device="cpu", mode="basic", resume=True)
            with patch("reflection.print"):
                fit(a, steps=3, device="cpu")
                fit(b, steps=3, device="cpu", resume=True)
            saved = load_reflection(b / "reflection.pt", "cpu").state_dict()
            for key, value in load_reflection(a / "reflection.pt", "cpu").state_dict().items():
                self.assertTrue(torch.equal(value, saved[key]))


if __name__ == "__main__":
    torch.set_num_threads(4)
    weights = Path(sys.argv.pop(1))
    unittest.main()
