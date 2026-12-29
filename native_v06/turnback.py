"""Negative control made by replaying the approach without crossing."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from measure import metrics, summary
from resolve_ids import predict, restore, frozen
from identify import match


def run(root, prior, out, device):
    models = frozen(root, prior, device)
    net = restore(out / "fit/motion-2000.pt", device)
    rows = []
    # Reversals with no camera cut. Finish back on the initial side.
    order = list(range(9)) + list(range(7, 0, -1)) + list(range(8)) + list(range(7, -1, -1))
    for i in range(16):
        folder = out / "held/512x288" / str(i)
        spec = json.loads((folder / "scene.json").read_text())
        video = np.stack(io.mimread(folder / "take.mp4"))[order]
        with np.load(folder / "target.npz") as d:
            truth = d["ids"][order]
        baseline = match(*models, video, spec["boxes"])
        current = predict(models, net, video, spec["boxes"])
        rows.append(
            dict(
                seed=spec["seed"],
                scores=dict(v05=metrics(truth, baseline, None), v06=metrics(truth, current, None)),
            )
        )
    totals = summary(rows)
    print(totals)
    (out / "control.json").write_text(json.dumps(dict(summary=totals, rows=rows), indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("root", "prior", "out"):
        p.add_argument(key, type=Path)
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
