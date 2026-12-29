"""Local inventory checks using disposable synthetic stand-ins."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import imageio.v2 as io
import numpy as np

from footage import digest, inventory


class IntakeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.path = root / "manifest.json"
        evidence = root / "test.txt"
        evidence.write_text("Synthetic test fixture only")
        cls.rows = []
        for i, split in enumerate(("train", "validation", "test")):
            clip = root / f"{i}.mp4"
            with io.get_writer(clip, fps=16) as writer:
                for frame in range(32):
                    writer.append_data(np.full((16, 16, 3), i * 60 + frame, np.uint8))
            cls.rows.append(
                dict(
                    clip=clip.name,
                    clip_sha256=digest(clip),
                    shoot=f"shoot{i}",
                    split=split,
                    source="fixture",
                    owner="fixture",
                    reviewer="fixture",
                    training_approved=True,
                    evidence=evidence.name,
                    evidence_sha256=digest(evidence),
                )
            )

    def run_check(self, **changes):
        self.path.write_text(json.dumps([self.rows[0] | changes, *self.rows[1:]]))
        return inventory(self.path)

    def test_valid(self):
        self.assertEqual(self.run_check()["train"][0]["frames"], 32)

    def test_reject(self):
        for change in (
            dict(training_approved="true"),
            dict(source=" "),
            dict(evidence_sha256="0" * 64),
            dict(clip_sha256="0" * 64),
            dict(clip="../other.mp4"),
            dict(shoot=" SHOOT1 "),
            dict(split="test"),
            dict(clip="1.mp4", clip_sha256=self.rows[1]["clip_sha256"]),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.run_check(**change)
