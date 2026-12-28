"""Perspective camera and identity benchmarks with decoded-video checks."""

import argparse
import json
import math
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from camera import Camera, Object, render
from learn import load_field

RED = (1.0, 0.11, 0.035)
CYAN = (0.03, 0.8, 1.0)
SHOTS = ("truck", "tracking", "occlusion", "dolly", "orbit", "pan")


def stage(name, t):
    u = t * t * (3 - 2 * t)
    if name == "truck":
        x = u - 0.5
        return Camera((x, 1.1, 6), (x, 1.1, 0)), [
            Object(1, "sphere", (-0.64, 0.36, 1.4), 0.36, RED),
            Object(2, "sphere", (0.88, 0.54, -1.5), 0.54, CYAN),
        ]
    if name == "tracking":
        x = 3.6 * t - 1.8
        return Camera((x, 1.45, 5.0), (x, 0.46, 0)), [
            Object(1, "sphere", (x, 0.46, 0), 0.46, RED),
            Object(2, "cylinder", (1.5, 0.56, -2.0), 0.56, CYAN),
        ]
    if name == "occlusion":
        return Camera((0.0, 1.1, 6), (0.0, 0.52, 0)), [
            Object(1, "sphere", (3.8 * t - 1.9, 0.37, -0.65), 0.37, RED),
            Object(2, "cube", (0, 0.62, 0.72), 0.62, CYAN),
        ]
    if name == "dolly":
        return Camera((0, 0.55, 7 - 3 * u), (0, 0.55, 0)), [
            Object(1, "sphere", (0, 0.55, 0), 0.55, RED)
        ]
    if name == "pan":
        return Camera((0, 1.25, 6), (2 * u - 1, 0.55, 0)), [
            Object(1, "sphere", (0, 0.55, 0), 0.55, RED)
        ]
    if name == "orbit":
        angle = (u - 0.5) * math.pi * 0.85
        return Camera((4.7 * math.sin(angle), 2.5, 4.7 * math.cos(angle)), (0, 0.6, 0)), [
            Object(1, "cube", (-0.65, 0.45, 0.05), 0.45, RED, "wood", 0.25),
            Object(2, "cone", (0.65, 0.64, -0.15), 0.64, CYAN),
        ]
    raise ValueError(name)


def measure(frames):
    r, g, b = frames.astype(float).transpose(3, 0, 1, 2)
    rows = []
    for mask in [r - b > 55, (g - r > 55) & (b - r > 55)]:
        counts = mask.sum(axis=(1, 2))
        x = (mask.sum(axis=1) @ (np.arange(mask.shape[2]) + 0.5)) / np.maximum(counts, 1)
        rows.append((x, counts))
    return rows


def verify(out):
    results = {}
    preview = []
    for shot in SHOTS:
        frames = np.asarray(io.mimread(out / (shot + ".mp4")))
        assert frames.shape == (32, 256, 256, 3)
        preview.append(np.hstack(frames[[0, 8, 16, 24, 31]]))
        (x, a), (far, b) = measure(frames)
        if shot == "truck":
            # Magnification for a sphere centre projected as a point; allow finite radius.
            focal = 128 / math.tan(math.radians(21))
            errors = []
            for row, z in [(x, 1.4), (far, -1.5)]:
                errors.append(abs(row[0] - row[-1] - focal / (6 - z)))
            results[shot] = [x[0] - x[-1], far[0] - far[-1], max(errors)]
            assert a.min() > 850 and b.min() > 850 and max(errors) < 2
        elif shot == "tracking":
            results[shot] = abs(x - 128).max()
            assert a.min() > 1000 and results[shot] < 2
        elif shot == "occlusion":
            hidden = np.where(a < 4)[0]
            results[shot] = dict(hidden=hidden.tolist(), area_ratio=a[-1] / a[0])
            assert len(hidden) >= 4 and np.all(np.diff(hidden) == 1)
            assert a[0] > 800 and a[-1] > 800 and b.min() > 3000
            assert x[0] < 55 and x[-1] > 200 and 0.94 < a[-1] / a[0] < 1.06
            assert np.min(np.diff(x[a > 200])) >= -1
        elif shot == "dolly":
            ratio = a[-1] / a[0]
            results[shot] = ratio
            assert abs(ratio - ((7**2 - 0.55**2) / (4**2 - 0.55**2))) < 0.1
        elif shot == "pan":
            results[shot] = x[0] - x[-1]
            assert results[shot] > 90 and np.max(np.diff(x)) < 1
        elif shot == "orbit":
            assert np.abs(frames[0].astype(float) - frames[-1]).mean() > 5
    io.imwrite(out / "camera.png", np.vstack(preview))
    print(results)
    (out / "measured.json").write_text(json.dumps(results, indent=2))


def demo(weights, out, device):
    model = load_field(weights, device)
    out.mkdir(exist_ok=True, parents=True)
    for key in SHOTS:
        images = []
        for i in range(32):
            cam, entities = stage(key, i / 31)
            rgb, ids, depth = render(model, cam, entities)
            images.append(rgb)
        video = torch.stack(images).mul(255).round().byte().cpu().numpy()
        io.mimwrite(out / (key + ".mp4"), video, fps=16, codec="libx264", quality=9)
        print(key, flush=True)
    verify(out)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    demo(**vars(p.parse_args()))
