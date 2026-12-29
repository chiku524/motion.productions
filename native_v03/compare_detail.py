"""Compare two smaller native renders with the 832x480 render at matched rays."""

import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path

import imageio.v2 as io
import numpy as np

from motion_vectors import sample
from showcase import SCENES


def interior(ids):
    # Only compare samples at least one complete pixel from the silhouette.
    ok = ids > 0
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            ok &= ids == np.roll(ids, (i, j), axis=(0, 1))
    ok[[0, -1]] = False
    ok[:, [0, -1]] = False
    return ok


def match(xy, shape, cam, reference):
    if any(cam[k] != reference[k] for k in ("eye", "target")):
        raise ValueError("Cannot align different viewpoints")
    h, w = shape
    scale = (
        h
        / 480
        * math.tan(math.radians(reference["fov"]) / 2)
        / math.tan(math.radians(cam["fov"]) / 2)
    )
    return (xy - [415.5, 239.5]) * scale + [(w - 1) / 2, (h - 1) / 2]


def compare(root, index):
    folders = [root / res / str(index) for res in ("256x256", "512x288", "832x480")]
    meta = [json.loads((p / "take.json").read_text()) for p in folders]
    if any(r["prompt"] != SCENES[index][1] or len(r["frames"]) != 32 for r in meta):
        raise ValueError("Expected matched 32-frame showcase takes")
    rows = [r["frames"] for r in meta]
    ids = []
    for p in folders:
        with np.load(p / "take.npz") as data:
            ids.append(data["instance_id"])
    total = 0
    common = 0
    errors = np.zeros(2)
    with ExitStack() as stack:
        readers = [stack.enter_context(io.get_reader(p / "take.mp4")) for p in folders]
        if any(r.count_frames() != 32 for r in readers):
            raise ValueError("Unexpected video duration")
        for k, rgb in enumerate(zip(*readers, strict=True)):
            y, x = np.nonzero(interior(ids[-1][k]))
            xy = np.column_stack([x, y])
            keep = np.ones(len(x), bool)
            total += len(x)
            locations = []
            for j in (0, 1):
                labels = ids[j][k]
                uv = match(xy, labels.shape, rows[j][k]["camera"], rows[-1][k]["camera"])
                u, v = np.rint(uv).astype(int).T
                u = u.clip(0, labels.shape[1] - 1)
                v = v.clip(0, labels.shape[0] - 1)
                keep &= interior(labels)[v, u] & (labels[v, u] == ids[-1][k, y, x])
                locations.append(uv)
            common += int(keep.sum())
            for j in (0, 1):
                errors[j] += np.abs(
                    sample(rgb[j], locations[j][keep]) - rgb[-1][y[keep], x[keep]]
                ).sum()
    if not common:
        raise ValueError("No shared foreground")
    return dict(
        interior=total,
        common=common,
        square=errors[0] / (3 * common),
        wide=errors[1] / (3 * common),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    scores = {}
    for i, (name, _, _) in enumerate(SCENES):
        scores[name] = compare(args.root, i)
        print(name, scores[name], flush=True)
    with args.out.open("x") as f:
        json.dump(scores, f, indent=2)
