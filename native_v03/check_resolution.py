"""Validate widened lenses with matched 32-frame exports and projected sphere positions."""

import argparse
import json
import math
from pathlib import Path
import random
import time

import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from camera import Camera
from direct import export, RESOLUTIONS
from learn import load_field


def prompts(seed):
    rng = random.Random(seed)
    for camera in ("fixed", "tracking", "truck left", "dolly in", "pan right", "truck right"):
        action = rng.choice(("moves left", "moves right", "bounces left", "bounces right"))
        finish = rng.choice(("rubber", "plastic"))
        light = rng.choice(("from the left", "from the right", "moving from right to left"))
        yield f"a red {finish} sphere {action} under light {light} with a {camera} camera"


def measure(path, width, height):
    video = np.asarray(io.mimread(path))
    assert video.shape == (32, height, width, 3)
    meta = json.loads(path.with_suffix(".json").read_text())
    r, g, b = video.astype(np.int16).transpose(3, 0, 1, 2)
    masks = r - np.maximum(g, b) > 40
    errors = []
    overlaps = []
    for mask, row in zip(masks, meta["frames"], strict=True):
        y, x = np.nonzero(mask)
        assert (
            len(x) > 150
            and x.min() > 0
            and x.max() < width - 1
            and y.min() > 0
            and y.max() < height - 1
        )
        cam = row["camera"]
        obj = row["objects"][0]
        f = height / (2 * math.tan(math.radians(cam["fov"] / 2)))
        axis = np.subtract(cam["target"], cam["eye"])
        axis /= np.linalg.norm(axis)
        right = np.cross(axis, [0, 1, 0])
        right /= np.linalg.norm(right)
        up = np.cross(right, axis)
        d = np.subtract(obj["center"], cam["eye"])
        z = d @ axis
        # Compare the decoded outline with a ray/sphere intersection, independent of the fitted field.
        dy, dx = np.ogrid[:height, :width]
        u = (dx + 0.5 - width / 2) / f
        v = (height / 2 - dy - 0.5) / f
        dot = u * (d @ right) + v * (d @ up) + z
        expected = (dot > 0) & (dot**2 >= (1 + u * u + v * v) * (d @ d - obj["radius"] ** 2))
        iy, ix = np.nonzero(expected)
        errors.append(math.hypot(x.mean() - ix.mean(), y.mean() - iy.mean()))
        overlaps.append((mask & expected).sum() / (mask | expected).sum())
    return dict(mean_px=float(np.mean(errors)), max_px=max(errors), iou=float(np.mean(overlaps)))


def run(args):
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    cuda = torch.device(args.device).type == "cuda"
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    for label in args.resolutions:
        w, h = RESOLUTIONS[label]
        rays = Camera().rays((w, h), "cpu")[1]
        assert torch.equal(rays[:, (w - h) // 2 : (w + h) // 2], Camera().rays(h, "cpu")[1])
        group = []
        export(
            model,
            "a yellow sphere moves left",
            args.out / f"{label}-warmup.mp4",
            quality="studio",
            response=response,
            resolution=label,
        )
        for i, prompt in enumerate(prompts(args.seed)):
            path = args.out / f"{label}-{i}.mp4"
            if cuda:
                torch.cuda.synchronize()
                torch.cuda.reset_peak_memory_stats()
            start = time.perf_counter()
            export(model, prompt, path, quality="studio", response=response, resolution=label)
            if cuda:
                torch.cuda.synchronize()
            seconds = time.perf_counter() - start
            peak = torch.cuda.max_memory_allocated() / 2**20 if cuda else None
            row = dict(
                prompt=prompt,
                resolution=label,
                seconds=seconds,
                peak_mib=peak,
                **measure(path, w, h),
            )
            row["passed"] = row["iou"] >= 0.92 and row["max_px"] <= 2
            group.append(row)
        rows.extend(group)
        passed = sum(r["passed"] for r in group)
        print(
            label,
            passed,
            "of",
            len(group),
            "seconds per pass",
            sum(r["seconds"] for r in group) / max(1, passed),
            "peak MiB",
            max(r["peak_mib"] for r in group) if cuda else None,
            "mean IoU",
            np.mean([r["iou"] for r in group]),
            "max px",
            max(r["max_px"] for r in group),
            flush=True,
        )
        (args.out / "results.json").write_text(json.dumps(rows, indent=2))
        if passed != len(group):
            raise AssertionError("Inspect failed shots before increasing resolution")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--seed", type=int, default=66291)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolutions", nargs="+", choices=RESOLUTIONS, default=list(RESOLUTIONS))
    torch.set_num_threads(4)
    run(p.parse_args())
