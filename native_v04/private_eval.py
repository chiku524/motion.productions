"""Evaluate reviewed local clips against independently marked visibility."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
from PIL import Image
import torch

from track import CLASSES, load_role, load_shapes, track
from footage import inventory
from return_metrics import events


def window(path, start):
    if type(start) is not int or start < 1:
        raise ValueError("Use a positive one-based start frame")
    frames = []
    with io.get_reader(path, format="ffmpeg") as reader:
        for index, frame in enumerate(reader, 1):
            if index >= start:
                h, w = frame.shape[:2]
                if not 0.95 <= w / h <= 2:
                    raise ValueError("Use square or landscape footage")
                frames.append(np.asarray(Image.fromarray(frame).resize((round(288 * w / h), 288))))
                if len(frames) == 32:
                    break
    if len(frames) != 32:
        raise ValueError("Incomplete annotation window")
    return np.stack(frames)


def visibility(truth, seen):
    if not isinstance(truth, str) or len(truth) != 32 or set(truth) - {"0", "1"}:
        raise ValueError("Mark each of 32 frames with 0 or 1")
    valid = np.array([k == "1" for k in truth])
    gaps = list(events(valid.astype(int), 1))
    return dict(
        visible=int(valid.sum()),
        detected=int((valid & seen).sum()),
        hidden=int((~valid).sum()),
        false=int((~valid & seen).sum()),
        events=len(gaps),
        returns=sum(int(seen[after].any()) for _, _, after in gaps),
    )


def run(manifest, annotations, root, weights, split, device):
    group = inventory(manifest)[split]
    notes = json.loads(annotations.read_text(encoding="utf-8-sig"))
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    role = load_role(weights, device)
    reports = []
    for item in group:
        note = notes[item["sha256"]]
        if note["shape"] not in CLASSES[1:]:
            raise ValueError("Unknown target shape")
        frames = window(manifest.parent / item["clip"], note["start"])
        base, _, target, _ = track(observer, role, frames)
        masks = dict(v03=base == CLASSES.index(note["shape"]), v04=target)
        reports.append(
            dict(
                sha256=item["sha256"],
                scores={
                    name: visibility(
                        note["visible"], mask.sum((1, 2)) >= round(24 * (288 / 256) ** 2)
                    )
                    for name, mask in masks.items()
                },
            )
        )
    return reports


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("manifest", "annotations", "root", "weights"):
        p.add_argument(key, type=Path)
    p.add_argument("--split", choices=("validation", "test"), default="validation")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    print(json.dumps(run(**vars(p.parse_args())), indent=2))
