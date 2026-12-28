"""Paired sharp metal reflection checks. Each reel shows off, on, and 4x difference."""

from pathlib import Path
import json
import sys
import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from camera import render_sequence
from direct import parse, timeline
from learn import load_field


@torch.inference_mode()
def compare(field, response, folder, size):
    w, h = size
    name = f"{w}x{h}"
    path = folder / f"{name}.mp4"
    settings = dict(response=response, fast=True, shadows=True, object_shadows=True)
    rows = []
    with io.get_writer(path, fps=16, quality=9, codec="libx264") as writer:
        for shape, camera in zip(
            ("sphere", "cylinder", "cube", "cone"),
            ("", "", " with a tracking camera", " with a tracking camera"),
        ):
            prompt = f"a medium red ball passes in front of a large white metal {shape}" + camera
            plan = parse(prompt)
            frames = list(timeline(plan, aspect=w / h))
            args = field, frames, size, plan.light
            counts = []
            for (a, i, d), (b, j, e) in zip(
                render_sequence(*args, **settings),
                render_sequence(*args, object_reflections=True, **settings),
                strict=True,
            ):
                assert torch.equal(i, j) and torch.equal(d, e) and torch.isfinite(b).all()
                diff = (a - b).abs()
                changed = diff.amax(-1) > 1 / 255
                assert not (diff[i != frames[0][1][1].identity] != 0).any()
                counts.append(int(changed.sum()))
                writer.append_data(
                    torch.cat([a, b, 4 * diff], 1).clamp(0, 1).mul(255).round().byte().cpu().numpy()
                )
            assert len(counts) == 32 and max(counts) > 0
            rows.append(dict(prompt=prompt, changed_pixels=counts))
    samples = []
    previous = None
    with io.get_reader(path) as reader:
        for n, frame in enumerate(reader):
            assert frame.shape == (h, 3 * w, 3)
            row = rows[n // 32]
            patch = frame[:, 2 * w :].astype(float)
            if n % 32 == np.argmax(row["changed_pixels"]):
                samples.append(frame)
                assert patch.max() > 30
            if n % 32:
                row["motion"] = max(row.get("motion", 0), float(np.abs(previous - patch).mean()))
            previous = patch
    assert n == 127 and all(row["motion"] > 0.001 for row in rows)
    io.imwrite(folder / f"{name}.png", np.vstack(samples))
    print(
        name,
        [
            (
                max(r["changed_pixels"]),
                sum(x > 0 for x in r["changed_pixels"]),
                round(r["motion"], 3),
            )
            for r in rows
        ],
        flush=True,
    )
    return rows


if __name__ == "__main__":
    field_path, response_path, folder = map(Path, sys.argv[1:])
    folder.mkdir()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    field = load_field(field_path, device)
    response = load_response(response_path, device)
    results = {
        str(size): compare(field, response, folder, size)
        for size in [(256, 256), (512, 288), (832, 480)]
    }
    (folder / "metrics.json").write_text(json.dumps(results, indent=2))
    if device == "cuda":
        print("Peak allocated MiB", torch.cuda.max_memory_allocated() / 2**20)
