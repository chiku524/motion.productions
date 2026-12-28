"""Render one structured shot using either the native checkpoint or a synthetic reference."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import torch
from model import BG, FRAMES, SIZE, Native, grid


def scene(spec):
    keys = ["start_x", "end_x", "drop_height", "radius", "rebound"]
    if (
        not isinstance(spec, dict)
        or set(spec) != set(keys + ["rgb"])
        or not isinstance(spec["rgb"], list)
        or len(spec["rgb"]) != 3
    ):
        raise ValueError("expected exactly the fields in example.json")
    values = [spec[k] for k in keys] + spec["rgb"]
    bounds = [(18, 109), (18, 109), (42, 84), (8, 15), (0.5, 0.85)] + [(0.2, 1)] * 3
    for k, v, (lo, hi) in zip(keys + ["red", "green", "blue"], values, bounds):
        if type(v) not in (float, int) or not lo <= v <= hi:
            raise ValueError(f"{k} must be in [{lo}, {hi}]")
    return torch.tensor([values], dtype=torch.float32)


@torch.inference_mode()
def render(s, weights):
    if weights is not None:
        model = Native()
        model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
        return model.eval()(s)[0]
    from train import labels, trajectory

    xy = (grid(s.device) - trajectory(s)[0, :, None, :]) / s[0, 3]
    color, alpha = labels(xy, s[:, None, 5:])
    return torch.lerp(s.new_tensor(BG), color, alpha).view(FRAMES, SIZE, SIZE, 3)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("scene", type=Path)
    p.add_argument("output", type=Path)
    backend = p.add_mutually_exclusive_group(required=True)
    backend.add_argument("--weights", type=Path)
    backend.add_argument("--reference", action="store_true")
    args = p.parse_args()
    frames = render(scene(json.loads(args.scene.read_text())), args.weights)
    io.mimwrite(
        args.output, frames.mul(255).round().byte().numpy(), fps=8, codec="libx264", quality=9
    )
