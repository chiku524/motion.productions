"""Score v0.5 varied and v0.6 on identical decoded frames and first-frame boxes."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from resolve_ids import predict, frozen, restore
from benchmark import score, summary
from identify import match
from suite import cases as previous, SIZES
from held import cases
from return_metrics import events


def metrics(ids, pred, cut):
    row = score(ids, pred, cut)
    row.update(gaps=0, returns=0, missed=0)
    minimum = round(24 * (ids.shape[1] / 256) ** 2)
    for k in (1, 2):
        true = ids == k
        mask = pred == k
        count = true.sum((1, 2))
        area = mask.sum((1, 2))
        row["missed"] += int(((area[1:] < minimum) & (count[1:] >= minimum)).sum())
        for _, _, after in events(count, minimum):
            pixels = (mask[after] & true[after]).sum((1, 2))
            union = (mask[after] | true[after]).sum((1, 2))
            row["gaps"] += 1
            row["returns"] += int((pixels / union >= 0.5).any())
    return row


def evaluate(root, prior, weights, folder, out, suite, device):
    models = frozen(root, prior, device)
    net = restore(weights, device)
    out.mkdir(parents=True)
    for group in suite:
        specs = {
            "blind": previous(blind=True),
            "challenge": previous(),
            "reverse": previous(reverse=True),
            "held": cases(),
        }[group]
        specs = list(specs)
        for size in SIZES if group in ("challenge", "held") else ("512x288",):
            rows = []
            for i, expected in enumerate(specs):
                path = folder / group / size / str(i)
                meta = json.loads((path / "scene.json").read_text())
                boxes = meta.pop("boxes")
                if meta != expected:
                    raise ValueError("Scene mismatch")
                video = np.stack(io.mimread(path / "take.mp4"))
                a = match(*models, video, boxes)
                b = predict(models, net, video, boxes)
                with np.load(path / "target.npz") as data:
                    ids = data["ids"]
                scores = {
                    name: metrics(ids, pred, meta["cut"]) for name, pred in (("v05", a), ("v06", b))
                }
                rows.append(dict(spec=meta, scores=scores))
                np.savez_compressed(out / f"{group}-{size}-{i}.npz", v05=a, v06=b)
            total = summary(rows)
            (out / f"{group}-{size}.json").write_text(
                json.dumps(dict(checkpoint=weights.name, summary=total, rows=rows), indent=2)
            )
            print(group, size, total, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "prior", "weights", "folder", "out"):
        p.add_argument(name, type=Path)
    p.add_argument(
        "--suite",
        nargs="+",
        choices=("blind", "reverse", "challenge", "held"),
        default=["reverse", "blind", "challenge"],
    )
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    evaluate(**vars(p.parse_args()))
