"""Build a standalone native camera and shape review from a buffered take."""

import argparse
import hashlib
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from blind_review import encode
from direct import RESOLUTIONS
from inspect_shapes import PALETTE
from return_metrics import evaluate
from shape_net import CLASSES, classify, load_shapes


def report(ids, objects, predicted):
    """Visible area is relative to the largest visible area in the same take."""
    if ids.ndim != 3 or ids.shape != predicted.shape or not len(ids) or ids.dtype != np.uint8:
        raise ValueError("Expected matching label and instance arrays")
    if [obj["identity"] for obj in objects] != list(range(1, len(objects) + 1)) or ids.max() > len(
        objects
    ):
        raise ValueError("Invalid subject IDs")
    labels = [0] + [CLASSES.index(obj["shape"]) for obj in objects]
    expected = np.array(labels, dtype=np.uint8)[ids]
    subjects = []
    for obj in objects:
        key = obj["identity"]
        mask = ids == key
        area = mask.sum((1, 2))
        correct = (mask & (predicted == labels[key])).sum((1, 2))
        subjects.append(
            dict(
                id=key,
                shape=obj["shape"],
                material=obj["material"],
                colour=obj["color"],
                area=area.tolist(),
                recall=[float(n / a) if a else None for n, a in zip(correct, area, strict=True)],
            )
        )
    gaps = evaluate(ids, objects, {"observer": predicted})
    union = ((expected > 0) | (predicted > 0)).sum((1, 2))
    match = ((expected == predicted) & (expected > 0)).sum((1, 2))
    agreement = [float(m / u) if u else None for m, u in zip(match, union, strict=True)]
    return expected, dict(subjects=subjects, gaps=gaps, agreement=agreement)


def review(weights, clip, out, device, multiscale=False):
    if out.suffix.lower() != ".html" or out.exists():
        raise ValueError("Use a new HTML file")
    meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf8"))
    rows = meta["frames"]
    if not 1 <= len(rows) <= 64:
        raise ValueError("Expected 1 to 64 frames")
    objects = rows[0]["objects"]

    def signature(cast):
        return [(o["identity"], o["shape"], o["material"], o["color"]) for o in cast]

    if any(signature(row["objects"]) != signature(objects) for row in rows):
        raise ValueError("Inconsistent subject metadata")
    with np.load(clip.with_suffix(".npz"), allow_pickle=False) as buffers:
        ids = buffers["instance_id"]
    if ids.ndim != 3 or len(ids) != len(rows) or ids.shape[1:][::-1] not in RESOLUTIONS.values():
        raise ValueError("Unexpected native clip dimensions")
    cuts = [r["first_frame"] for r in meta.get("camera_schedule", [])[1:]]
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        if fps != 16:
            raise ValueError("Expected a 16 fps native take")
        video = np.stack([frame for frame, _ in zip(reader, rows, strict=True)])
    if video.shape != (*ids.shape, 3):
        raise ValueError("Video and instance dimensions differ")
    net = load_shapes(weights, device)
    predicted = classify(net, video, temporal=True, cuts=cuts, multiscale=multiscale)
    expected, stats = report(ids, objects, predicted)
    n, h, w = ids.shape
    frames = []
    for frame, y, z in zip(video, expected, predicted, strict=True):
        # Lossless four-panel strips keep the source, prediction and error map aligned.
        diff = frame // 3
        diff[(y != 0) & (z == 0)] = [255, 110, 99]
        diff[(y == 0) & (z != 0)] = [72, 198, 253]
        diff[(y != 0) & (z != 0) & (y != z)] = [255, 203, 80]
        frames.append(encode(np.hstack([frame, PALETTE[y], PALETTE[z], diff])))
    info = dict(
        **stats,
        frames=frames,
        width=w,
        height=h,
        fps=fps,
        prompt=meta["prompt"],
        cuts=cuts,
        names=CLASSES,
        colours=PALETTE.tolist(),
        multiscale=multiscale,
        weights=hashlib.sha256(weights.read_bytes()).hexdigest(),
    )
    template = Path(__file__).with_name("take_review.html").read_text(encoding="utf8")
    payload = json.dumps(info, separators=(",", ":")).replace("<", "\\u003c")
    with out.open("x", encoding="utf8") as f:
        f.write(template.replace("/*DATA*/null", payload))
    print(n, "frames", len(stats["gaps"]), "internal gaps", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("weights", "clip", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--multiscale", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(4)
    review(**vars(args))
