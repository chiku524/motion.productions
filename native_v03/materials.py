"""Procedural studio shader on learned geometry. Coordinates and light in world space."""

import argparse
import math
from pathlib import Path

import imageio.v2 as io
import torch
from torch.nn.functional import normalize
from geometry import SHAPES, rays, rotation
from learn import load_field
from validate import learned_view

FINISHES = ("rubber", "plastic", "metal", "glass", "wood")


def backdrop(xy):
    x, y = xy.split(1, -1)
    band = (0.5 + 0.5 * torch.cos(7 * x + 2 * y)).pow(12)
    return (
        xy.new_tensor([0.055, 0.085, 0.14])
        + 0.05 * (y + 2)
        + band * xy.new_tensor([0.15, 0.12, 0.08])
    )


def studio(direction):
    x, y, z = direction.split(1, -1)
    horizon = 0.08 + 0.52 * torch.sigmoid(15 * (y + 0.15))
    strip = torch.exp(-45 * (x + 0.53).square()) * (y > -0.1)
    warm = torch.exp(-32 * (x - 0.7).square()) * torch.sigmoid(18 * (0.3 - y))
    return (
        horizon * direction.new_tensor([0.75, 0.85, 1.0])
        + strip
        + warm * direction.new_tensor([0.9, 0.58, 0.3])
    )


def wood_radius(x, y, z):
    return ((x + 0.16 * torch.sin(y * 3) + 0.42).square() + (z + 0.32).square()).sqrt()


def wood_grain(local):
    x, y, z = local.split(1, -1)
    radius = wood_radius(x, y, z)
    return (
        0.65 + 0.16 * torch.sin(radius * 42 + 2 * torch.sin(4 * y)) + 0.06 * torch.cos(radius * 86)
    )


def shader(
    material, position, local, normal, eye, light, base, environment=studio, *, texture=wood_grain
):
    """Return RGB and a studio backdrop. Light and eye point away from surface."""

    def dot(a, b):
        return (a * b).sum(-1, keepdim=True).clamp(0, 1)

    diffuse = dot(normal, light)
    spec = dot(normal, normalize(light + eye, dim=-1))
    facing = dot(normal, eye)
    reflected = 2 * normal * facing - eye
    fresnel = 0.04 + 0.96 * (1 - facing) ** 5
    opaque = base * (0.14 + 0.82 * diffuse)
    if material == "rubber":
        return opaque + 0.035 * spec**10
    if material == "plastic":
        return opaque + 0.72 * spec**80 + fresnel * 0.42 * environment(reflected)
    if material == "metal":
        return (0.4 + 0.6 * base) * environment(reflected) + 0.58 * spec**55
    if material == "glass":
        # Single-interface refraction onto a known background, no internal reflections.
        eta = 1 / 1.5
        bend = eta * facing - torch.sqrt(1 - eta**2 * (1 - facing.square()))
        transmitted = -eye * eta + bend * normal
        t = (position[..., 2:] + 2.5) / (-transmitted[..., 2:]).clamp_min(0.12)
        through = backdrop((position + transmitted * t)[..., :2]) * (0.78 + 0.22 * base)
        return torch.lerp(through, environment(reflected), fresnel) + 0.85 * spec**140
    if material == "wood":
        grain = texture(local)
        return (
            local.new_tensor([0.97, 0.52, 0.21]) * grain * (0.19 + 0.81 * diffuse) + 0.07 * spec**20
        )
    raise ValueError(material)


def render_row(model, j, yaw, pitch, angle, size, device):
    mask, z, normals = learned_view(model, j, yaw, pitch, size, device)
    o, d = rays(size, device)
    world = o + d * z[..., None]
    local = world @ rotation(yaw, pitch, device)
    light = normalize(o.new_tensor([math.sin(angle), 0.64, 0.7]), dim=-1)
    base = o.new_tensor([0.88, 0.30, 0.12])
    tiles = []
    for name in FINISHES:
        rgb = shader(name, world, local, normals, -d, light, base)
        tiles.append(torch.where(mask[..., None], rgb, backdrop(o[..., :2])))
    return torch.cat(tiles, 1).clamp(0, 1)


@torch.inference_mode()
def demo(model, out, device):
    frames = []
    for i in range(32):
        phase = 2 * math.pi * i / 32
        rows = [
            render_row(model, j, 0.31 + phase, 0.34 * math.cos(phase), phase - 0.75, 128, device)
            for j in range(len(SHAPES))
        ]
        frames.append(torch.cat(rows, 0))
    video = torch.stack(frames).mul(255).round().byte().cpu().numpy()
    io.mimwrite(out / "studio.mp4", video, fps=12, codec="libx264", quality=9)
    io.imwrite(out / "studio.png", video[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()
    torch.set_num_threads(4)
    demo(load_field(args.out / "geometry.pt", args.device), args.out, args.device)
