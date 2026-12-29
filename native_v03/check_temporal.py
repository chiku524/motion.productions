"""Compare classification and label stability on fully visible and overlapping shapes."""

from pathlib import Path
import argparse
import json
import numpy as np
import torch
import imageio.v2 as io

from direct import parse, RESOLUTIONS
from take import take
from check_shapes import predict, truth, foreground_iou, PROMPTS, summarize
from inspect_shapes import PALETTE
from shape_net import load_shapes, CLASSES
from shape_net import classify

NEW = (
    "A medium blue wooden cylinder passes in front of a large yellow cylinder",
    "A small green wooden ball rolls behind a large green wooden cylinder with a smooth tracking camera",
    "A small pink rubber cylinder passes behind a large white plastic cube",
    "A small orange cone passes behind a large red wooden cube with a tracking camera",
    "A medium teal wooden cube passes behind a large blue metal cylinder",
    "A red metal sphere stands directly behind a medium red cube with a truck right camera",
    "A small green rubber cube passes in front of a large yellow cone from right to left",
    "A medium purple cone stands directly behind a medium blue cylinder with a truck left camera",
    "A small white metal ball passes in front of a large white rubber cone with a tracking camera",
    "A medium yellow cylinder stands directly behind a small orange wooden sphere with a truck right camera",
    "A large magenta cone stands still with an orbit camera",
    "A large white wooden cube moves left under light moving from front to back",
)
HELD = (
    "A small teal cylinder passes behind a large yellow cube with a tracking camera",
    "A small orange wooden ball passes behind a large cyan cone",
    "A medium purple cone passes behind a large teal cylinder with a tracking camera",
    "A medium yellow cylinder passes in front of a large green plastic cube",
    "A large red wooden sphere bounces left with a 52 percent rebound then cut to a smooth tracking camera at frame 12",
    "A blue wooden cube stands still with an orbit camera",
    "A small pink plastic sphere stands directly behind a large pink plastic cylinder with a truck right camera",
    "A medium white metal cone stands directly behind a small wooden red sphere with a truck left camera",
    "A small green ball rolls behind a large green cube then cut to a tracking camera at frame 14",
    "A medium magenta wooden sphere rolls clockwise around a large white metal cylinder",
    "A small yellow wooden cube passes in front of a large yellow cone with a tracking camera",
    "A medium pink cylinder moves right with a smooth start and stop",
)


def measure(y, z):
    m = np.bincount((5 * y + z).ravel(), minlength=25).reshape(5, 5)
    # Repeated screen pixels whose visible foreground class stays fixed.
    support = (y[1:] == y[:-1]) & (y[1:] != 0)
    changed = int(((z[1:] != z[:-1]) & support).sum())
    return m, dict(
        matrix=m.tolist(), iou=summarize(m), stable_pixels=int(support.sum()), changed=changed
    )


def run(root, dst, res, previous, device, suite):
    prompts = PROMPTS if suite == "original" else NEW if suite == "overlap" else HELD
    for prompt in prompts:
        parse(prompt)
    net = load_shapes(root / "semantic-stage/shapes.pt", device)
    dst.mkdir(parents=True)
    total = np.zeros((2, 5, 5), dtype=np.int64)
    rows = []
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, prompt in enumerate(prompts):
            folder = (previous / res if previous else dst) / str(i)
            floor = (None, "stone", "oak", "slate")[(i + i // 4) % 4]
            if not previous:
                take(
                    prompt,
                    folder,
                    weights=root,
                    resolution=res,
                    device=device,
                    buffers=True,
                    floor=floor,
                    spin=suite == "original" and i == 0,
                )
            info = json.loads((folder / "take.json").read_text())
            assert info["prompt"] == prompt and info.get("floor") == floor
            with io.get_reader(folder / "take.mp4") as r:
                frames = np.stack([f for f in r])
            assert frames.shape == (32, *reversed(RESOLUTIONS[res]), 3)
            cuts = [n for n, _ in parse(prompt).cuts]
            predicted = [predict(net, frames), classify(net, frames, temporal=True, cuts=cuts)]
            assert np.array_equal(predicted[0] == 0, predicted[1] == 0)
            y = truth(folder)
            row = dict(prompt=prompt, floor=floor)
            for j, name in enumerate(("staged", "temporal")):
                m, row[name] = measure(y, predicted[j])
                total[j] += m
            rows.append(row)
            for rgb, reference, a, b in zip(frames, y, *predicted, strict=True):
                writer.append_data(
                    np.vstack(
                        [np.hstack([rgb, PALETTE[reference]]), np.hstack([PALETTE[a], PALETTE[b]])]
                    )
                )
    results = {}
    for j, name in enumerate(("staged", "temporal")):
        results[name] = dict(
            mean=foreground_iou(total[j]),
            iou=summarize(total[j]),
            change_rate=sum(r[name]["changed"] for r in rows)
            / sum(r[name]["stable_pixels"] for r in rows),
        )
    report = dict(resolution=res, classes=CLASSES, results=results, shots=rows)
    (dst / "metrics.json").write_text(json.dumps(report, indent=2))
    print(res, results, flush=True)
    with io.get_reader(dst / "compare.mp4") as r:
        assert r.count_frames() == 384
        step = {"256x256": 2, "512x288": 3, "832x480": 5}[res]
        samples = [r.get_data(32 * i + 10)[::step, ::step] for i in range(len(prompts))]
        io.imwrite(
            dst / "review.png",
            np.vstack([np.hstack(samples[j : j + 3]) for j in range(0, len(samples), 3)]),
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--previous", type=Path)
    p.add_argument("--suite", choices=("original", "overlap", "held"), default="held")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        run(args.root, args.out / res, res, args.previous, args.device, args.suite)
