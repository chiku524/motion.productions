"""Controlled English to synthetic clips. Render layers back to front."""

import argparse
import json
from pathlib import Path
import re
import imageio.v2 as io
import torch
from engine import Native, N, SHAPES, SIZE, grid, target_path

COLORS = json.loads(Path(__file__).with_name("primaries.json").read_text())
OBJECT = r"(?:an? )?(?:(matte|glossy) )?([a-z]+) (ball|square|diamond)"
GRAMMAR = (
    OBJECT
    + rf" (?:bounces (left|right)|(passes behind|passes in front of|collides with) {OBJECT})(?: under light from the (left|right|centre))?"
)


def parse(prompt):
    match = re.fullmatch(GRAMMAR, " ".join(prompt.lower().strip().rstrip(".").split()))
    if not match:
        raise ValueError("Use a supported bounce, pass or collision sentence (see README).")
    finish, color, shape, direction, action, f2, c2, s2, light = match.groups()

    def obj(material, name, kind):
        if name not in COLORS:
            raise ValueError("Unknown registry colour: " + name)
        return dict(gloss=material == "glossy", color=name, shape=kind)

    objects = [obj(finish, color, shape)]
    if action:
        objects.append(obj(f2, c2, s2))
    return dict(
        objects=objects,
        action=action or "bounce",
        direction=direction,
        light={"left": -0.48, "centre": 0.0, "right": 0.48}[light or "left"],
    )


def pair_paths(hit, device):
    # Equal masses, radii 13 and 16, horizontal collision. Exchange velocities at touch.
    t = torch.linspace(0, 1, N, device=device)
    if hit:
        # Close the 63 px gap at sample 8 and keep both bodies in shot after impact.
        a, b = 18 + 60 * t, 110 - (63 * (N - 1) / 8 - 60) * t
        overlap = (a + 29 - b).clamp_min(0)
        a, b = a - overlap, b + overlap
    else:
        a, b = 18 + 90 * t, 110 - 76 * t
    return [torch.stack((x, torch.full_like(t, 64)), 1) for x in (a, b)]


def load(weights, device):
    model = Native()
    model.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    return model.eval().to(device)


@torch.inference_mode()
def compose(model, spec, reference=False):
    device = next(model.parameters()).device
    action = spec["action"]
    if action == "bounce":
        ends = [109, 18] if spec["direction"] == "left" else [18, 109]
        s = torch.tensor([[*ends, 76.0, 13, 0.72]], device=device)
        paths = list((target_path if reference else model.centers)(s))
    else:
        paths = pair_paths(action == "collides with", device)
    layers = []
    for j, (obj, path) in enumerate(zip(spec["objects"], paths, strict=True)):
        xy = (grid(device) - path[:, None, :]) / (13 + 3 * j)
        kind = torch.eye(3, device=device)[SHAPES.index(obj["shape"])].view(1, 1, 3)
        rgb = xy.new_tensor(COLORS[obj["color"]]) / 255
        color, alpha = model.layer(
            xy, kind, xy.new_full((1, 1, 1), spec["light"]), rgb, float(obj["gloss"]), reference
        )
        layers.append((color.view(N, SIZE, SIZE, 3), alpha.view(N, SIZE, SIZE, 1)))
    if action == "passes in front of":
        layers.reverse()
    canvas = xy.new_tensor([0.37, 0.42, 0.52]).expand(N, SIZE, SIZE, 3)
    # Offset silhouettes on a flat backdrop, clipped rather than wrapped at the edges.
    for _, a in layers:
        dx = round(-spec["light"] * 16)
        shadow = torch.roll(a, (7, dx), (1, 2))
        shadow[:, :7] = 0
        if dx > 0:
            shadow[:, :, :dx] = 0
        elif dx < 0:
            shadow[:, :, dx:] = 0
        canvas = canvas * (1 - 0.48 * shadow)
    for color, a in layers:
        canvas = torch.lerp(canvas, color, a)
    return canvas, torch.stack([a for _, a in layers])


def save(path, frames):
    io.mimwrite(
        path,
        frames.clamp(0, 1).mul(255).round().byte().cpu().numpy(),
        fps=8,
        codec="libx264",
        quality=9,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights")
    p.add_argument("output")
    p.add_argument("prompt")
    p.add_argument("--device", default="cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    save(args.output, compose(load(args.weights, args.device), parse(args.prompt))[0])
