"""Checkpoint and inference checks independent of external renderer weights."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import torch
import shape_net as sn


class ShapeTests(unittest.TestCase):
    def test_joint(self):
        with TemporaryDirectory() as folder, torch.inference_mode():
            paths = []
            first, second = sn.Shapes().eval(), sn.Shapes().eval()
            for i, net in enumerate((first, second, sn.Pilot())):
                path = Path(folder) / f"{i}.pt"
                torch.save(dict(model=net.state_dict(), classes=sn.CLASSES), path)
                paths.append(path)
            combined = sn.load_shapes(paths[0], "cpu", second_classifier=paths[1])
            x = torch.rand(3, 3, 48, 64)
            silhouette = first.mask(x).sigmoid()
            expected = (first.classifier(silhouette) + second.classifier(silhouette)) / 2
            torch.testing.assert_close(combined.classifier(silhouette), expected)
            torch.testing.assert_close(combined(x)[:, :1], first(x)[:, :1], rtol=0, atol=0)
            single = sn.load_shapes(paths[0], "cpu", second_classifier=paths[0])
            torch.testing.assert_close(single(x), first(x))
            for a, b in ((0, 2), (2, 1)):
                with self.assertRaisesRegex(ValueError, "two-stage"):
                    sn.load_shapes(paths[a], "cpu", second_classifier=paths[b])

    def test_temporal_cut(self):
        model = sn.Shapes().eval()
        video = np.random.default_rng(120).integers(0, 256, (16, 48, 64, 3), dtype=np.uint8)
        baseline = sn.classify(model, video)
        joined = sn.classify(model, video, temporal=True, cuts=[9])
        separate = np.concatenate(
            [sn.classify(model, part, temporal=True) for part in np.split(video, 2)]
        )
        np.testing.assert_array_equal(joined, separate)
        np.testing.assert_array_equal(joined == 0, baseline == 0)
        long_vote = sn.classify(model, video, temporal=True, cuts=[9], extended=True)
        separate_long = np.concatenate(
            [sn.classify(model, part, temporal=True, extended=True) for part in np.split(video, 2)]
        )
        np.testing.assert_array_equal(long_vote, separate_long)
        np.testing.assert_array_equal(long_vote == 0, baseline == 0)
        scaled = sn.classify(model, video, temporal=True, cuts=[9], multiscale=True)
        independent = np.concatenate(
            [
                sn.classify(model, part, temporal=True, multiscale=True)
                for part in np.split(video, 2)
            ]
        )
        np.testing.assert_array_equal(scaled, independent)
        np.testing.assert_array_equal(scaled == 0, baseline == 0)
        with self.assertRaisesRegex(ValueError, "temporal"):
            sn.classify(model, video, multiscale=True)
        for cuts in ([0], [1], [17]):
            with self.assertRaises(ValueError):
                sn.classify(model, video, temporal=True, cuts=cuts)
        with self.assertRaises(ValueError):
            sn.classify(model, video, cuts=[9])

    def test_temporal_vote(self):
        # A single inconsistent classification can be corrected. A large
        # colour change should prevent neighbouring pixels overriding it.
        x = torch.zeros(7, 3, 1, 1)
        logits = torch.zeros(7, 5, 1, 1)
        logits[:, 1] = 10
        logits[3, 2] = 20
        self.assertEqual(int(sn.pool(logits, x)[3].argmax()), 0)
        x[3] = 1
        self.assertEqual(int(sn.pool(logits, x)[3].argmax()), 1)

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
            sky = root / sn.SKY_WEIGHTS
            sky.parent.mkdir(parents=True, exist_ok=True)
            sky.write_bytes(b"sky fixture")
            for pilot, mixed in ((False, False), (True, False), (False, True)):
                tag = f"{pilot}-{mixed}"
                path = root / tag
                with patch.object(sn, "data", return_value=dataset):
                    sn.train(root, path, 2, "cpu", False, pilot, mixed)
                    # Intercept an interrupted second run at its first checkpoint.
                    net = sn.load_shapes(path / "shapes.pt", "cpu")
                    saved = torch.load(path / "latest.pt", map_location="cpu", weights_only=True)
                    self.assertEqual(saved["step"], 2)
                    with self.assertRaisesRegex(ValueError, "Resume"):
                        sn.train(root, path, 2, "cpu", True, not pilot)
                    with self.assertRaisesRegex(ValueError, "Resume"):
                        sn.train(root, path, 2, "cpu", True, False, not mixed)
                    other = root / ("partial" + tag)
                    publish = sn.publish

                    def interrupt(tmp, dest):
                        publish(tmp, dest)
                        raise InterruptedError

                    with patch.object(sn, "publish", interrupt), patch.object(sn, "INTERVAL", 1):
                        with self.assertRaises(InterruptedError):
                            sn.train(root, other, 2, "cpu", False, pilot, mixed)
                    sn.train(root, other, 2, "cpu", True, pilot, mixed)
                    reloaded = sn.load_shapes(other / "shapes.pt", "cpu")
                    for k, v in net.state_dict().items():
                        self.assertTrue(torch.equal(v, reloaded.state_dict()[k]))


if __name__ == "__main__":
    torch.set_num_threads(2)
    unittest.main()
