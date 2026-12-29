"""Re-score the same checkpoints with only the small-mask filter disabled."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from measure import metrics, summary
from resolve_ids import predict, frozen, restore
from suite import SIZES


def run(root, prior, out, device):
    models = frozen(root, prior, device)
    net = restore(out / "fit/motion-2000.pt", device)
    rows = []
    for size in SIZES:
        result = json.loads((out / "final" / f"held-{size}.json").read_text())
        for i, row in enumerate(result["rows"]):
            p = out / "held" / size / str(i)
            boxes = json.loads((p / "scene.json").read_text())["boxes"]
            raw = predict(
                models, net, np.stack(io.mimread(p / "take.mp4")), boxes, filter_small=False
            )
            with np.load(out / "final" / f"held-{size}-{i}.npz") as saved:
                assert np.all((saved["v06"] == 0) | (saved["v06"] == raw))
            with np.load(p / "target.npz") as d:
                row["scores"]["unfiltered"] = metrics(d["ids"], raw, row["spec"]["cut"])
            rows.append(row)
        print(size, flush=True)
    totals = summary(rows)
    (out / "ablation.json").write_text(json.dumps(dict(summary=totals, rows=rows), indent=2))
    print(totals)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("root", "prior", "out"):
        p.add_argument(key, type=Path)
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
