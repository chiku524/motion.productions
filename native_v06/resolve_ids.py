"""Assign native foreground pixels to two references using across-frame evidence."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
from torch.nn import functional as F

from trajectory_net import CHANNELS, VERSION, Stage, features, frozen
from identify import overlay


def restore(file, device):
    state = torch.load(file, map_location="cpu", weights_only=True)
    if state["version"] != VERSION:
        raise ValueError("Invalid trajectory checkpoint")
    net = Stage(CHANNELS, 2)
    net.load_state_dict(state["model"])
    return net.to(device).eval()


def trajectories(net, profile):
    # Run both reference orders and horizontal reflections symmetrically.
    swapped = profile[[1, 0, 2, 3, 4, 5, 6, 8, 7, 10, 9, 11]]
    x = torch.stack([profile, swapped])
    scores = net(torch.cat([x, x.flip(-1)]))
    votes = (scores[:2] + scores[2:].flip(-1)) * 0.5
    return ((votes[0] + votes[1].flip(0)) * 0.5).transpose(0, 1)


@torch.inference_mode()
def predict(models, net, video, boxes, *, filter_small=True):
    if video.ndim != 4 or video.shape[-1] != 3 or video.dtype != np.uint8 or len(video) != 32:
        raise ValueError("Use 32 decoded RGB frames")
    _, h, w, _ = video.shape
    if (h, w) not in ((256, 256), (480, 832)) and not (h == 288 and 0.95 <= w / h <= 2):
        raise ValueError("Unsupported native dimensions")
    device = next(net.parameters()).device
    width = 8 * round(12 * w / h)
    x = torch.tensor(video, device=device, dtype=torch.float32).permute(0, 3, 1, 2) / 255
    x = F.interpolate(x, size=(96, width), mode="area")
    scaled = []
    for box in boxes:
        if len(box) != 4 or not all(0 <= v <= s for v, s in zip(box, (w, h, w, h), strict=True)):
            raise ValueError("Invalid initial selection")
        scaled.append(
            [
                round(v * t / s)
                for v, s, t in zip(box, (w, h, w, h), (width, 96, width, 96), strict=True)
            ]
        )
    profile, logits = features(models, x, scaled)
    scores = trajectories(net, profile)
    # Use each reference's trajectory where confident. Where the two
    # overlap, recover vertical detail from the appearance matcher.
    margin = (scores[:, 0] - scores[:, 1])[:, None, None, :]
    motion = F.interpolate(margin, size=(1, w), mode="bilinear")[:, 0]
    raw = F.interpolate(logits, size=(h, w), mode="bilinear")
    appearance = raw.argmax(1)
    delta = raw[:, 1] - raw[:, 2]
    decision = motion + delta.clamp(-4, 4) * 0.30
    labels = torch.where(appearance == 0, 0, torch.where(decision > 0, 1, 2))
    if not filter_small:
        return labels.byte().cpu().numpy()
    minimum = max(4, round(12 * (h / 256) ** 2))
    for k in (1, 2):
        count = (labels == k).sum((1, 2))
        threshold = (count.float().quantile(0.85) * 0.075).clamp_min(minimum)
        labels[(count < threshold)[:, None, None] & (labels == k)] = 0
    return labels.byte().cpu().numpy()


def extrapolate(records, cuts=()):
    """Estimate position separately from the evidence that a subject is visible."""
    if any(not 2 <= c <= len(records) for c in cuts):
        raise ValueError("Cuts must be one-based frames within the clip")
    for k in range(2):
        history = []
        for t, row in enumerate(records, 1):
            if t in cuts:
                history.clear()
            prediction = None
            if len(history) >= 3 and t - history[-1][0] <= 3:
                a, b = history[0], history[-1]
                velocity = (b[1] - a[1]) / (b[0] - a[0])
                prediction = (b[1] + velocity * (t - b[0])).tolist()
            row[k]["predicted_centre"] = prediction
            if row[k]["centre"] is not None:
                history.append((t, np.asarray(row[k]["centre"])))
                history = history[-4:]
            elif history and t - history[-1][0] >= 3:
                history.clear()


def run(root, prior, weights, clip, out, box, device, cut=(), keep_small=False):
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        video = []
        for frame in reader:
            if len(video) >= 32:
                raise ValueError("Use exactly 32 frames")
            video.append(frame)
    if any(not 2 <= c <= 32 for c in cut):
        raise ValueError("Expected one-based cut frames from 2 to 32")
    labels = predict(
        frozen(root, prior, device),
        restore(weights, device),
        np.stack(video),
        box,
        filter_small=not keep_small,
    )
    out.mkdir(parents=True)
    np.savez_compressed(out / "subjects.npz", ids=labels)
    records = []
    with io.get_writer(out / "preview.mp4", fps=fps, quality=9) as writer:
        for rgb, ids in zip(video, labels, strict=True):
            writer.append_data(np.hstack([rgb, overlay(rgb, ids)]))
            row = []
            for k in (1, 2):
                y, x = np.where(ids == k)
                row.append(
                    dict(
                        id=k,
                        pixels=len(x),
                        centre=[float(x.mean()), float(y.mean())] if len(y) else None,
                    )
                )
            records.append(row)
    extrapolate(records, cut)
    (out / "tracks.json").write_text(
        json.dumps(dict(boxes=box, cuts=cut, keep_small=keep_small, frames=records), indent=2)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "prior", "weights", "clip", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--box", nargs=4, type=int, action="append", required=True)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument(
        "--cut",
        action="append",
        type=int,
        default=[],
        help="One-based cut for resetting the position forecast",
    )
    parser.add_argument(
        "--keep-small", action="store_true", help="Retain low-area masks for diagnostics"
    )
    torch.set_num_threads(4)
    run(**vars(parser.parse_args()))
