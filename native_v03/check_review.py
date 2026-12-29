"""Review controls and unblinding regression tests using fixture scores."""

import base64
from io import BytesIO
import random
import unittest

import numpy as np
from PIL import Image

from blind_review import arrange, encode, score


class ReviewChecks(unittest.TestCase):
    def setUp(self):
        rows = [
            dict(
                prompt=str(i),
                candidates={"a": dict(attempt_seconds=[1, 2]), "b": dict(attempt_seconds=[4])},
            )
            for i in range(6)
        ]
        self.key = dict(id="test", rows=list(arrange(rows, random.Random(7))))
        self.sheet = dict(id="test", scores=[[[1, 2, 3], [5, 4, 3]] for _ in rows])

    def test_balanced(self):
        self.assertEqual(sum(r["order"][0] == "a" for r in self.key["rows"]), 3)
        result = score(self.key, self.sheet)
        self.assertEqual(result["a"]["seconds_per_clip"], 3)
        self.assertEqual(result["a"]["retries"], 6)
        self.assertEqual(result["b"]["retries"], 0)
        self.assertEqual(result["a"]["means"]["Prompt fidelity"], 3)
        for row, shot in zip(self.key["rows"], result["a"]["shots"], strict=True):
            self.assertEqual(shot["scores"]["Prompt fidelity"], 1 if row["order"][0] == "a" else 5)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            score(self.key, dict(self.sheet, id="other"))
        for v in [True, 0, 6, None, 3.5]:
            self.sheet["scores"][0][1][1] = v
            with self.assertRaises(ValueError):
                score(self.key, self.sheet)
        with self.assertRaises(ValueError):
            score(self.key, dict(self.sheet, scores=[]))
        rows = self.key["rows"]
        rows[0]["candidates"]["a"]["attempt_seconds"] = [-1]
        with self.assertRaises(ValueError):
            list(arrange(rows, random.Random(7)))

    def test_no_transcode_error(self):
        frame = np.arange(8 * 12 * 3, dtype=np.uint8).reshape(8, 12, 3)
        restored = Image.open(BytesIO(base64.b64decode(encode(frame))))
        np.testing.assert_array_equal(frame, np.asarray(restored))


if __name__ == "__main__":
    unittest.main()
