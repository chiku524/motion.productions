"""Measure motion sampling against a denser pixel grid and compare renderer timings."""

from pathlib import Path
import argparse
import json
import time
import torch
from learn import load_field
from camera import Camera, Object, render
from appearance import load_response
from direct import timeline, parse


def averaged(x, factor):
    return x.float().reshape(128, factor, 128, factor, -1).mean((1, 3))


@torch.inference_mode()
def sampling(model):
    # Follow subpixel motion across the silhouettes, without mixing in shading or shadows.
    report = {}
    for shape in ["sphere", "cylinder", "cone", "cube"]:
        previous = None
        errors = [[], []]
        temporal = [[], []]
        for i in range(32):
            cam = Camera((0.015 * i, 1.2, 4.8), (0.015 * i, 0.52, 0), 39)
            obj = Object(1, shape, (0, 0.51, 0), 0.51, (0.3, 0.48, 0.8), yaw=0.07 * i)
            masks = []
            for f in [1, 2, 4]:
                _, ids, _ = render(model, cam, [obj], 128 * f, fast=True)
                masks.append(averaged(ids, f))
            boundary = (masks[2] > 0) & (masks[2] < 1)
            diff = [m - masks[2] for m in masks[:2]]
            for j, d in enumerate(diff):
                errors[j].append(d[boundary].abs().mean())
                if previous is not None:
                    last, edge = previous
                    temporal[j].append((d - last[j])[boundary | edge].abs().mean())
            previous = diff, boundary
        report[shape] = {}
        for name, values in [("coverage", errors), ("temporal_change", temporal)]:
            before, after = [torch.stack(v).mean().item() for v in values]
            report[shape][name] = [before, after]
            assert after < before
    return report


@torch.inference_mode()
def timing(model, neural):
    shots = [
        "a red sphere bounces right",
        "a cyan cube moves left",
        "a yellow metal cylinder stands still with a dolly in camera",
        "a blue ball passes behind an orange cone",
    ]
    plans = [(cam, objs) for text in shots for cam, objs in timeline(parse(text))]
    result = {}
    for name, kwargs in [
        ("baseline", {}),
        ("fast", dict(fast=True)),
        ("studio", dict(fast=True, shadows=True)),
        ("studio_neural", dict(fast=True, shadows=True, response=neural)),
    ]:
        factor = 2 if name.startswith("studio") else 1
        if next(model.parameters()).is_cuda:
            torch.cuda.reset_peak_memory_stats()
        for cam, objs in plans[:4]:
            render(model, cam, objs, size=256 * factor, **kwargs)
        if next(model.parameters()).is_cuda:
            torch.cuda.synchronize()
        start = time.perf_counter()
        for cam, objs in plans:
            rgb, _, _ = render(model, cam, objs, size=256 * factor, **kwargs)
            if factor > 1:
                rgb = rgb.view(256, factor, 256, factor, 3).mean((1, 3))
        if rgb.is_cuda:
            torch.cuda.synchronize()
        result[name] = dict(ms_per_frame=1000 * (time.perf_counter() - start) / len(plans))
        if rgb.is_cuda:
            result[name]["max_allocated_MiB"] = torch.cuda.max_memory_allocated() / 2**20
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("geometry", type=Path)
    parser.add_argument("response", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()
    torch.set_num_threads(4)
    model = load_field(args.geometry, args.device)
    neural = load_response(args.response, args.device)
    report = dict(sampling=sampling(model), timing=timing(model, neural))
    print(report)
    args.output.write_text(json.dumps(report, indent=2))
