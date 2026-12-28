"""Matched full-duration and independently timed native camera movements."""

import argparse
import json
from pathlib import Path
import re

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS, parse
from take import take


CASES = (
    "A small cyan ball stands directly behind a red cube on a stone floor with a truck right camera moving from frame 8 to 25",
    "A yellow wooden cylinder stands still on an oak floor with an orbit camera moving from frame 9 to 24",
    "A green plastic cone moves left with a smooth start and stop under light moving from left to right with a pan left camera moving from frame 5 to 19",
    "A violet metal sphere bounces right with a medium rebound with softbox reflections with a dolly in camera moving from frame 12 to 29",
    "A red wooden ball rolls left pausing from frame 11 to 21 with a truck left camera moving from frame 2 to 8 then cut to a fixed camera at frame 10 then cut to a truck left camera at frame 15 moving from frame 16 to 23",
    "A small blue cube moves right on a slate floor with a dolly out camera moving from frame 1 to 14 then cut to a pan right camera at frame 17 moving from frame 20 to 32",
)


def intervals(meta):
    cameras = [f["camera"] for f in meta["frames"]]
    return [i + 1 for i in range(1, len(cameras)) if cameras[i] != cameras[i - 1]]


def run(root, out, res, device):
    dst = out / res
    dst.mkdir(parents=True)
    metrics = []
    samples = []
    step = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, prompt in enumerate(CASES):
            base = re.sub(r" moving from frame [0-9]+ to [0-9]+", "", prompt)
            videos = []
            rows = []
            views = []
            for j, text in enumerate((base, prompt)):
                folder = dst / f"{i}-{j}"
                take(
                    text,
                    folder,
                    weights=root,
                    device=device,
                    resolution=res,
                    buffers=True,
                    motion_blur=i == 1,
                )
                meta = json.loads((folder / "take.json").read_text())
                rows.append(meta)
                with np.load(folder / "take.npz") as data:
                    views.append((data["instance_id"] == 1).sum((1, 2)))
                with io.get_reader(folder / "take.mp4") as reader:
                    video = np.stack([frame for frame in reader])
                assert video.shape == (32, *reversed(RESOLUTIONS[res]), 3)
                videos.append(video)
            schedule = parse(prompt).schedule()
            expected = []
            for edit in schedule:
                if edit["first_frame"] > 1:
                    expected.append(edit["first_frame"])
                if "move_frames" in edit:
                    a, b = edit["move_frames"]
                    expected.extend(range(a + 1, b + 1))
            assert intervals(rows[1]) == expected
            for x, y in zip(rows[0]["frames"], rows[1]["frames"], strict=True):
                assert x["objects"] == y["objects"] and x.get("light") == y.get("light")
            pair = np.concatenate(videos, axis=2)
            for f in pair:
                writer.append_data(f)
            samples.append(np.hstack([pair[k, ::step, ::step] for k in (5, 15, 25)]))
            metrics.append(
                dict(
                    prompt=prompt,
                    schedule=schedule,
                    blur=i == 1,
                    camera_changes=[intervals(r) for r in rows],
                    hidden=[(np.flatnonzero(v == 0) + 1).tolist() for v in views],
                    early_change=[
                        float(np.abs(np.diff(v[:6].astype(float), axis=0)).mean()) for v in videos
                    ],
                )
            )
    with io.get_reader(dst / "compare.mp4") as reader:
        assert reader.count_frames() == 32 * len(CASES)
    (dst / "metrics.json").write_text(json.dumps(metrics, indent=2))
    io.imwrite(dst / "samples.png", np.vstack(samples))
    print(res, metrics[0]["hidden"], metrics[1]["early_change"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for prompt in CASES:
        parse(prompt)
    for res in args.resolution:
        run(args.root, args.out, res, args.device)
