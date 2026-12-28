"""Check rough metal against numerical lighting integration at all native sizes."""

import argparse
from pathlib import Path
import json
import imageio.v2 as io
import numpy as np
import torch
from camera import render
from direct import RESOLUTIONS, parse, timeline
from learn import load_field
from reflection import MetalResponse, disk, load_reflection, target

CASES = (
    ("a large yellow metal sphere stands still with an orbit camera", 0.09),
    ("a large purple metal cylinder moves right under light moving from left to right", 0.32),
    ("a large teal metal cube stands still with an orbit camera", 0.185),
    ("a large red metal cone stands still with a dolly in camera", 0.43),
)


@torch.inference_mode()
def compare(model, reflection, path, device):
    path.mkdir(parents=True)
    points = disk(512, device)

    def integral(ray, w):
        return torch.cat(
            [
                target(a, b, points, 0.232)
                for a, b in zip(ray.split(2048), w.split(2048), strict=True)
            ]
        )

    results = []
    for size, wh in RESOLUTIONS.items():
        movie = path / f"{size}.mp4"
        with io.get_writer(movie, fps=16, quality=9, codec="libx264") as writer:
            for prompt, width in CASES:
                plan = parse(prompt)
                errors = []
                for i, (cam, objects) in enumerate(timeline(plan)):
                    args = dict(size=wh, fast=True, light=plan.light_at(i))
                    sharp, labels, z = render(model, cam, objects, **args)
                    panels = [sharp]
                    for f in (integral, reflection):
                        rgb, ids, depth = render(
                            model, cam, objects, response=MetalResponse(f, width), **args
                        )
                        assert torch.equal(z, depth) and torch.equal(labels, ids)
                        panels.append(rgb)
                    error = (panels[-1] - panels[1]).abs()
                    mask = labels != 0
                    errors.append(
                        torch.stack([(sharp - panels[1]).abs()[mask].mean(), error[mask].mean()])
                    )
                    video = torch.cat([*panels, 32 * error], dim=1).clamp(0, 1)
                    writer.append_data(video.mul(255).round().byte().cpu().numpy())
                sharp, learned = torch.stack(errors).mean(0).tolist()
                row = dict(size=size, prompt=prompt, width=width, sharp=sharp, learned=learned)
                results.append(row)
                print(row, flush=True)
                assert learned < 0.005 and learned < sharp
        with io.get_reader(movie) as reader:
            assert reader.count_frames() == 32 * len(CASES)
            io.imwrite(
                movie.with_suffix(".png"),
                np.vstack([reader.get_data(i * 32 + 12) for i in range(len(CASES))]),
            )
        (path / "results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("geometry", type=Path)
    p.add_argument("weights", type=Path)
    p.add_argument("path", type=Path)
    p.add_argument("--device", default="cuda")
    args = p.parse_args()
    compare(
        load_field(args.geometry, args.device),
        load_reflection(args.weights, args.device),
        args.path,
        args.device,
    )
