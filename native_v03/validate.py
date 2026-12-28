"""Render the restored field with coarse ray samples and bracket refinement."""

import argparse
from pathlib import Path
import json
import math
import imageio.v2 as io
import torch
from geometry import SHAPES, rays, rotation, view
from learn import load_field


def learned_view(model, index, yaw, pitch, size, device, refine=True):
    o, d = rays(size, device)
    rot = rotation(yaw, pitch, device)
    origin, ray = o @ rot, d @ rot

    def field(p):
        return model(p.clamp(-1.6, 1.6))[..., index].masked_fill(p.abs().amax(-1) > 1.6, 2.0)

    times = torch.linspace(2.2, 5.8, 65, device=device)
    values = field(origin[:, :, None, :] + ray[:, :, None, :] * times[:, None])
    inside = values <= 0
    mask = inside.any(-1)
    hi = times[inside.float().argmax(-1)]
    if refine:
        # Thin edges can fit entirely between two coarse samples. Subdivide near
        # each ray's minimum before declaring it a miss.
        minimum, slot = values.min(-1)
        t = times[slot]
        step = times[1] - times[0]
        for _ in range(7):
            step = step * 0.5
            left = field(origin + ray * (t - step)[..., None])
            right = field(origin + ray * (t + step)[..., None])
            t = torch.where(
                torch.minimum(left, right) < minimum,
                torch.where(left < right, t - step, t + step),
                t,
            )
            minimum = torch.minimum(minimum, torch.minimum(left, right))
        hi = torch.where(mask, hi, t)
        mask = mask | (minimum <= 0)
    lo = hi - (times[1] - times[0])
    for _ in range(8):
        mid = (lo + hi) * 0.5
        hit = field(origin + ray * mid[..., None]) <= 0
        hi, lo = torch.where(hit, mid, hi), torch.where(hit, lo, mid)
    p = origin + ray * hi[..., None]
    axes = torch.eye(3, device=device) * 0.002
    gradient = torch.stack([field(p + e) - field(p - e) for e in axes], -1)
    normal = torch.nn.functional.normalize(gradient, dim=-1) @ rot.T
    return mask, hi * mask, normal * mask[..., None]


def shade(m, z, n):
    intensity = 0.18 + 0.82 * (n @ n.new_tensor([-0.48, 0.6, 0.64])).clamp_min(0)
    return torch.where(
        m[..., None],
        intensity[..., None] * n.new_tensor([0.32, 0.8, 0.97]),
        n.new_tensor([0.045, 0.065, 0.13]),
    )


@torch.inference_mode()
def validate(out, device, holdout=False, coarse=False):
    model = load_field(out / "geometry.pt", device)
    if coarse:
        out = out / "coarse"
        out.mkdir(exist_ok=True)
    if holdout:
        out = out / "holdout"
        out.mkdir(exist_ok=True)
        angles = torch.rand(24, 2, generator=torch.Generator().manual_seed(67220)).tolist()
    stats = {name: [] for name in SHAPES}
    frames = []
    for i in range(24):
        yaw = 2 * math.pi * i / 24 + 0.11
        pitch = 0.54 * math.cos(yaw)
        if holdout:
            u, v = angles[i]
            yaw, pitch = 2 * math.pi * u, (v - 0.5) * 2.2
        tiles = []
        for j, name in enumerate(SHAPES):
            a = view(name, yaw, pitch, 96, device)
            b = learned_view(model, j, yaw, pitch, 96, device, refine=not coarse)
            both = a[0] & b[0]
            iou = both.sum() / (a[0] | b[0]).sum()
            error = (a[1] - b[1]).abs()[both].mean()
            stats[name].append(torch.stack((iou, error)))
            tiles.append(torch.cat([shade(*a), shade(*b)], 0))
        frames.append(torch.cat(tiles, 1))
    summary = {}
    for name, rows in stats.items():
        iou, err = torch.stack(rows).T
        summary[name] = dict(
            mean_iou=iou.mean().item(), worst_iou=iou.min().item(), depth_mae=err.mean().item()
        )
    video = torch.stack(frames).clamp(0, 1).mul(255).round().byte().cpu().numpy()
    io.mimwrite(out / "views.mp4", video, fps=8, codec="libx264", quality=9)
    io.imwrite(out / "views.png", video[3])
    print(summary)
    (out / "views.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--holdout", action="store_true")
    p.add_argument("--coarse", action="store_true")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    validate(**vars(p.parse_args()))
