"""Compare paused travel with uninterrupted native motion at matched settings."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS
from take import take


SCENES = (
    ("A red wooden sphere rolls right", " on an oak floor", 13, 20),
    ("A small violet ball rolls behind a large teal cube", "", 13, 20),
    (
        "A blue plastic cone moves from right to left with a smooth start and stop",
        " under light moving from left to right with a truck right camera",
        9,
        14,
    ),
    (
        "A yellow wooden sphere rolls clockwise around a green cylinder",
        " with a tracking camera",
        11,
        17,
    ),
    (
        "A small red sphere passes in front of a blue cube and behind a yellow cone",
        " with a fixed camera then cut to a tracking camera at frame 16",
        13,
        20,
    ),
    (
        "A small orange metal cylinder passes behind a large blue cube from right to left",
        " with softbox reflections with a smooth tracking camera",
        5,
        10,
    ),
)


def run(root, out, resolution, device):
    dst = out / resolution
    dst.mkdir(parents=True)
    metrics = []
    samples = []
    w, h = RESOLUTIONS[resolution]
    step = {"256x256": 2, "512x288": 4, "832x480": 6}[resolution]
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (travel, stage, a, b) in enumerate(SCENES):
            rows = []
            videos = []
            visible = []
            for variant, suffix in (
                ("continuous", ""),
                ("paused", f" pausing from frame {a} to {b}"),
            ):
                folder = dst / f"{i}-{variant}"
                prompt = travel + suffix + stage
                take(
                    prompt,
                    folder,
                    weights=root,
                    device=device,
                    resolution=resolution,
                    buffers=True,
                    motion_blur=i == 0,
                )
                meta = json.loads((folder / "take.json").read_text())
                assert meta.get("pause_frames") == ([a, b] if suffix else None)
                rows.append(meta["frames"])
                with np.load(folder / "take.npz") as data:
                    visible.append((data["instance_id"] == 1).sum((1, 2)))
                with io.get_reader(folder / "take.mp4") as reader:
                    video = np.stack([frame for frame in reader])
                assert video.shape == (32, h, w, 3)
                videos.append(video)
            base, paused = [[r["objects"] for r in seq] for seq in rows]
            assert all(base[k] == paused[k] for k in (0, 31))
            assert [k + 1 for k in range(1, 32) if paused[k] == paused[k - 1]] == list(
                range(a + 1, b + 1)
            )
            assert all(base[k] != base[k - 1] for k in range(1, 32))
            if i == 1:
                assert not visible[1][a - 1 : b].any() and visible[1][-1] > 0
            if i == 2:
                assert rows[1][a - 1]["camera"] != rows[1][b - 1]["camera"]
                assert rows[1][a - 1]["light"] != rows[1][b - 1]["light"]
            if i == 4:
                assert rows[1][14]["camera"] != rows[1][15]["camera"]
            pairs = np.concatenate(videos, axis=2)
            for frame in pairs:
                writer.append_data(frame)
            samples.append(np.hstack([pairs[k, ::step, ::step] for k in (a - 1, b - 1, b + 3)]))
            metrics.append(
                dict(
                    prompt=prompt,
                    pause=[a, b],
                    frames=32,
                    motion_blur=i == 0,
                    hidden_frames=[int((v == 0).sum()) for v in visible],
                    decoded_mean_change=[
                        float(np.abs(np.diff(v[a - 1 : b].astype(float), axis=0)).mean())
                        for v in videos
                    ],
                )
            )
    with io.get_reader(dst / "compare.mp4") as reader:
        assert reader.count_frames() == len(SCENES) * 32
    io.imwrite(dst / "samples.png", np.vstack(samples))
    (dst / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print(resolution, metrics[1]["hidden_frames"], metrics[0]["decoded_mean_change"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        run(args.root, args.out, res, args.device)
