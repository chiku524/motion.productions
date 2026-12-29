"""Fixed-camera timing controls compared with moving or edited shots."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS
from inspect_timing import fit, inspect, read
from shape_net import classify, load_shapes
from take import take

CASES = (
    ("A yellow ball moves right with a smooth start and stop", "truck left"),
    (
        "A red cone moves left with a smooth start and stop under light moving from left to right",
        "truck right",
    ),
    ("A white metal ball rolls left on a stone floor with sunset reflections", "pan right"),
    ("A teal wooden cube moves left pausing from frame 12 to 19 on a slate floor", "dolly out"),
    ("A green cylinder moves right on an oak floor", "tracking"),
    ("A small orange plastic sphere rolls right", "fixed camera then cut to a three-quarter right"),
)


def run(root, out, res, device):
    model = load_shapes(root / "semantic-mixed/shapes.pt", device)
    dst = out / res
    dst.mkdir(parents=True)
    rows = []
    samples = []
    step = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
    for i, (travel, camera) in enumerate(CASES):
        pair = []
        for j, mode in enumerate(("fixed", camera)):
            prompt = f"{travel} with a {mode} camera"
            if "cut" in mode:
                prompt += " at frame 32"
            path = dst / f"{i}-{j}"
            take(prompt, path, weights=root, device=device, resolution=res)
            frames = read(path / "take.mp4")
            before = fit(classify(model, frames) > 0)
            result = inspect(model, frames)
            rows.append(dict(prompt=prompt, fixed=j == 0, before=before, **result))
            pair.append(frames[-1, ::step, ::step])
        samples.append(np.hstack(pair))
    io.imwrite(dst / "samples.png", np.vstack(samples))
    (dst / "metrics.json").write_text(json.dumps(rows, indent=2))
    for fixed in (True, False):
        subset = [r for r in rows if r["fixed"] == fixed]
        print(
            res,
            fixed,
            [sum(r[k] is not None for r in subset) for k in ("before", "timing")],
            [round(r["floor_stability"], 3) for r in subset],
            flush=True,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        run(args.root, args.out, res, args.device)
