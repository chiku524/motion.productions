"""Compare both identities on identical RGB and initial reference boxes."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch

from identify import match, load_shapes, load
from suite import cases, SIZES
from track import track
from role import load_role


def assign(foreground, small, boxes):
    """Keep the initial v0.4 small / remaining foreground mapping after cuts."""
    votes = []
    for x, y, r, b in boxes:
        sel = np.s_[y:b, x:r]
        votes.append(small[0][sel].sum() / max(1, foreground[0][sel].sum()))
    first = 1 if votes[0] >= votes[1] else 2
    return np.where(small, first, np.where(foreground, 3 - first, 0)).astype(np.uint8)


def score(ids, pred, cut):
    threshold = round(24 * (ids.shape[1] / 256) ** 2)
    ious = []
    result = dict(visible=0, hits=0, hidden=0, false=0, cut_targets=0, cut_hits=0, iou_sum=0.0)
    for k in (1, 2):
        truth = ids == k
        mask = pred == k
        area = truth.sum((1, 2))
        visible = area >= threshold
        visible[0] = False
        hidden = area == 0
        iou = (mask & truth).sum((1, 2)) / (mask | truth).sum((1, 2)).clip(1)
        ious.append(iou)
        result["visible"] += int(visible.sum())
        result["hits"] += int((iou[visible] >= 0.5).sum())
        result["iou_sum"] += float(iou[visible].sum())
        result["hidden"] += int(hidden.sum())
        result["false"] += int((mask[hidden].sum((1, 2)) >= threshold).sum())
        if cut:
            after = np.flatnonzero(visible[cut - 1 :])[:3] + cut - 1
            if len(after):
                result["cut_targets"] += 1
                result["cut_hits"] += int(max(iou[after]) >= 0.5)
    result["both"] = int((np.min(ious, axis=0)[-3:] >= 0.5).all())
    return result


def summary(rows):
    totals = {}
    for name in rows[0]["scores"]:
        t = {key: sum(r["scores"][name][key] for r in rows) for key in rows[0]["scores"][name]}
        t["clips"] = len(rows)
        t["iou"] = round(t.pop("iou_sum") / max(1, t["visible"]), 4)
        totals[name] = t
    return totals


def run(
    root,
    prior,
    weights,
    folder,
    out,
    device,
    dev=False,
    resolution=SIZES,
    reverse=False,
    blind=False,
):
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    role = load_role(prior, device)
    model = load(weights, device)
    out.mkdir(parents=True)
    for size in SIZES[:1] if dev else SIZES[1:2] if reverse or blind else resolution:
        rows = []
        for i, expected in enumerate(cases(dev, reverse, blind)):
            path = folder / size / str(i)
            spec = json.loads((path / "scene.json").read_text())
            boxes = spec.pop("boxes")
            if spec != expected:
                raise ValueError("Unexpected evaluation scene")
            video = np.stack(io.mimread(path / "take.mp4"))
            cut = spec["cut"]
            _, labels, small, _ = track(observer, role, video, [cut] if cut else ())
            base = assign(labels != 0, small, boxes)
            new = match(observer, model, video, boxes)
            with np.load(path / "target.npz") as data:
                ids = data["ids"]
            scores = dict(v04=score(ids, base, cut), v05=score(ids, new, cut))
            rows.append(dict(spec=spec, scores=scores))
            np.savez_compressed(out / f"{size}-{i}.npz", v04=base, v05=new)
        metrics = summary(rows)
        (out / f"{size}.json").write_text(json.dumps(dict(summary=metrics, rows=rows), indent=2))
        print(size, metrics, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "prior", "weights", "folder", "out"):
        p.add_argument(arg, type=Path)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--dev", action="store_true")
    modes.add_argument("--reverse", action="store_true")
    p.add_argument("--device", default="cuda")
    p.add_argument("--resolution", nargs="+", choices=SIZES, default=SIZES)
    modes.add_argument("--blind", action="store_true")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
