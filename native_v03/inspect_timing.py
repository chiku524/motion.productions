"""Fit timing from decoded RGB for one visible horizontal subject in a fixed shot."""

import argparse
from functools import lru_cache
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import CONTROLS, RESOLUTIONS, travel_progress
from shape_net import classify, load_shapes


@lru_cache(maxsize=3)
def library(n):
    """All permitted pause intervals and easing curves at the native frame rate."""
    if n not in CONTROLS["frames"].values():
        raise ValueError("Use a native clip of 24, 32 or 64 frames")
    holds = [None] + [(a, b) for a in range(2, n) for b in range(a + 1, min(n, a + n // 2))]
    names = [
        (pause, ease) for pause in holds for ease in ("linear", "start", "stop", "start and stop")
    ]
    ticks = np.array(
        [[travel_progress(i, n, ease, pause) for i in range(n)] for pause, ease in names]
    )
    centered = ticks - ticks.mean(1, keepdims=True)
    return names, centered / np.linalg.norm(centered, axis=1, keepdims=True)


def fit(masks):
    """Estimate timing without the shot plan, source labels or requested interval."""
    if masks.ndim != 3 or masks.dtype != np.bool_:
        raise ValueError("Expected a sequence of binary masks")
    n, h, w = masks.shape
    names, basis = library(n)
    scale = h / 256
    area = masks.sum((1, 2))
    if area.min() < max(40 * scale**2, 0.65 * area.max()):
        return None
    columns = masks.sum(1)
    # A clear gap with substantial foreground on each side contradicts
    # the single convex subject assumption, even if the total area is stable.
    left = columns.cumsum(1)
    smaller = np.minimum(left, area[:, None] - left)
    split = ((columns == 0) & (smaller > 0.02 * area[:, None])).any(1)
    if split.sum() >= 2:
        return None
    x = (columns @ (np.arange(w) + 0.5)) / area
    y = (masks.sum(2) @ (np.arange(h) + 0.5)) / area
    if np.ptp(y) > 6 * scale or abs(x[-1] - x[0]) < 40 * scale:
        return None
    centered = x - x.mean()
    residual = (basis @ centered)[:, None] * basis - centered
    rmse = np.sqrt((residual**2).mean(1))
    baseline = int(rmse[:4].argmin())
    best = int(rmse.argmin())
    # Require a visible improvement over the best uninterrupted fit.
    if rmse[baseline] - rmse[best] < 0.45 * scale:
        best = baseline
    if rmse[best] > 2 * scale or np.abs(residual[best]).max() > 5 * scale:
        return None
    pause, easing = names[best]
    return dict(
        direction="right" if x[-1] > x[0] else "left",
        easing=easing,
        pause_frames=pause,
        rmse_px=float(rmse[best]),
        continuous_rmse_px=float(rmse[baseline]),
        observed_x=x.tolist(),
        fitted_x=(x + residual[best]).tolist(),
    )


def floor_stability(video):
    """Minimum per-frame median similarity of the visible native floor band."""
    n, h, _, _ = video.shape
    strip = video[:, int(0.85 * h) :].mean(3, dtype=np.float32)
    strip -= strip.mean(2, keepdims=True)
    detail = np.clip(strip, -10, 10).reshape(n, -1)
    detail /= np.maximum(np.linalg.norm(detail, axis=1, keepdims=True), 1e-5)
    # Checking every frame catches cuts even at the very end of the shot.
    return float(np.min(np.median(detail @ detail.T, axis=0)))


def inspect(model, video):
    stability = floor_stability(video)
    if stability < 0.8:
        return dict(timing=None, floor_stability=stability, reason="Unstable or unclear floor")
    return dict(timing=fit(classify(model, video) > 0), floor_stability=stability)


def read(clip):
    frames = []
    with io.get_reader(clip) as reader:
        for f in reader:
            if len(frames) >= 64 or f.shape[1::-1] not in RESOLUTIONS.values():
                raise ValueError("Use a short native video at a supported resolution")
            frames.append(f)
    if len(frames) not in CONTROLS["frames"].values():
        raise ValueError("Use a native clip of 24, 32 or 64 frames")
    return np.stack(frames)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("clip", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    frames = read(args.clip)
    model = load_shapes(args.weights, args.device)
    print(json.dumps(inspect(model, frames), indent=2))
