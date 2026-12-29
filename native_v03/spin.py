"""Measure rotation in centred, calibrated native wood sphere tracking shots."""

import argparse
import json
import math
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
import torch.nn.functional as F

from direct import CONTROLS, RESOLUTIONS
from materials import wood_grain


def coordinates(height, radius, device):
    # Invert the tracking camera's projection analytically on an ideal sphere.
    f = height / (2 * math.tan(math.radians(21)))
    dist = math.hypot(6, 1.16 - radius)
    extent = int(0.68 * radius * f / dist)
    a = (torch.arange(-extent, extent, device=device) + 0.5) / f
    y, x = torch.meshgrid(-a, a, indexing="ij")
    t = (dist - (radius**2 - (dist**2 - radius**2) * (x * x + y * y)).sqrt()) / (1 + x * x + y * y)
    up, front = y * t / radius, (dist - t) / radius
    c, s = 6 / dist, (1.16 - radius) / dist
    return torch.stack((x * t / radius, up * c + front * s, front * c - up * s), -1)


def features(patch):
    patch = patch[:, None]
    blur = F.avg_pool2d(patch, 5, 1, 2, count_include_pad=False)
    return F.normalize((patch - blur).flatten(1))


@torch.inference_mode()
def measure(video, radius, device="cpu"):
    n, h, w, channels = video.shape
    if (w, h) not in RESOLUTIONS.values() or n not in CONTROLS["frames"].values() or channels != 3:
        raise ValueError("Expected a native RGB tracking take")
    if radius not in CONTROLS["radius"].values():
        raise ValueError("Expected a registered sphere radius")
    x, y, z = coordinates(h, radius, device).unbind(-1)
    k = len(x) // 2
    crop = video[:, h // 2 - k : h // 2 + k, w // 2 - k : w // 2 + k]
    radians, peak = orientations(crop, x, y, z)
    result = dict(min_correlation=peak.min().item(), motion="unknown")
    if result["min_correlation"] < 0.5:
        return result
    return classify(np.unwrap(radians), radius, result)


@torch.inference_mode()
def orientations(crop, x, y, z):
    """Estimate wrapped angles independently, including after a gap."""
    device = x.device
    measured = features(torch.tensor(crop, device=device, dtype=torch.float32).mean(-1))
    # Contrast-normalized high frequencies suppress stain and broad illumination.
    angles = torch.arange(360, device=device).view(-1, 1, 1) * math.pi / 180
    scores = []
    # A shutter calibration supplies a stack of projected surface points.
    # Evaluate each candidate orientation at every subframe before pooling.
    if x.ndim == 3:
        angles = angles[:, None]
    for a in angles.split(60):
        c, s = a.cos(), a.sin()
        q = torch.stack([x * c + y * s, y * c - x * s, z.expand(len(a), *z.shape)], -1)
        reference = wood_grain(q).squeeze(-1)
        if x.ndim == 3:
            reference = reference.mean(1)
        if reference.shape[1:] != crop.shape[1:3]:
            reference = F.avg_pool2d(reference, 2)
        scores.append(measured @ features(reference).T)
    correlation = torch.cat(scores, 1)
    peak, index = correlation.max(1)
    # Sub-degree peak interpolation across the 0/360 seam.
    i = torch.arange(len(crop), device=device)
    left, right = correlation[i, (index - 1) % 360], correlation[i, (index + 1) % 360]
    shift = 0.5 * (right - left) / (2 * peak - left - right).clamp_min(1e-6)
    return np.deg2rad((index + shift).double().cpu().numpy()), peak.cpu().numpy()


def classify(radians, radius, result):
    # Maximum scripted speed is just over 1 rad/frame for a quick small ball.
    if np.abs(np.diff(radians)).max() > 1.1:
        return result
    arc = -radius * (radians[-1] - radians[0])
    if np.ptp(radians) >= 0.05 and (
        abs(arc) < 0.01 or (np.diff(radians) * np.sign(arc) > 0.05).any()
    ):
        return result
    motion = (
        "stationary texture"
        if np.ptp(radians) < 0.05
        else "clockwise"
        if arc > 0
        else "counterclockwise"
    )
    result.update(motion=motion, implied_travel=float(arc), radians=radians.tolist())
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("size", choices=CONTROLS["radius"])
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()
    torch.set_num_threads(4)
    print(
        json.dumps(
            measure(np.stack(io.mimread(args.clip)), CONTROLS["radius"][args.size], args.device),
            indent=2,
        )
    )
