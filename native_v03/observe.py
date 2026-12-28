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


def inspect(weights, clip, color, out, device):
    model = load_observer(weights, device)
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        with io.get_writer(
            out / "masks.mp4", fps=fps, codec="libx264", quality=9, macro_block_size=1
        ) as writer:
            frames = deque()

            def flush():
                masks = estimate(model, list(frames), color)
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
                    writer.append_data(np.concatenate([frame, marked], axis=1))

            for frame in reader:
                if frame.shape != (256, 256, 3):
                    raise ValueError("Expected 256 by 256 native RGB clips")
                frames.append(frame)
                if len(frames) == 8:
                    flush()
            if frames:
                flush()
    report = dict(color=color, fps=fps, frames=rows)
    (out / "visibility.json").write_text(json.dumps(report, indent=2))
    print(color, "visible", sum(row["visible"] for row in rows), "of", len(rows), "frames")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("clip", type=Path)
    parser.add_argument("color", choices=COLORS)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    inspect(**vars(parser.parse_args()))
