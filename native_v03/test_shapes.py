"""Checkpoint and inference checks independent of external renderer weights."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import torch
import shape_net as sn


class ShapeTests(unittest.TestCase):
    def test_rgb(self):
        for cls in (sn.Shapes, sn.Pilot):
            net = cls().eval()
            rgb = np.zeros((2, 64, 112, 3), dtype=np.uint8)
            y = sn.classify(net, rgb)
            self.assertEqual(y.shape, rgb.shape[:3])
            self.assertTrue((y < len(sn.CLASSES)).all())
            np.testing.assert_array_equal(y[0], y[1])
            with self.assertRaises(ValueError):
                sn.classify(net, rgb.astype(float))

    def test_resume(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for tag in ("geometry", "texture", "reflection", "response"):
                path = root / sn.MODELS[tag][0]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"test fixture")
            generator = torch.Generator().manual_seed(433)
            dataset = (
                torch.rand(10, 3, 16, 16, generator=generator),
                torch.randint(5, (10, 16, 16), generator=generator),
            )
            for pilot in (False, True):
                path = root / str(pilot)
                with patch.object(sn, "data", return_value=dataset):
                    sn.train(root, path, 2, "cpu", False, pilot)
                    # Intercept an interrupted second run at its first checkpoint.
                    net = sn.load_shapes(path / "shapes.pt", "cpu")
                    saved = torch.load(path / "latest.pt", map_location="cpu", weights_only=True)
                    self.assertEqual(saved["step"], 2)
                    with self.assertRaisesRegex(ValueError, "Resume"):
                        sn.train(root, path, 2, "cpu", True, not pilot)
                    other = root / ("partial" + str(pilot))
                    publish = sn.publish

                    def interrupt(tmp, dest):
                        publish(tmp, dest)
                        raise InterruptedError

                    with patch.object(sn, "publish", interrupt), patch.object(sn, "INTERVAL", 1):
                        with self.assertRaises(InterruptedError):
                            sn.train(root, other, 2, "cpu", False, pilot)
                    sn.train(root, other, 2, "cpu", True, pilot)
                    reloaded = sn.load_shapes(other / "shapes.pt", "cpu")
                    for k, v in net.state_dict().items():
                        self.assertTrue(torch.equal(v, reloaded.state_dict()[k]))


if __name__ == "__main__":
    torch.set_num_threads(2)
    unittest.main()
