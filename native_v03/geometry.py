"""Synthetic 3D training references. Right-handed coordinates, camera looking along -Z."""

import math
import torch

SHAPES = ("sphere", "cube", "cylinder", "cone")


def distance(p, shape):
    """Conservative signed distances to solids of unit radius and/or half-height."""
    x, y, z = p.unbind(-1)
    if shape == "sphere":
        return p.norm(dim=-1) - 1
    if shape == "cube":
        return p.abs().amax(-1) - 1
    radial = torch.sqrt(x * x + z * z)
    if shape == "cylinder":
        return torch.maximum(radial - 1, y.abs() - 1)
    if shape == "cone":
        # tip (0,1,0), base y=-1. Side plane in the radial-height section.
        return torch.maximum((2 * radial + y - 1) / math.sqrt(5), -1 - y)
    raise ValueError(f"Unsupported primitive {shape}")


def rotation(yaw, pitch, device):
    """Object-to-world rotation. Both angles in radians."""
    a, b = math.cos(yaw), math.sin(yaw)
    c, d = math.cos(pitch), math.sin(pitch)
    return torch.tensor([[a, 0, b], [b * d, c, -a * d], [-b * c, d, c * a]], device=device)


def rays(size, device, extent=1.9):
    u = ((torch.arange(size, device=device) + 0.5) / size * 2 - 1) * extent
    y, x = torch.meshgrid(-u, u, indexing="ij")
    origins = torch.stack([x, y, torch.full_like(x, 4)], -1)
    return origins, origins.new_tensor([0.0, 0.0, -1.0]).expand_as(origins)


def trace(origin, direction, shape, steps=96):
    """Unit-length rays start outside the object. Return mask, range and outward normals.
    The finite 10-unit range is for the small synthetic stage. Misses have zero outputs.
    """
    t = torch.zeros_like(origin[..., 0])
    for _ in range(steps):
        delta = distance(origin + t[..., None] * direction, shape)
        t = torch.where(delta > 1e-5, (t + delta).clamp_max(10), t)
    point = origin + t[..., None] * direction
    mask = (distance(point, shape).abs() < 1e-4) & (t < 10)
    offsets = torch.eye(3, device=t.device) * 0.0005
    diff = torch.stack(
        [distance(point + o, shape) - distance(point - o, shape) for o in offsets], -1
    )
    normal = torch.nn.functional.normalize(diff, dim=-1)
    return mask, t * mask, normal * mask[..., None]


def view(shape, yaw=0.0, pitch=0.0, size=128, device="cpu"):
    o, d = rays(size, device)
    rot = rotation(yaw, pitch, device)
    mask, depth, n = trace(o @ rot, d @ rot, shape)
    return mask, depth, n @ rot.T


def showcase(out, device):
    import imageio.v2 as io

    panels = []
    for i in range(32):
        tiles = []
        for shape in SHAPES:
            mask, depth, n = view(
                shape, 2 * math.pi * i / 32, 0.36 * math.cos(2 * math.pi * i / 32), device=device
            )
            diffuse = (n @ n.new_tensor([-0.48, 0.6, 0.64])).clamp_min(0)
            surface = (0.18 + 0.82 * diffuse[..., None]) * n.new_tensor([0.32, 0.8, 0.97])
            rgb = torch.where(mask[..., None], surface, n.new_tensor([0.045, 0.065, 0.13]))
            z = ((6 - depth) / 4).clamp(0, 1)[..., None] * mask[..., None]
            tiles.append(torch.cat([rgb, z.expand_as(rgb), (0.5 + 0.5 * n) * mask[..., None]], 0))
        panels.append(torch.cat(tiles, 1))
    video = torch.stack(panels).clamp(0, 1).mul(255).round().byte().cpu().numpy()
    io.mimwrite(out / "geometry.mp4", video, fps=12, codec="libx264", quality=9)
    io.imwrite(out / "geometry.png", video[3])


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    torch.set_num_threads(4)
    showcase(args.out, args.device)
