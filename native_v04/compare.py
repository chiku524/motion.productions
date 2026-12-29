"""Paired evaluation of v0.3 and v0.4 from identical decoded frames."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
from track import CLASSES, load_role, load_shapes, track
from challenge import PROMPTS, SIZES
from check_returns import PROMPTS as ORIGINAL, OPAQUE, HOLDOUT
from direct import parse
from return_metrics import evaluate, events
from stationary import stationary_memory


def score(ids, objects, outputs, target):
    records = evaluate(ids, objects, outputs)
    visible = ids == 1
    count = visible.sum((1, 2))
    minimum = round(24 * (ids.shape[1] / 256) ** 2)
    gaps = list(events(count, minimum))
    valid = count >= minimum
    hidden = count == 0
    result = {}
    for key, labels in outputs.items():
        # v0.3 knows the requested class but has no separate instance mask.
        mask = target if key == "v04" else labels == CLASSES.index(objects[0]["shape"])
        iou = (mask & visible).sum((1, 2)) / (mask | visible).sum((1, 2)).clip(1)
        result[key] = dict(
            events=len(records),
            returns=sum(r[key]["first"] is not None for r in records),
            first=sum(r[key]["recall"][0] >= 0.5 for r in records),
            false=sum(r[key]["false_frames"] or 0 for r in records),
            scored_hidden=sum(
                r["hidden"][1] - r["hidden"][0] + 1
                for r in records
                if r[key]["false_frames"] is not None
            ),
            target_events=len(gaps),
            target_returns=sum(int(iou[after].max() >= 0.5) for _, _, after in gaps),
            visible=int(valid.sum()),
            iou_sum=float(iou[valid].sum()),
            hidden=int(hidden.sum()),
            target_false=int((mask[hidden].sum((1, 2)) >= minimum).sum()),
        )
    return result


def summary(rows):
    totals = {}
    for key in rows[0]["scores"]:
        t = {k: sum(r["scores"][key][k] for r in rows) for k in rows[0]["scores"][key]}
        t["iou"] = round(t.pop("iou_sum") / max(1, t["visible"]), 4)
        totals[key] = t
    return totals


def run(root, weights, out, suite, resolution, device, raw=False):
    suites = {
        "original": (root / "return-validation", ORIGINAL),
        "mixed": (root / "return-net03/held", HOLDOUT),
        "opaque": (root / "return-opaque", OPAQUE),
        "fresh": (weights.parent.parent / "fresh", PROMPTS),
    }
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    role = load_role(weights, device)
    out.mkdir(parents=True)
    for name in suite:
        directory, prompts = suites[name]
        for size in resolution:
            rows = []
            for i, prompt in enumerate(prompts):
                path = directory / size / str(i)
                meta = json.loads((path / "take.json").read_text())
                if meta["prompt"] != prompt:
                    raise ValueError("Prompt mismatch")
                video = np.stack(io.mimread(path / "take.mp4"))
                cuts = [k for k, _ in parse(prompt).cuts]
                base, labels, target, _ = track(observer, role, video, cuts, compensate=not raw)
                outputs = dict(v03=base, stationary=stationary_memory(base, cuts), v04=labels)
                with np.load(path / "take.npz") as d:
                    ids = d["instance_id"]
                objects = meta["frames"][0]["objects"]
                scores = score(ids, objects, outputs, target)
                rows.append(dict(prompt=prompt, scores=scores))
            totals = summary(rows)
            (out / f"{name}-{size}.json").write_text(
                json.dumps(
                    dict(weights=weights.name, compensate=not raw, summary=totals, rows=rows),
                    indent=2,
                )
            )
            print(
                name,
                size,
                [
                    (k, t["returns"], t["false"], t["target_returns"], t["iou"], t["target_false"])
                    for k, t in totals.items()
                ],
                flush=True,
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for item in ("root", "weights", "out"):
        p.add_argument(item, type=Path)
    p.add_argument("--resolution", nargs="+", choices=SIZES, default=SIZES)
    p.add_argument(
        "--suite",
        nargs="+",
        choices=("original", "mixed", "opaque", "fresh"),
        default=["original", "mixed", "opaque"],
    )
    p.add_argument("--device", default="cuda")
    p.add_argument("--raw", action="store_true")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
