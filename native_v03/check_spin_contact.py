"""Measure angular change in decoded takes against the stationary texture control."""

import argparse
from pathlib import Path
import json

import imageio.v2 as io
import numpy as np
import torch

from camera import Camera, Object
from check_roll_pass import read_angles
from take import take
from direct import RESOLUTIONS, parse, shutter_samples
from rebound import load_controller

HELD = (
    "A medium orange wooden ball bounces right with a 55 percent rebound under light moving from right to left",
    "A large yellow wooden sphere collides with a small white wooden ball at frame 22",
)

COLLISIONS = (
    "A medium orange wooden ball collides with a medium green wooden sphere",
    "A small yellow wooden ball collides with a large white metal sphere at frame 13",
    "A large teal wooden sphere collides with a large orange wooden sphere at frame 25 with a tracking camera",
    "A medium blue rubber sphere collides with a small red wooden sphere at frame 19",
)

BOUNCES = (
    "A small yellow wooden sphere bounces right with a low rebound with a tracking camera",
    "A medium orange wooden ball bounces left with a high rebound",
    "A large white wooden ball bounces right with a 43 percent rebound with a tracking camera",
    "A red wooden ball bounces left then cut to a tracking camera at frame 17",
)


def evaluate(folder, device, weights):
    meta = json.loads((folder / "take.json").read_text())
    with io.get_reader(folder / "take.mp4") as r:
        video = np.stack([frame for frame in r])
    plan = parse(meta["prompt"], spin=meta.get("spin", False))
    controller = load_controller(weights / "rebound-timing/controller.pt") if plan.rebound else None
    rows = []
    for i, frame in enumerate(meta["frames"]):
        camera = Camera(**frame["camera"])
        objects = []
        shutter = (
            list(shutter_samples(plan, i, camera, controller=controller))
            if meta.get("motion_blur")
            else []
        )
        for index, obj in enumerate(frame["objects"]):
            if obj["material"] != "wood":
                continue
            sphere = Object(**{k: v for k, v in obj.items() if k != "roll"})
            # The reference needs camera calibration and centre, never the angle.
            exposure = [(cam, cast[index].center) for _, cam, cast in shutter]
            measured, peak = read_angles(video[i : i + 1], camera, sphere, device, exposure)
            expected = obj.get("roll", 0.0)
            error = np.angle(np.exp(1j * (measured[0] - expected)))
            objects.append(
                dict(
                    expected=expected,
                    observed=float(measured[0]),
                    error_deg=float(np.rad2deg(error)),
                    correlation=float(peak[0]),
                )
            )
        rows.append(objects)
    errors = np.abs([obj["error_deg"] for row in rows for obj in row])
    peaks = [obj["correlation"] for row in rows for obj in row]
    return (
        video,
        meta,
        dict(
            mean=float(errors.mean()),
            maximum=float(errors.max()),
            within_five=int((errors < 5).sum()),
            count=len(errors),
            min_correlation=min(peaks),
            angles=rows,
        ),
    )


def compare(weights, out, resolution, device, prompts, blur=False):
    folder = out / resolution
    folder.mkdir(parents=True)
    scores = []
    samples = []
    with io.get_writer(folder / "pairs.mp4", fps=16, quality=9, codec="libx264") as writer:
        for i, prompt in enumerate(prompts):
            clips = []
            paired = []
            for enabled in (False, True):
                dst = folder / f"{i}-{int(enabled)}"
                take(
                    prompt,
                    dst,
                    weights=weights,
                    device=device,
                    resolution=resolution,
                    spin=enabled,
                    buffers=True,
                    motion_blur=blur,
                )
                video, _, metric = evaluate(dst, device, weights)
                if metric["within_five"] != metric["count"]:
                    raise AssertionError(f"Grain orientation error over tolerance in {dst}")
                total = sum(abs(o["expected"]) for row in metric["angles"] for o in row)
                assert (total > 0) == enabled
                clips.append(video)
                paired.append(metric)
            assert len(clips[0]) == len(clips[1]) == 32
            with np.load(folder / f"{i}-0/take.npz") as a, np.load(folder / f"{i}-1/take.npz") as b:
                equal = all(np.array_equal(a[k], b[k]) for k in a.files)
            if "bounces" in prompt:
                assert equal
            for j, (base, spin) in enumerate(zip(*clips, strict=True)):
                panel = np.hstack([base, spin])
                writer.append_data(panel)
                if j == 29:
                    samples.append(panel)
            scores.append(
                dict(prompt=prompt, equal_buffers=equal, control=paired[0], spin=paired[1])
            )
            print(
                resolution,
                i,
                equal,
                [
                    (r["within_five"], r["count"], round(r["mean"], 2), round(r["maximum"], 2))
                    for r in paired
                ],
                flush=True,
            )
    with io.get_reader(folder / "pairs.mp4") as reader:
        assert reader.count_frames() == 32 * len(prompts)
    io.imwrite(folder / "review.png", np.vstack(samples))
    (folder / "metrics.json").write_text(json.dumps(scores, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    suite = p.add_mutually_exclusive_group()
    suite.add_argument("--collisions", action="store_true")
    suite.add_argument("--held", action="store_true")
    p.add_argument("--blur", action="store_true")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        compare(
            args.weights,
            args.out,
            res,
            args.device,
            HELD if args.held else COLLISIONS if args.collisions else BOUNCES,
            args.blur,
        )
