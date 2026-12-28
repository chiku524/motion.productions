"""Measure colour centroids in the encoded demo, independent of the rendering code."""

from pathlib import Path
import sys
import json
import imageio.v2 as io
import numpy as np


def verify(out):
    frames = np.array(io.mimread(out / "motion.mp4"))
    if frames.shape != (32, 512, 512, 3):
        raise ValueError(frames.shape)
    tracks = json.loads((out / "tracks.json").read_text())
    errors = []
    for j, shot in enumerate(tracks):
        y, x = divmod(j, 2)
        for i, row in enumerate(shot):
            tile = frames[i, 256 * y : 256 * y + 256, 256 * x : 256 * x + 256].astype(float)
            r, g, b = tile.transpose(2, 0, 1)
            for k, body in enumerate(row):
                mask = (r - b > 48) if k == 0 else ((g - r > 46) & (b - r > 55))
                if mask.sum() < 300 or mask[[0, -1]].any() or mask[:, [0, -1]].any():
                    raise AssertionError((j, i, k, "missing body"))
                measured = np.argwhere(mask).mean(0) + 0.5
                expected = np.array([3.55 - body["y"], 2 + body["x"]]) * 64
                errors.append(np.linalg.norm(measured - expected))
    print("observations", len(errors), "mean px", np.mean(errors), "max px", np.max(errors))
    if max(errors) > 3:
        raise AssertionError("Rendered motion deviated from plan")
    io.imwrite(out / "review_motion.png", np.hstack(frames[[0, 13, 22, 31]])[::2, ::2])


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
