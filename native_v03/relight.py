"""Paired, held-out angular and moving-view comparisons using synthetic reflection maps."""

import argparse
import json
import math
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from torch.nn.functional import normalize
from appearance import OPAQUE, load_response, sample
from camera import Camera, Object
from learn import load_field
from materials import shader, studio
from surface import fitted_hit


def softbox(ray):
    x, y, z = ray.split(1, -1)
    strip = torch.exp(-64 * (x + 0.21 * z).square()) * torch.sigmoid(12 * (y + 0.3))
    return 0.11 + strip * ray.new_tensor([3.8, 2.4, 1.2])


def sunset(ray):
    x, y, z = ray.split(1, -1)
    sky = torch.sigmoid(6 * y) * ray.new_tensor([0.23, 0.36, 0.85])
    return sky + torch.exp(-16 * (y - 0.08).square()) * (1 + x) * ray.new_tensor([1.3, 0.46, 0.21])


def overcast(ray):
    return (1.72 + 0.62 * ray[..., 1:2]) * ray.new_tensor([0.93, 1.0, 1.12])


def residual(models, environment, n, e, light, base):
    truth = torch.stack([shader(m, None, None, n, e, light, base, environment) for m in OPAQUE], -2)
    return truth, torch.stack([model(n, e, light, base, environment) - truth for model in models])


def preview(truth, delta, mask, j):
    target = truth[:, j]
    left, right = delta[:2, :, j]
    # Compress intensities for display only. Errors are in uncompressed units.
    panels = []
    for v in [target, target + left, target + right]:
        v = v.clamp_min(0)
        panels.append((v / (1 + v)).sqrt())
    panels.extend([left.abs() * 64, right.abs() * 64])
    canvas = target.new_zeros((*mask.shape, 5, 3))
    canvas[mask] = torch.stack(panels, 1)
    return canvas.transpose(1, 2).flatten(1, 2).clamp(0, 1).mul(255).round().byte().cpu().numpy()


@torch.inference_mode()
def compare(geometry, pairs, out, seed, device):
    field = load_field(geometry, device)
    paths = [path for pair in pairs for path in pair]
    models = [load_response(path, device) for path in paths]
    out.mkdir(parents=True, exist_ok=False)
    draws = sample(65536, torch.Generator(device=device).manual_seed(seed))
    report = dict(seed=seed, models=[p.parent.name for p in paths], materials=OPAQUE, results={})
    rng = np.random.default_rng(seed)
    shots = [
        (shape, rng.uniform(0, 6.28), rng.uniform(0.04, 0.96, 3).tolist())
        for shape in ("sphere", "cube", "cone", "cylinder")
    ]
    with io.get_writer(out / "review.mp4", fps=16, codec="libx264", quality=9) as writer:
        for env in [studio, softbox, sunset, overcast]:
            _, err = residual(models, env, *draws)
            score = dict(
                angular=err.abs().mean((1, 3)).tolist(),
                p99=err.abs().transpose(1, 2).flatten(2).quantile(0.99, dim=2).tolist(),
            )
            spatial, temporal = [], []
            for j, (shape, phase, tint) in enumerate(shots):
                previous = None
                for i in range(32):
                    t = phase + 2 * math.pi * i / 32
                    camera = Camera(
                        (3.4 * math.sin(t), 1.2 + 0.5 * math.sin(2 * t), 3.4 * math.cos(t)),
                        (0, 0.75, 0),
                        38,
                    )
                    obj = Object(
                        1,
                        shape,
                        (0.17 * math.cos(t), 0.75, 0),
                        0.56,
                        tint,
                        yaw=-0.37 * t,
                        pitch=0.13,
                    )
                    eye, d = camera.rays(256, device)
                    mask, _, _, normal = fitted_hit(field, obj, eye, d)
                    light = normalize(
                        eye.new_tensor([math.cos(3 * t), 0.72, math.sin(3 * t)]), dim=0
                    )
                    truth, delta = residual(
                        models, env, normal[mask], -d[mask], light, eye.new_tensor(tint)
                    )
                    spatial.append(delta.abs().mean((1, 3)))
                    full = delta.new_zeros((len(models), *mask.shape, len(OPAQUE), 3))
                    full[:, mask] = delta
                    if previous is not None:
                        old, valid = previous
                        temporal.append((full - old)[:, mask & valid].abs().mean((1, 3)))
                    previous = full, mask
                    writer.append_data(preview(truth, delta, mask, j % 3))
            for name, values in [("foreground", spatial), ("temporal", temporal)]:
                means = torch.stack(values).mean(0)
                assert torch.isfinite(means).all()
                score[name] = means.tolist()
            report["results"][env.__name__] = score
            print(env.__name__, np.mean(score["foreground"], axis=1), flush=True)
    with io.get_reader(out / "review.mp4") as reader:
        assert sum(1 for frame in reader if frame.shape == (256, 1280, 3)) == 512
    (out / "metrics.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("geometry", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--pair", dest="pairs", action="append", type=Path, nargs=2, required=True)
    p.add_argument("--seed", type=int, default=88139)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    compare(**vars(p.parse_args()))
