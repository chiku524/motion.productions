"""Verify interval lighting against whole-take lighting on matched shots."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS
from take import take


SHOTS = (
    ("A large yellow rubber sphere stands still under light moving from front to back", 10, 23, ""),
    (
        "A blue wooden cube stands still on an oak floor under light moving from right to left",
        8,
        20,
        "",
    ),
    (
        "A violet ball rolls right pausing from frame 12 to 20 under light moving from back to front",
        9,
        24,
        " with a pan left camera moving from frame 4 to 18",
    ),
    (
        "A small orange sphere rolls behind a large green cylinder under light moving from left to right",
        13,
        22,
        " then cut to a tracking camera at frame 17 shifting focus from the second to the first subject from frame 12 to 24",
    ),
)


def run(root, out, res, device):
    dst = out / res
    dst.mkdir(parents=True)
    samples = []
    rows = []
    stride = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (scene, a, b, tail) in enumerate(SHOTS):
            videos = []
            frames = []
            for j in range(2):
                prompt = scene + (f" from frame {a} to {b}" if j else "") + tail
                folder = dst / f"{i}-{j}"
                take(
                    prompt,
                    folder,
                    weights=root,
                    device=device,
                    buffers=True,
                    resolution=res,
                    motion_blur=i == 2,
                    lens_preview=i == 3,
                )
                meta = json.loads((folder / "take.json").read_text())
                assert meta.get("light_frames") == ([a, b] if j else None)
                frames.append(meta["frames"])
                with io.get_reader(folder / "take.mp4") as reader:
                    video = np.stack([f for f in reader])
                assert video.shape == (32, *reversed(RESOLUTIONS[res]), 3)
                videos.append(video)
            for x, y in zip(*frames, strict=True):
                for key in ("objects", "camera", "focus_distance"):
                    assert x.get(key) == y.get(key)
            light = [f["light"] for f in frames[1]]
            assert light[0] == frames[0][0]["light"] and light[-1] == frames[0][-1]["light"]
            assert [k + 1 for k in range(1, 32) if light[k] != light[k - 1]] == list(
                range(a + 1, b + 1)
            )
            with np.load(dst / f"{i}-0/take.npz") as p, np.load(dst / f"{i}-1/take.npz") as q:
                assert all(np.array_equal(p[key], q[key]) for key in ("instance_id", "range_world"))
                ids = p["instance_id"]
            row = dict(prompt=prompt, interval=[a, b])
            if i < 2:
                row["opening_change"] = [
                    float(np.abs(np.diff(v[:a].astype(float), axis=0)).mean()) for v in videos
                ]
                assert row["opening_change"][1] < row["opening_change"][0]
                row["subject_levels"] = [float(videos[1][k][ids[k] == 1].mean()) for k in (0, 31)]
            pair = np.concatenate(videos, axis=2)
            for frame in pair:
                writer.append_data(frame)
            samples.append(np.hstack([pair[k, ::stride, ::stride] for k in (a - 1, 15, b - 1)]))
            rows.append(row)
            print(res, i, row.get("opening_change"), row.get("subject_levels"), flush=True)
    with io.get_reader(dst / "compare.mp4") as reader:
        assert reader.count_frames() == 32 * len(SHOTS)
    (dst / "metrics.json").write_text(json.dumps(rows, indent=2))
    io.imwrite(dst / "samples.png", np.vstack(samples))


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
