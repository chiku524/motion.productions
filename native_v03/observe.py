"""Inspect an exported synthetic clip for a unique target colour, without any shot metadata."""

import argparse
from collections import deque
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from observer import COLORS, load_observer, rgb


@torch.inference_mode()
def estimate(model, video, color):
    if color not in COLORS:
        raise ValueError(f"Choose a trained colour from {COLORS}")
    device = next(model.parameters()).device
    frames = torch.tensor(np.asarray(video), device=device, dtype=torch.float32) / 255
    cue = frames.new_tensor(rgb(color))[None].expand(len(frames), -1)
    return (model(frames, cue) > 0).cpu().numpy()


def moving_pixels(video):
    """Static camera only. The subject must leave each pixel for most frames."""
    if video.ndim != 4 or not 3 <= len(video) <= 64 or video.shape[1:] != (256, 256, 3):
        raise ValueError("Expected 3 to 64 native 256 by 256 frames")
    if video.dtype != np.uint8:
        raise ValueError("Expected 8-bit RGB")
    background = np.median(video, axis=0).astype(np.int16)
    delta = np.abs(video.astype(np.int16) - background).max(axis=-1)
    changed = torch.from_numpy(delta >= 17).float()
    dense = torch.nn.functional.avg_pool2d(changed, 3, stride=1, padding=1)
    return (dense >= 0.5).numpy()


def trajectory(masks):
    """Offline linear fit for one horizontal crossing. Never fill a missing mask."""
    area = masks.sum((1, 2))
    keep = np.flatnonzero(area >= max(12, 0.75 * np.percentile(area, 90)))
    n = len(area)
    if len(keep) < 4 or np.ptp(keep) < 0.6 * (n - 1):
        return None
    points = np.array([np.argwhere(masks[i]).mean(0)[::-1] + 0.5 for i in keep])
    a, b = np.where((keep[None, :] - keep[:, None]) >= 0.4 * (n - 1))
    slope = np.median((points[b] - points[a]) / (keep[b] - keep[a])[:, None], axis=0)
    origin = np.median(points - keep[:, None] * slope, axis=0)
    support = np.linalg.norm(points - (origin + keep[:, None] * slope), axis=1) < 4
    good = keep[support]
    if len(good) < max(4, 0.6 * len(keep)) or np.ptp(good) < 0.6 * (n - 1):
        return None
    slope, origin = np.polyfit(good, points[support], 1)
    if abs(slope[0]) * (n - 1) < 40 or abs(slope[1]) * (n - 1) > 8:
        return None
    return dict(support=good.tolist(), fit_xy=(origin + np.arange(n)[:, None] * slope).tolist())


def mark_center(frame, point):
    x, y = map(int, point)
    if 5 <= x < 251 and 5 <= y < 251:
        frame[y - 5 : y + 6, x] = frame[y, x - 5 : x + 6] = [255, 170, 0]


def inspect(weights, clip, color, out, device, fixed_pass=False):
    model = load_observer(weights, device)
    fixed = None
    if fixed_pass:
        with io.get_reader(clip) as source:
            sample = []
            for image in source:
                if len(sample) >= 64 or image.shape != (256, 256, 3):
                    raise ValueError("Use short 256 by 256 native passes")
                sample.append(image)
        fixed = moving_pixels(np.asarray(sample))
        for i in range(0, len(sample), 8):
            fixed[i : i + 8] &= estimate(model, sample[i : i + 8], color)
        track = trajectory(fixed)
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        with io.get_writer(
            out / "masks.mp4", fps=fps, codec="libx264", quality=9, macro_block_size=1
        ) as writer:
            frames = deque()

            def flush():
                masks = (
                    estimate(model, list(frames), color)
                    if fixed is None
                    else fixed[len(rows) : len(rows) + len(frames)]
                )
                for mask in masks:
                    frame = frames.popleft()
                    count = int(mask.sum())
                    visible = count >= 12
                    centroid = (np.argwhere(mask).mean(0)[::-1] + 0.5).tolist() if visible else None
                    rows.append(
                        dict(index=len(rows), pixels=count, visible=visible, center_xy=centroid)
                    )
                    marked = frame.copy()
                    marked[mask] = [255, 255, 255]
                    if fixed is not None and track is not None:
                        mark_center(marked, track["fit_xy"][len(rows) - 1])
                    writer.append_data(np.concatenate([frame, marked], axis=1))

            for frame in reader if fixed is None else sample:
                if frame.shape != (256, 256, 3):
                    raise ValueError("Expected 256 by 256 native RGB clips")
                frames.append(frame)
                if len(frames) == 8:
                    flush()
            if frames:
                flush()
    report = dict(color=color, fps=fps, frames=rows, fixed_pass=fixed_pass)
    if fixed_pass:
        report["linear_track"] = track
    (out / "visibility.json").write_text(json.dumps(report, indent=2))
    print(color, "visible", sum(row["visible"] for row in rows), "of", len(rows), "frames")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("clip", type=Path)
    parser.add_argument("color", choices=COLORS)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument(
        "--fixed-pass", action="store_true", help="One moving subject crossing a fixed shot"
    )
    torch.set_num_threads(4)
    inspect(**vars(parser.parse_args()))
