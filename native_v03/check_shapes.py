"""Blinded semantic label checks on a fixed set of opaque native shots."""

import argparse
from pathlib import Path
import json
import numpy as np
import imageio.v2 as io
import torch
from take import take
from direct import parse, RESOLUTIONS
from shape_net import CLASSES, load_shapes, classify
from inspect_shapes import PALETTE


def predict(net, video):
    return np.concatenate([classify(net, part) for part in np.split(video, 4)])


def truth(folder):
    with np.load(folder / "take.npz") as d:
        ids = d["instance_id"]
    objects = json.loads((folder / "take.json").read_text())["frames"][0]["objects"]
    conversion = np.zeros(len(objects) + 1, dtype=np.uint8)
    for obj in objects:
        conversion[obj["identity"]] = CLASSES.index(obj["shape"])
    return conversion[ids]


def summarize(matrix):
    i = np.diag(matrix)
    return (i / (matrix.sum(0) + matrix.sum(1) - i).clip(1)).round(4).tolist()


def foreground_iou(matrix):
    intersection = np.diag(matrix)[1:]
    union = (matrix.sum(0) + matrix.sum(1))[1:] - intersection
    if not np.all(union):
        raise ValueError("Expected examples of all four primitives")
    return float((intersection / union).mean())


PROMPTS = [
    "A medium red wooden ball bounces right with a medium rebound with a smooth tracking camera",
    "A large yellow metal cube stands still with an orbit camera",
    "A large orange rubber cylinder moves right under light moving from left to right",
    "A blue plastic cone stands still with a dolly in camera",
    "A white rubber sphere moves left under light from the back",
    "A medium green wooden cube moves left with a smooth stop",
    "A pink metal cylinder stands still with a truck right camera",
    "A medium yellow wooden cone moves right under light from the right",
    "A small red wooden ball rolls behind a large red wooden cube with a tracking camera",
    "A small orange plastic cylinder passes behind a medium green cone from right to left",
    "A white metal sphere stands directly behind a small teal rubber cylinder with a truck left camera",
    "A small yellow cone passes in front of a large blue metal cube with a tracking camera",
]


def run(root, out, res, device, existing=False):
    nets = [
        load_shapes(root / name / "shapes.pt", device)
        for name in ("semantic-pilot", "semantic-stage")
    ]
    rows = []
    total = np.zeros((2, 5, 5), dtype=np.int64)
    with io.get_writer(out / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, prompt in enumerate(PROMPTS):
            dest = (existing / res if existing else out) / str(i)
            floor = (None, "stone", "oak", "slate")[(i + i // 4) % 4]
            if not existing:
                take(
                    prompt,
                    dest,
                    weights=root,
                    resolution=res,
                    device=device,
                    buffers=True,
                    floor=floor,
                    spin=i == 0,
                )
            meta = json.loads((dest / "take.json").read_text())
            assert meta["prompt"] == prompt and meta.get("floor") == floor
            with io.get_reader(dest / "take.mp4") as r:
                video = np.stack([f for f in r])
            assert video.shape == (32, *reversed(RESOLUTIONS[res]), 3)
            predicted = [predict(net, video) for net in nets]
            target = truth(dest)
            if target.shape != video.shape[:3]:
                raise ValueError("Labels and frames must agree on duration and resolution")
            row = dict(prompt=prompt, floor=floor)
            for j, output in enumerate(predicted):
                m = np.bincount((5 * target + output).ravel(), minlength=25).reshape(5, 5)
                total[j] += m
                row[("pilot", "staged")[j]] = dict(matrix=m.tolist(), iou=summarize(m))
            rows.append(row)
            for rgb, y, a, b in zip(video, target, *predicted, strict=True):
                writer.append_data(
                    np.vstack([np.hstack([rgb, PALETTE[y]]), np.hstack([PALETTE[a], PALETTE[b]])])
                )
            if i % 4 == 3:
                print(res, i + 1, [summarize(m) for m in total], flush=True)
    scores = dict(zip(("pilot", "staged"), map(foreground_iou, total), strict=True))
    print("Mean foreground IoU", scores, flush=True)
    (out / "metrics.json").write_text(
        json.dumps(
            dict(
                resolution=res,
                classes=CLASSES,
                shots=rows,
                totals=total.tolist(),
                mean_foreground_iou=scores,
            ),
            indent=2,
        )
    )
    with io.get_reader(out / "compare.mp4") as r:
        assert r.count_frames() == 32 * len(PROMPTS)
        k = {"256x256": 2, "512x288": 3, "832x480": 5}[res]
        frames = [r.get_data(i * 32 + 8)[::k, ::k] for i in range(12)]
        io.imwrite(
            out / "review.png", np.vstack([np.hstack(frames[i : i + 3]) for i in range(0, 12, 3)])
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument(
        "--existing", type=Path, help="Compare a matching set of numbered validation clips"
    )
    args = p.parse_args()
    torch.set_num_threads(4)
    for prompt in PROMPTS:
        parse(prompt)
    for res in args.resolution:
        folder = args.out / res
        folder.mkdir(parents=True)
        run(args.weights, folder, res, args.device, args.existing)
