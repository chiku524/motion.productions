"""Evaluate independently labelled points from approved local two-subject videos."""

import argparse
import json
from pathlib import Path

import torch

from resolve_ids import predict, restore, frozen
from identify import match
from private_eval import window
from footage import inventory


def position(pair, width, height):
    x, y = pair
    if not 0 <= x < 1 or not 0 <= y < 1:
        raise ValueError("Expected normalized coordinates in [0, 1)")
    return int(x * width), int(y * height)


def evaluate(ids, points):
    """Each pair is one interior point for each visible ID or null if hidden."""
    if len(points) != len(ids) - 1:
        raise ValueError("Annotate every frame after initialization")
    _, height, width = ids.shape
    correct = visible = hidden = false = 0
    for frame, pair in zip(ids[1:], points, strict=True):
        if len(pair) != 2:
            raise ValueError("Expected two targets")
        for k, point in enumerate(pair, 1):
            if point is None:
                hidden += 1
                false += int((frame == k).sum() >= round(24 * (height / 256) ** 2))
            else:
                visible += 1
                x, y = position(point, width, height)
                correct += int(frame[y, x] == k)
    return dict(correct=correct, visible=visible, hidden=hidden, false=false)


def run(manifest, annotations, root, prior, weights, device, split):
    group = inventory(manifest)[split]
    notes = json.loads(annotations.read_text(encoding="utf-8-sig"))
    models = frozen(root, prior, device)
    net = restore(weights, device)
    reports = []
    for item in group:
        note = notes[item["sha256"]]
        video = window(manifest.parent / item["clip"], note["start"])
        h, w = video.shape[1:3]
        boxes = []
        for box in note["boxes"]:
            if len(box) != 4 or not all(0 <= v <= 1 for v in box):
                raise ValueError("Expected normalized left, top, right, bottom")
            boxes.append([round(v * s) for v, s in zip(box, (w, h, w, h), strict=True)])
        ids = predict(models, net, video, boxes)
        base = match(*models, video, boxes)
        reports.append(
            dict(
                sha256=item["sha256"],
                v06=evaluate(ids, note["points"]),
                v05=evaluate(base, note["points"]),
            )
        )
    return reports


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "annotations", "root", "prior", "weights"):
        p.add_argument(name, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--split", choices=("validation", "test"), default="validation")
    torch.set_num_threads(4)
    print(json.dumps(run(**vars(p.parse_args())), indent=2))
