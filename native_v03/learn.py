"""Fit an implicit field from random weights. No Wan or video data."""

import argparse
import json
import math
from pathlib import Path
import torch
from torch import nn
from geometry import SHAPES, distance


class Field(nn.Module):
    def __init__(self):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(7, 64),
            nn.SiLU(),
            nn.Linear(64, 64),
            nn.SiLU(),
            nn.Linear(64, 64),
            nn.SiLU(),
            nn.Linear(64, 4),
        )

    def forward(self, p):
        # Reflection symmetry around the vertical axis. Height remains signed.
        x, y, z = p.unbind(-1)
        return self.net(torch.stack([x.abs(), y, z.abs(), x * x, y * y, z * z, y.abs()], -1))


class PiecewiseField(nn.Module):
    """Learn scale and offset of each constraint, preserving sharp intersections."""

    def __init__(self):
        super().__init__()
        # Start with overlapping ranges so every face wins some max operations.
        self.scale = nn.Parameter(0.5 + 0.25 * torch.rand(9))
        self.bias = nn.Parameter(-0.25 - 0.25 * torch.rand(8))

    def forward(self, p):
        x, y, z = p.unbind(-1)
        radial = (x.square() + z.square()).sqrt()
        # Learn sphere radius, box extents, cylinder dimensions and cone slope/cap.
        terms = torch.stack(
            [p.norm(dim=-1), x.abs(), y.abs(), z.abs(), radial, y.abs(), radial, -y], -1
        )
        terms = terms * self.scale[:8] + self.bias
        side = terms[..., 6] + self.scale[8] * y
        return torch.stack(
            [
                terms[..., 0],
                terms[..., 1:4].amax(-1),
                terms[..., 4:6].amax(-1),
                torch.maximum(side, terms[..., 7]),
            ],
            -1,
        )


def load_field(path, device):
    state = torch.load(path, map_location="cpu", weights_only=True)
    model = PiecewiseField() if "scale" in state else Field()
    model.load_state_dict(state)
    return model.to(device).eval()


def sample(n, g):
    return (torch.rand(n, 3, device=g.device, generator=g) * 2 - 1) * 1.6


def labels(p):
    return torch.stack([distance(p, shape) for shape in SHAPES], -1)


@torch.no_grad()
def evaluate(model, device):
    p = sample(131072, torch.Generator(device=device).manual_seed(30601))
    target = labels(p)
    predicted = model(p)
    error = (target - predicted).abs()
    a, b = target <= 0, predicted <= 0
    scores = (a & b).sum(0) / (a | b).sum(0)
    return {
        name: dict(
            volume_iou=scores[i].item(),
            surface_mae=error[target[:, i].abs() < 0.05, i].mean().item(),
        )
        for i, name in enumerate(SHAPES)
    }


def train(out, device, steps, resume, piecewise=False):
    if steps < 1:
        raise ValueError("steps must be positive")
    out.mkdir(exist_ok=resume, parents=True)
    torch.manual_seed(303)
    g = torch.Generator(device=device).manual_seed(30301)
    model = (PiecewiseField() if piecewise else Field()).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    ckpt = out / "latest.pt"
    start = 0
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if (device, steps) != (state["device"], state["steps"]):
            raise ValueError("Use the original device and steps")
        start = state["step"]
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
    else:
        (out / "initial.json").write_text(json.dumps(evaluate(model, device), indent=2))
    for i in range(start, steps):
        opt.param_groups[0]["lr"] = 0.00005 + 0.001475 * (1 + math.cos(math.pi * i / steps))
        p = sample(4096, g)
        target = labels(p)
        loss = ((model(p) - target).square() * (1 + 6 * (target.abs() < 0.08))).mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if (i + 1) % 500 == 0 or i + 1 == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("invalid loss")
            tmp = ckpt.with_suffix(".tmp")
            torch.save(
                dict(
                    steps=steps,
                    device=device,
                    step=i + 1,
                    model=model.state_dict(),
                    opt=opt.state_dict(),
                    rng=g.get_state(),
                ),
                tmp,
            )
            tmp.replace(ckpt)
            print(i + 1, loss.item(), flush=True)
    weights = out / "geometry.pt"
    torch.save(model.state_dict(), weights)
    restored = load_field(weights, device)
    result = evaluate(restored, device)
    print(result, flush=True)
    (out / "metrics.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--steps", type=int, default=5000)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--piecewise", action="store_true")
    train(**vars(p.parse_args()))
