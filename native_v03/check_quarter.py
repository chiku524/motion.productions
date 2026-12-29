"""Measure cube faces, framing and motion across matched native camera takes."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from camera import Camera
from direct import RESOLUTIONS
from take import take

SCENES = (
    ("A large violet plastic cube moves right under light moving from right to left", "left", {}),
    ("A medium orange wooden cube stands still", "right", dict(floor="oak", ambient=True)),
    (
        "A small green sphere stands directly behind a large white glass cube",
        "left",
        dict(floor="stone"),
    ),
    (
        "A medium yellow rubber sphere collides with a blue metal sphere",
        "right",
        dict(motion_blur=True),
    ),
)


def inspect(path, res):
    rows = json.loads((path / "take.json").read_text())["frames"]
    width, height = RESOLUTIONS[res]
    cam = Camera(**rows[0]["camera"])
    eye, d = cam.rays((width, height), "cpu")
    fractions = []
    contrasts = []
    border = 1.0
    with np.load(path / "take.npz") as arrays, io.get_reader(path / "take.mp4") as reader:
        ids = arrays["instance_id"]
        depth = arrays["range_world"]
        for i, (row, frame) in enumerate(zip(rows, reader, strict=True)):
            assert row["camera"] == rows[0]["camera"]
            ys, xs = np.nonzero(ids[i])
            border = min(
                border,
                (width - 1 - xs.max()) / width,
                xs.min() / width,
                ys.min() / height,
                (height - 1 - ys.max()) / height,
            )
            if row["objects"][0]["shape"] != "cube":
                continue
            obj = row["objects"][0]
            mask = ids[i] == 1
            # Identify the nearest box plane from the measured world-space hit.
            local = eye.numpy() + d.numpy()[mask] * depth[i][mask, None] - np.array(obj["center"])
            assert np.max(np.abs(np.abs(local).max(1) - obj["radius"])) < 0.001
            axis = np.abs(local).argmax(1)
            counts = np.bincount(axis, minlength=3)
            fractions.append(float(counts.min() / counts.sum()))
            if counts.min() > 0:
                colours = np.stack([frame[mask][axis == j].mean(0) for j in range(3)])
                contrasts.append(float(np.ptp(colours, axis=0).mean()))
    return dict(
        border=float(border),
        smallest_face=float(np.mean(fractions)) if fractions else None,
        min_face=min(fractions, default=None),
        contrast=float(np.mean(contrasts)) if contrasts else None,
        visible_frames=[
            int((ids == j).any((1, 2)).sum()) for j in range(1, len(rows[0]["objects"]) + 1)
        ],
    ), [r["objects"] for r in rows]


def run(weights, out, res, device):
    folder = out / res
    folder.mkdir(parents=True)
    report = []
    samples = []
    with io.get_writer(folder / "pairs.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (base, side, opts) in enumerate(SCENES):
            stats = []
            paths = []
            for mode in ("fixed", "three-quarter " + side):
                path = folder / f"{i}-{mode.split()[0]}"
                info = take(
                    base + " with a " + mode + " camera",
                    path,
                    weights=weights,
                    device=device,
                    resolution=res,
                    buffers=True,
                    **opts,
                )
                results, cast = inspect(path, res)
                if not stats:
                    fixed = cast
                else:
                    assert fixed == cast and results["border"] >= 0.03
                    if i < 2:
                        assert (
                            results["min_face"] > 0.05
                            and results["smallest_face"] > stats[0]["smallest_face"]
                        )
                    if i >= 2:
                        assert results["visible_frames"] == [32, 32]
                stats.append(dict(**results, seconds=info["load_and_render_seconds"]))
                paths.append(path / "take.mp4")
            with io.get_reader(paths[0]) as a, io.get_reader(paths[1]) as b:
                for j, (frame, alt) in enumerate(zip(a, b, strict=True)):
                    panel = np.hstack([frame, alt])
                    writer.append_data(panel)
                    if j == 16:
                        samples.append(panel)
            print(res, i, stats[1]["min_face"], stats[1]["visible_frames"], flush=True)
            report.append(dict(prompt=base, side=side, fixed=stats[0], quarter=stats[1]))
    with io.get_reader(folder / "pairs.mp4") as reader:
        assert sum(1 for _ in reader) == 128
    io.imwrite(folder / "samples.png", np.vstack(samples))
    (folder / "metrics.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        run(args.weights, args.out, res, args.device)
