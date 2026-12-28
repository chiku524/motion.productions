"""Compare studio grain with the analytic teacher before compression."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from camera import render
from direct import parse, timeline, RESOLUTIONS
from grain import load_texture, WoodResponse
from learn import load_field

CASES = [
    "a large orange wooden ball rolls right with a tracking camera",
    "a small yellow wooden sphere rolls left",
    "a red wooden sphere rolls from right to centre with a smooth start and stop under light moving from left to right",
    "a blue wooden cube passes behind a large green glass sphere",
]


@torch.inference_mode()
def compare(model, texture, path, resolution):
    width, height = RESOLUTIONS[resolution]
    results = []
    movie = path / f"{resolution}.mp4"
    with io.get_writer(movie, fps=16, codec="libx264", quality=9) as writer:
        for prompt in CASES:
            plan = parse(prompt)
            rows = []
            previous = None
            for i, (camera, objects) in enumerate(timeline(plan)):
                options = dict(
                    size=(width * 2, height * 2),
                    light=plan.light_at(i),
                    fast=True,
                    shadows=True,
                    object_shadows=True,
                )
                ref, ids, z = render(model, camera, objects, **options)
                learned, labels, depth = render(model, camera, objects, response=texture, **options)
                assert torch.equal(labels, ids) and torch.equal(z, depth)
                mask = (ids != 0).view(height, 2, width, 2).any((1, 3))
                frames = torch.stack([ref, learned]).view(2, height, 2, width, 2, 3).mean((2, 4))
                diff = frames[1] - frames[0]
                panels = torch.cat([*frames, diff.abs() * 64], 1)
                writer.append_data(panels.clamp(0, 1).mul(255).round().byte().cpu().numpy())
                row = [diff[mask].abs().mean()]
                if previous is not None:
                    old, m = previous
                    row.append((diff - old)[mask & m].abs().mean())
                rows.append(row)
                previous = diff, mask
            assert len(rows) == 32
            mae = torch.stack([r[0] for r in rows]).mean().item()
            delta = torch.stack([r[1] for r in rows[1:]]).mean().item()
            assert mae < 0.002 and delta < 0.003
            results.append(dict(prompt=prompt, mae=mae, delta_mae=delta))
            print(resolution, results[-1], flush=True)
    with io.get_reader(movie) as reader:
        assert reader.count_frames() == 32 * len(CASES)
        io.imwrite(
            movie.with_suffix(".png"),
            np.vstack([reader.get_data(i * 32 + 14) for i in range(len(CASES))]),
        )
    movie.with_suffix(".json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("texture", type=Path)
    parser.add_argument("path", type=Path)
    parser.add_argument("--device", default="cuda")
    args = parser.parse_args()
    args.path.mkdir(parents=True)
    model = load_field(args.geometry, args.device)
    texture = WoodResponse(load_texture(args.texture, args.device))
    for resolution in RESOLUTIONS:
        compare(model, texture, args.path, resolution)
