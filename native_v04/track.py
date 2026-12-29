"""Offline, shot-local tracking for a small subject passing larger obstacles."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
from torch.nn import functional as F

from role import CLASSES, load_role, load_shapes
from shape_net import classify
from inspect_shapes import PALETTE


def registration(obstacle):
    """Estimate camera translation relative to large visible foreground surfaces."""
    n, h, w = obstacle.shape
    ys, xs = np.indices((h, w))
    mass = obstacle.sum((1, 2))
    valid = mass >= max(16, 0.6 * np.median(mass))
    if valid.sum() < max(4, 0.8 * n):
        return np.zeros((n, 2), int), np.zeros_like(obstacle)
    centres = np.stack([(obstacle * axis).sum((1, 2)) / mass.clip(1) for axis in (ys, xs)], 1)
    shifts = np.rint(np.median(centres[valid], axis=0) - centres).astype(int)
    shifts[~valid] = 0

    def translate(mask, offset):
        dy, dx = offset
        result = np.roll(mask, (dy, dx), axis=(0, 1))
        if dy:
            result[: dy if dy > 0 else 0] = False
            if dy < 0:
                result[dy:] = False
        if dx:
            result[:, : dx if dx > 0 else 0] = False
            if dx < 0:
                result[:, dx:] = False
        return result

    aligned = np.stack([translate(m, s) for m, s in zip(obstacle, shifts, strict=True)])
    stable = aligned[valid].mean(0) > 0.8
    projected = np.stack([translate(stable, -s) for s in shifts])
    projected[~valid] = False
    return shifts, projected


def remember(base, mask, isolated):
    """Pool reliable, well-exposed views within this shot only."""
    counts = mask.sum((1, 2))
    clear = counts >= max(12, 0.65 * counts.max())
    if clear.sum() < 2:
        return None
    # On tiny targets the neighbouring obstacle can dominate the class.
    # Recheck the isolated silhouette before trusting the scene-wide vote.
    pooled = isolated[clear].sum(0)
    if pooled.sum() > 0 and pooled.max() >= 0.80 * pooled.sum():
        return int(pooled.argmax()) + 1
    votes = np.bincount(base[clear][mask[clear]], minlength=len(CLASSES))
    votes[0] = 0
    if not votes.sum() or votes.max() < 0.58 * votes.sum():
        return None
    return int(votes.argmax())


@torch.inference_mode()
def track(observer, role, video, cuts=(), *, compensate=True):
    base = classify(observer, video, temporal=True, cuts=cuts)
    labels = base.copy()
    target = np.zeros_like(base, bool)
    n, h, w = base.shape
    device = next(role.parameters()).device
    size = (96, max(8, 8 * round(12 * w / h)))
    probs = []
    for start in range(0, n, 8):
        x = (
            torch.as_tensor(video[start : start + 8], device=device, dtype=torch.float32).permute(
                0, 3, 1, 2
            )
            / 255
        )
        x = F.interpolate(x, size=size, mode="area")
        scores = role(torch.cat([x, observer.mask(x).sigmoid()], 1))
        probs.append(scores.softmax(1))
    probabilities = torch.cat(probs)
    boundaries = [0] + sorted(set(i - 1 for i in cuts)) + [n]
    records = []
    for shot, (a, b) in enumerate(zip(boundaries, boundaries[1:]), 1):
        p = probabilities[a:b]
        shifts, stable = registration((p[:, 2] > 0.5).cpu().numpy())
        confidence = p[:, 1]
        if compensate:
            confidence = confidence.masked_fill(torch.as_tensor(stable, device=device), 0)
        mask = (
            F.interpolate(confidence[:, None], size=(h, w), mode="bilinear")[:, 0].cpu().numpy()
            > 0.65
        )
        threshold = max(4, round(8 * (h / 256) ** 2), 0.11 * np.percentile(mask.sum((1, 2)), 90))
        mask[mask.sum((1, 2)) < threshold] = False
        target[a:b] = mask
        silhouette = confidence[:, None]
        isolated = torch.cat(
            [observer.classifier(batch).softmax(1) for batch in silhouette.split(8)]
        )
        votes = (isolated * silhouette).sum((2, 3)).cpu().numpy()
        shape = remember(base[a:b], mask, votes)
        if shape is not None:
            labels[a:b][mask] = shape
        for j, m in enumerate(mask):
            y, x = np.nonzero(m)
            dy, dx = shifts[j] * [h / size[0], w / size[1]]
            records.append(
                dict(
                    frame=a + j + 1,
                    track=shot,
                    shape=CLASSES[shape] if shape else None,
                    pixels=len(x),
                    center=[float(x.mean()), float(y.mean())] if len(x) else None,
                    aligned_center=[float(x.mean() + dx), float(y.mean() + dy)]
                    if len(x) and compensate
                    else None,
                )
            )
    return base, labels, target, records


def inspect(root, weights, clip, out, device, cut=()):
    frames = []
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        for frame in reader:
            if len(frames) >= 64 or frame.shape[:2] not in ((256, 256), (288, 512), (480, 832)):
                raise ValueError("Expected at most 64 native frames")
            frames.append(frame)
    video = np.stack(frames)
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    base, labels, target, records = track(observer, load_role(weights, device), video, cut)
    out.mkdir(parents=True)
    (out / "tracks.json").write_text(json.dumps(records, indent=2))
    np.savez_compressed(out / "tracks.npz", labels=labels, target=target)
    with io.get_writer(out / "preview.mp4", fps=fps, quality=9) as writer:
        for rgb, b, updated, m in zip(video, base, labels, target, strict=True):
            overlay = rgb // 3
            overlay[m] = [50, 255, 170]
            writer.append_data(np.hstack([rgb, PALETTE[b], PALETTE[updated], overlay]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "weights", "clip", "out"):
        p.add_argument(key, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--cut", type=int, action="append", default=[])
    torch.set_num_threads(4)
    inspect(**vars(p.parse_args()))
