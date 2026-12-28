"""32-frame orthographic motion checks on the learned spherical surface."""

import argparse
from pathlib import Path
import json
import imageio.v2 as io
import torch
from torch.nn.functional import grid_sample, normalize
from learn import load_field
from materials import shader
from motion import Ball, simulate
from validate import learned_view


def shots():
    return [
        simulate([Ball(-1.52, 2.85, 1.5, 0)], restitution=0.76, friction=0.015),
        simulate([Ball(-1.52, 2.85, 1.5, 0)], restitution=0.42, friction=0.015),
        simulate(
            [Ball(-1.45, 0.25, 1.8, 0), Ball(1.4, 0.25, -1.5, 0)], restitution=0.76, friction=0.025
        ),
        simulate(
            [Ball(-1.45, 0.25, 1.8, 0), Ball(1.4, 0.25, -1.5, 0)], restitution=0.76, friction=0.105
        ),
    ]


def draw(sequence, texture, size):
    # Four world units across the image. The floor is at y=0.
    t = ((torch.arange(size, device=texture.device) + 0.5) / size - 0.5) * 4
    y, x = torch.meshgrid(1.55 - t, t, indexing="ij")
    coords = torch.stack([x, y], -1)
    img = torch.where(
        y[..., None] < 0,
        texture.new_tensor([0.17, 0.19, 0.25]),
        texture.new_tensor([0.05, 0.08, 0.15]) + 0.025 * y[..., None],
    )
    for level in [1, 2, 3]:
        img = torch.where(
            (y - level).abs()[..., None] < 0.012, texture.new_tensor([0.17, 0.21, 0.29]), img
        )
    img = img.expand(len(sequence), size, size, 3).clone()
    layers = []
    for j in range(len(sequence[0])):
        positions = texture.new_tensor([[row[j].x, row[j].y] for row in sequence])
        r = sequence[0][j].radius
        delta = coords - positions[:, None, None, :]
        shadow = torch.exp(
            -((delta[..., 0] / (0.34 + positions[:, None, None, 1] * 0.04)) ** 2) - (y / 0.048) ** 2
        )
        img *= 1 - 0.55 * shadow[..., None] / (1 + positions[:, None, None, 1:])
        uv = delta * texture.new_tensor([1, -1]) / (1.9 * r)
        layer = grid_sample(
            texture[j : j + 1].expand(len(sequence), -1, -1, -1), uv, align_corners=False
        )
        layers.append(layer.permute(0, 2, 3, 1))
    for layer in layers:
        img = img * (1 - layer[..., 3:]) + layer[..., :3]
    return img


@torch.inference_mode()
def demo(out, device):
    model = load_field(out / "geometry.pt", device)
    m, z, n = learned_view(model, 0, 0, 0, 128, device)
    light = normalize(n.new_tensor([-0.6, 0.6, 0.7]), dim=-1)
    textures = []
    for color in [[1.0, 0.28, 0.04], [0.03, 0.8, 1.0]]:
        rgb = shader("plastic", n, n, n, n.new_tensor([0, 0, 1]), light, n.new_tensor(color))
        # Diffuse studio fill keeps the unlit side distinguishable from the dark floor.
        rgb = rgb + 0.18 * n.new_tensor(color)
        textures.append(torch.cat([rgb.clamp(0, 1) * m[..., None], m[..., None]], -1))
    texture = torch.stack(textures).permute(0, 3, 1, 2)
    seq = shots()
    panels = [draw(s, texture, 256) for s in seq]
    frames = torch.cat([torch.cat(panels[:2], 2), torch.cat(panels[2:], 2)], 1)
    video = frames.mul(255).round().byte().cpu().numpy()
    io.mimwrite(out / "motion.mp4", video, fps=16, codec="libx264", quality=9)
    (out / "tracks.json").write_text(
        json.dumps([[[vars(b) for b in row] for row in s] for s in seq])
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()
    torch.set_num_threads(4)
    demo(args.out, args.device)
