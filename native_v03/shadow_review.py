"""Compare white-sphere responses on decoded shadow controls and real targets."""

from pathlib import Path
import argparse
import json

import imageio.v2 as io
import numpy as np
import torch

from observer import load_observer
from observe import estimate


def review(weights, source, out, device):
    rows = json.loads((source / "metrics.json").read_text())
    models = [
        load_observer(weights / k / "observer.pt", device)
        for k in ("observer-floors", "observer-pairs")
    ]
    panels = []
    shots = []
    for i, row in enumerate(rows):
        absent = row["expected"] is None and row.get("floor") == "stone"
        if not absent and row["expected"] != "white":
            continue
        folder = source / str(i)
        video = np.stack(io.mimread(folder / "take.mp4", memtest=False))
        truth = np.zeros(video.shape[:3], dtype=bool)
        if not absent:
            with np.load(folder / "take.npz") as data:
                truth = data["instance_id"] == 1
        h, w = video.shape[1:3]
        if h % 16 or w % 16:
            raise ValueError("Use a native resolution")
        # Preserve horizontal travel across frame, including shadow boundaries.
        band = slice(h // 4, h * 3 // 4)
        views = [video[:, band]]
        for model in models:
            model.inference_height = 192 if "truck" in row["prompt"] else 144
            mask = estimate(model, video, "white")
            overlay = video // 2
            overlay[mask & truth] = [0, 255, 128]
            overlay[mask & ~truth] = [255, 180, 0]
            overlay[~mask & truth] = [255, 35, 100]
            views.append(overlay[:, band])
        shots.append(
            dict(index=i, prompt=row["prompt"], floor=row["floor"], expected=row["expected"])
        )
        panels.append(np.concatenate(views, axis=2))
    if not panels:
        raise ValueError("Expected white sphere or stone controls")
    out.mkdir(parents=True)
    with io.get_writer(
        out / "white.mp4", fps=16, codec="libx264", quality=9, macro_block_size=8
    ) as writer:
        for panel in panels:
            for frame in panel:
                writer.append_data(frame)
    with io.get_reader(out / "white.mp4") as reader:
        assert reader.count_frames() == 32 * len(panels)
        samples = np.vstack([reader.get_data(i * 32 + 2)[::2, ::2] for i in range(len(panels))])
        io.imwrite(out / "review.png", samples)
    (out / "shots.json").write_text(json.dumps(shots, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cpu")
    torch.set_num_threads(4)
    review(**vars(p.parse_args()))
