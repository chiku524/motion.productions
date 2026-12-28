"""Compare ambient fill approximations with joint cosine-weighted ray visibility."""

from pathlib import Path
import argparse
import json
import imageio.v2 as io
import numpy as np
import torch
from ambient import obstruction, hemisphere, load_ambient, dense
from camera import Object
from learn import load_field
from surface import blocked_rays
from take import take


def clips(weights, out, device, resolution):
    folder = out / resolution
    folder.mkdir(parents=True)
    rows = []
    samples = []
    with io.get_writer(folder / "pairs.mp4", fps=16, quality=9, codec="libx264") as writer:
        for i, prompt in enumerate(
            (
                "A large blue rubber sphere bounces right with a high rebound",
                "A large orange wooden cube moves left under light moving from left to right",
                "A green ball rolls behind a large white metal cylinder with a tracking camera",
                "A medium red wooden sphere rolls clockwise around a large yellow cone",
            )
        ):
            times = []
            paths = []
            for enabled in (False, True):
                dst = folder / f"{i}-{int(enabled)}"
                info = take(
                    prompt,
                    dst,
                    weights=weights,
                    device=device,
                    resolution=resolution,
                    buffers=True,
                    ambient=enabled,
                    object_reflections=i == 2,
                )
                paths.append(dst / "take.mp4")
                times.append(info["load_and_render_seconds"])
            a, b = paths
            with np.load(a.with_suffix(".npz")) as x, np.load(b.with_suffix(".npz")) as y:
                assert all(np.array_equal(x[k], y[k]) for k in x.files)
            ma = []
            with io.get_reader(a) as x, io.get_reader(b) as y:
                for j, (base, ao) in enumerate(zip(x, y, strict=True)):
                    diff = base.astype(float) - ao
                    ma.append(float(diff.mean()))
                    panel = np.hstack([base, ao, np.clip(diff * 12, 0, 255).astype(np.uint8)])
                    writer.append_data(panel)
                    if j == (11 if i == 0 else 8):
                        samples.append(panel)
            assert len(ma) == 32 and np.mean(ma) > 0
            rows.append(dict(prompt=prompt, times=times, darkening=ma))
            print(resolution, i, times, round(float(np.mean(ma)), 3), flush=True)
    with io.get_reader(folder / "pairs.mp4") as r:
        assert sum(1 for frame in r) == 128
    io.imwrite(folder / "review.png", np.vstack(samples))
    (folder / "metrics.json").write_text(json.dumps(rows, indent=2))


@torch.inference_mode()
def contact(field, net, device):
    """Probe both sides of a grounded silhouette at subpixel offsets."""
    result = {}
    for shape in ("cube", "cylinder", "cone"):
        points = []
        for h in (1.0, 1.0001, 1.001, 1.005, 1.015, 1.025):
            obj = Object(1, shape, (0, h, 0), 1.0, (1, 1, 1))
            angle = torch.linspace(0.001, 1.569, 37, device=device)
            dr = torch.logspace(-6, -1.5, 25, device=device)
            radius = 1 + torch.cat([-dr, dr])
            coords = torch.stack([torch.cos(angle), torch.sin(angle)], 1)
            if shape == "cube":
                coords /= coords.amax(1, keepdim=True)
            x, z = (radius[:, None, None] * coords).reshape(-1, 2).T
            world = torch.stack([x, torch.zeros_like(x), z], 1)
            target = dense(field, shape, world - world.new_tensor(obj.center), 4096, 0.917)
            points.append(
                torch.stack(
                    [
                        (obstruction(net, obj, world, f).flatten() - target).abs()
                        for f in (None, field)
                    ],
                    1,
                )
            )
        errors = torch.cat(points)
        result[shape] = dict(
            mean=errors.mean(0).tolist(),
            p99=errors.quantile(0.99, dim=0).tolist(),
            peak=errors.amax(0).tolist(),
        )
    return result


@torch.inference_mode()
def compare(field, net, device, seed):
    generator = torch.Generator(device=device).manual_seed(seed)
    rows = []
    for i in range(24):
        objects = []

        def sample():
            return torch.rand((), generator=generator, device=device).item()

        for j in range(2 + i % 2):
            shape = ("cube", "cylinder", "sphere", "cone")[(i + j) % 4]
            radius = 0.28 + sample() * 0.33
            y = radius * (1.001 + (0.4 * sample() if i % 3 == 0 else 0))
            x = (j - 0.5) * 1.65 if j < 2 else 0
            z = sample() * 0.4 if j < 2 else -1.6
            objects.append(Object(j + 1, shape, (x, y, z), radius, (1, 1, 1), yaw=sample() * 1.5))
        points = torch.rand(2048, 3, device=device, generator=generator) * 5 - 2.5
        points[:, 1] = 0.0
        rays = hemisphere(device, 2048, seed * 0.01 + i)
        union = (
            torch.stack([blocked_rays(field, obj, points, rays) for obj in objects])
            .any(0)
            .float()
            .mean(1)
        )
        probs = torch.cat([obstruction(net, obj, points, field) for obj in objects], dim=1)
        estimates = dict(
            maximum=probs.amax(1), product=1 - (1 - probs).prod(1), sum=probs.sum(1).clamp_max(1)
        )
        rows.append({k: float((v - union).abs().mean()) for k, v in estimates.items()})
    return {k: sum(row[k] for row in rows) / len(rows) for k in rows[0]}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--seed", type=int)
    mode.add_argument("--resolution")
    mode.add_argument("--contact", action="store_true")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    a = p.parse_args()
    if a.resolution:
        clips(a.weights, a.out, a.device, a.resolution)
        raise SystemExit()
    field = load_field(a.weights / "edges2/geometry.pt", a.device)
    net = load_ambient(a.weights / "ambient-edges/ambient.pt", a.device)
    result = contact(field, net, a.device) if a.contact else compare(field, net, a.device, a.seed)
    print(result)
    with a.out.open("x") as f:
        json.dump(result, f, indent=2)
