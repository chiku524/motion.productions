"""Run native two-box reference matching on a decoded clip."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
from torch.nn import functional as F

from matcher import load, load_shapes, raster

COLOURS = np.array([[0, 0, 0], [52, 239, 190], [255, 174, 64]], np.uint8)


@torch.inference_mode()
def match(observer, model, video, boxes):
    """Box order establishes IDs. Each frame queries the same reference bank."""
    if (
        video.ndim != 4
        or video.shape[-1] != 3
        or video.dtype != np.uint8
        or not 1 <= len(video) <= 64
    ):
        raise ValueError("Expected 1 to 64 decoded RGB frames")
    _, h, w, _ = video.shape
    size = (96, 8 * round(12 * w / h))
    device = next(model.parameters()).device
    reference = F.interpolate(raster(boxes, h, w, device)[None], size=size, mode="area")
    outputs = []
    for i in range(0, len(video), 8):
        x = (
            torch.tensor(video[i : i + 8], device=device, dtype=torch.float32).permute(0, 3, 1, 2)
            / 255
        )
        x = F.interpolate(x, size=size, mode="area")
        x = torch.cat([x, observer.mask(x).sigmoid()], 1)
        pixels = model.embed(x)
        if not i:
            vectors = model.encode(pixels[:1], x[:1], reference)
        logits = model.predict(x, pixels, vectors)
        outputs.append(
            F.interpolate(logits, size=(h, w), mode="bilinear").argmax(1).byte().cpu().numpy()
        )
    return np.concatenate(outputs)


def overlay(frame, labels):
    return np.where(labels[:, :, None] > 0, COLOURS[labels], frame // 3)


def run(root, weights, clip, out, box, device):
    frames = []
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        for frame in reader:
            if len(frames) >= 64 or frame.shape[:2] not in ((256, 256), (288, 512), (480, 832)):
                raise ValueError("Expected at most 64 native frames")
            frames.append(frame)
    video = np.stack(frames)
    labels = match(
        load_shapes(root / "semantic-mixed/shapes.pt", device), load(weights, device), video, box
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
    (out / "tracks.json").write_text(json.dumps(dict(boxes=box, frames=records), indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "weights", "clip", "out"):
        p.add_argument(key, type=Path)
    p.add_argument("--box", nargs=4, type=int, action="append", required=True)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
