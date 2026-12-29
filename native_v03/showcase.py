"""Render a native acceptance reel, checking each decoded take and its draft."""

import argparse
from pathlib import Path
import json
import time

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS, parse
from check_storyboard import compare
from take import take


SCENES = (
    (
        "Reveal",
        "A small yellow wooden ball stands directly behind a large teal rubber cube on an oak floor under light moving from left to right from frame 5 to 26 with a truck right camera moving from frame 6 to 28 shifting focus from the second to the first subject from frame 17 to 26 in a dreamy mood",
        dict(lens_preview=True),
    ),
    (
        "Impact",
        "A medium orange wooden ball collides with a small blue rubber sphere at frame 15 on a stone floor under light moving from right to left from frame 10 to 30 with a three-quarter right camera then cut to a tracking camera at frame 16",
        dict(spin=True),
    ),
    (
        "Refraction",
        "A large cyan glass cylinder stands still on a slate floor under light moving from front to back from frame 7 to 24 with an orbit camera moving from frame 3 to 29 in a calm mood",
        {},
    ),
    (
        "Crossing",
        "A small red wooden sphere rolls behind a large white cylinder and behind a large blue cube from right to left pausing from frame 14 to 18 on an oak floor with a smooth tracking camera",
        {},
    ),
    (
        "Rebound",
        "A medium yellow wooden sphere bounces right with a 63 percent rebound on a stone floor with a dolly in camera moving from frame 8 to 27",
        dict(spin=True),
    ),
    (
        "Reflection",
        "A large satin violet metal sphere stands still on a slate floor with filled sunset reflections with an arc camera moving from frame 4 to 30",
        {},
    ),
    (
        "Handoff",
        "A blue wooden ball rolls clockwise around a large yellow cylinder pausing from frame 11 to 15 with a fixed camera then cut to a tracking camera at frame 18 shifting focus from the second to the first subject from frame 8 to 22",
        dict(lens_preview=True),
    ),
    (
        "Exit",
        "A large coral plastic cone moves from centre to left with a smooth start and stop pausing from frame 6 to 10 on a stone floor under light moving from back to front from frame 3 to 26 with a pan left camera moving from frame 12 to 30 in a bright mood",
        dict(motion_blur=True),
    ),
)


def run(root, out, res, device):
    dest = out / res
    dest.mkdir(parents=True)
    scores = []
    samples = []
    stride = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
    with io.get_writer(dest / "reel.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (name, prompt, options) in enumerate(SCENES):
            folder = dest / str(i)
            started = time.perf_counter()
            info = take(
                prompt, folder, weights=root, resolution=res, device=device, buffers=True, **options
            )
            elapsed = time.perf_counter() - started
            clip = folder / "take.mp4"
            score = compare(root, clip, device)
            with np.load(folder / "take.npz") as data:
                ids = data["instance_id"]
                depth = data["range_world"]
                assert np.isfinite(depth[ids > 0]).all() and (depth[ids > 0] > 0).all()
                visible = [(ids == o.identity).any((1, 2)) for o in parse(prompt).objects]
                assert all(mask.any() for mask in visible)
                hidden = [(np.flatnonzero(~mask) + 1).tolist() for mask in visible]
            with io.get_reader(clip) as reader:
                frames = np.stack([frame for frame in reader])
            assert frames.shape == (32, *reversed(RESOLUTIONS[res]), 3)
            assert not np.array_equal(frames[0], frames[15])
            for frame in frames:
                writer.append_data(frame)
            samples.append(np.hstack([frames[k, ::stride, ::stride] for k in (0, 10, 16, 23, 31)]))
            score.update(
                name=name, options=options, hidden=hidden, seconds=elapsed, models=info["models"]
            )
            scores.append(score)
            print(
                res,
                name,
                round(elapsed, 2),
                hidden,
                score["subject_frames"] - score["visibility_matches"],
                flush=True,
            )
    with io.get_reader(dest / "reel.mp4") as reader:
        assert reader.count_frames() == len(SCENES) * 32
    io.imwrite(dest / "samples.png", np.vstack(samples))
    (dest / "metrics.json").write_text(json.dumps(scores, indent=2))


def recheck(root, out, res, device):
    """Evaluate a new preview against saved takes without repeating the renders."""
    folder = out / res
    target = folder / "recheck.json"
    if target.exists():
        raise FileExistsError(target)
    rows = []
    for i, (name, prompt, _) in enumerate(SCENES):
        row = compare(root, folder / str(i) / "take.mp4", device)
        assert row["prompt"] == prompt and row["resolution"] == res
        rows.append(row)
        print(
            res,
            name,
            len(row["refined_frames"]),
            row["subject_frames"] - row["visibility_matches"],
            flush=True,
        )
    with target.open("x") as f:
        json.dump(rows, f, indent=2)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--recheck", action="store_true", help="Compare drafts to completed takes")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for _, prompt, opts in SCENES:
        parse(prompt, spin=opts.get("spin", False)).stage_settings()
    for res in args.resolution:
        (recheck if args.recheck else run)(args.root, args.out, res, args.device)
