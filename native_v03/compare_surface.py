"""Measure motion sampling against a denser pixel grid and compare renderer timings."""

from pathlib import Path
import argparse
import json
import time
import imageio.v2 as io
import numpy as np
import torch
from learn import load_field
from camera import Camera, Object, render
from appearance import load_response
from direct import timeline, parse, export, RESOLUTIONS
from surface import disk_directions, key_visibility
from torch.nn.functional import normalize


@torch.inference_mode()
def shadow_clips(model, response, out, resolution):
    out.mkdir(parents=True, exist_ok=False)
    w, h = RESOLUTIONS[resolution]
    prompts = [
        "a large red sphere passes in front of a large cyan cube",
        "a small green ball passes behind a large yellow cube under light from the right",
        "a large blue sphere passes behind a large coral cylinder with a tracking camera",
        "a medium yellow sphere passes behind a large green glass cube",
        "a large coral cube passes in front of a large blue cylinder under light moving from left to right",
        "a large yellow cube passes behind a large red cone then cut to a tracking camera at frame 18",
    ]
    rows = []
    # Warm both paths before timing rendering, video encoding and metadata.
    for enabled in (False, True):
        export(
            model,
            prompts[0],
            out / f"warm-{enabled}.mp4",
            response=response,
            quality="studio",
            resolution=resolution,
            object_shadows=enabled,
        )
    cuda = next(model.parameters()).is_cuda
    with io.get_writer(out / "comparison.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, prompt in enumerate(prompts):
            row = dict(prompt=prompt)
            clips = {}
            states = []
            for enabled in (False, True) if i % 2 == 0 else (True, False):
                label = "both" if enabled else "floor"
                path = out / f"{i}-{label}.mp4"
                if cuda:
                    torch.cuda.synchronize()
                    torch.cuda.reset_peak_memory_stats()
                start = time.perf_counter()
                export(
                    model,
                    prompt,
                    path,
                    response=response,
                    quality="studio",
                    resolution=resolution,
                    object_shadows=enabled,
                )
                if cuda:
                    torch.cuda.synchronize()
                    row[label + "_MiB"] = torch.cuda.max_memory_allocated() / 2**20
                row[label + "_seconds"] = time.perf_counter() - start
                states.append(json.loads(path.with_suffix(".json").read_text())["frames"])
                clips[label] = np.asarray(io.mimread(path))
                assert clips[label].shape == (32, h, w, 3)
            assert states[0] == states[1]
            changed = 0
            for a, b in zip(clips["floor"], clips["both"], strict=True):
                delta = np.maximum(a.astype(np.int16) - b, 0)
                changed += int((delta.max(-1) > 20).sum())
                writer.append_data(np.hstack([a, b, (delta * 4).clip(0, 255).astype(np.uint8)]))
            row["darker_pixels"] = changed
            assert changed > 0, prompt
            rows.append(row)
            print(row, flush=True)
    return rows


@torch.inference_mode()
def shadow_sampling(model):
    """Moving occluders over a receiver plane, against independent grid quadrature."""
    device = next(model.parameters()).device
    key = normalize(torch.tensor([0.27, 0.91, 0.34], device=device), dim=0)
    tangent = normalize(torch.linalg.cross(key, key.new_tensor([0.0, 0.0, 1.0])), dim=0)
    up = torch.linalg.cross(key, tangent)
    grid = (torch.arange(36, device=device) + 0.5) / 18 - 1
    xy = torch.cartesian_prod(grid, grid)
    xy = 0.11 * xy[xy.square().sum(-1) < 1]
    reference = normalize(key + xy[:, :1] * tangent + xy[:, 1:] * up, dim=-1)
    patterns = [disk_directions(key, k) for k in [13, 37, 61]] + [reference]
    u, v = torch.cartesian_prod(
        torch.linspace(-1.2, 1.2, 64, device=device), torch.linspace(-0.7, 0.7, 19, device=device)
    ).unbind(1)
    points = torch.stack([u, u * 0, v], 1)
    result = {}
    for shape in ("sphere", "cube", "cylinder", "cone"):
        frames = []
        for i in range(24):
            obj = Object(
                1,
                shape,
                (0.12 + 0.021 * i, 1.27, 0.42),
                0.39,
                (1.0, 1.0, 1.0),
                yaw=0.21,
                pitch=-0.15,
            )
            frames.append(
                torch.stack(
                    [
                        key_visibility(model, [obj], points, pattern).squeeze(-1)
                        for pattern in patterns
                    ]
                )
            )
        values = torch.stack(frames)
        delta = values[:, :3] - values[:, 3:]
        edge = (values[:, 3] > 0) & (values[:, 3] < 1)
        mae = delta.transpose(1, 2)[edge].abs().mean(0)
        change = delta.diff(dim=0).transpose(1, 2)[edge[1:] | edge[:-1]].abs().mean(0)
        result[shape] = dict(visibility_mae=mae.tolist(), motion_mae=change.tolist())
    return dict(samples=[13, 37, 61], reference_rays=len(reference), shapes=result)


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
    parser.add_argument("--object-shadows", action="store_true")
    parser.add_argument("--clips", type=Path)
    parser.add_argument("--resolution", choices=RESOLUTIONS, default="256x256")
    args = parser.parse_args()
    torch.set_num_threads(4)
    model = load_field(args.geometry, args.device)
    neural = load_response(args.response, args.device)
    report = (
        shadow_sampling(model)
        if args.object_shadows
        else dict(sampling=sampling(model), timing=timing(model, neural))
    )
    if args.clips:
        report["clips"] = shadow_clips(model, neural, args.clips, args.resolution)
    print(report if not args.clips else "Clip comparison complete")
    args.output.write_text(json.dumps(report, indent=2))
