"""Synthetic colour-conditioned visibility estimator. Inputs are RGB and requested colour only."""

from pathlib import Path
import argparse
import hashlib
import math
import random

import torch
from torch import nn
from torch.nn import functional as F

from camera import Camera, Object, render
from direct import PALETTE
from learn import load_field

COLORS = (
    "red",
    "green",
    "blue",
    "cyan",
    "magenta",
    "yellow",
    "orange",
    "purple",
    "teal",
    "pink",
    "white",
)


def rgb(name):
    return tuple(c / 255 for c in PALETTE[name])


class Observer(nn.Module):
    def __init__(self, chroma=False):
        super().__init__()
        self.chroma = chroma
        self.net = nn.Sequential(
            nn.Conv2d(9 if chroma else 6, 24, 1),
            nn.SiLU(),
            nn.Conv2d(24, 24, 3, padding=1),
            nn.SiLU(),
            nn.Conv2d(24, 16, 3, padding=1),
            nn.SiLU(),
            nn.Conv2d(16, 1, 1),
        )

    def forward(self, frames, target):
        # NHWC, float RGB in [0,1]. No instance buffer or trajectory input.
        cue = target[:, None, None, :].expand_as(frames)
        inputs = [frames, cue]
        if self.chroma:
            inputs.append(
                (
                    F.normalize(frames, dim=-1, eps=0.1)
                    - F.normalize(target, dim=-1)[:, None, None, :]
                ).abs()
            )
        x = torch.cat(inputs, -1).permute(0, 3, 1, 2)
        return self.net(x).squeeze(1)


def load_observer(path, device):
    state = torch.load(path, map_location="cpu", weights_only=True)
    m = Observer(chroma=state["net.0.weight"].shape[1] == 9)
    m.load_state_dict(state)
    return m.eval().to(device)


@torch.no_grad()
def synthetic(model, seed, count, size=80):
    rng = random.Random(seed)
    views = []
    labels = []
    targets = []
    for i in range(count):
        names = rng.sample(COLORS, 4)
        camera = Camera(
            (0.0, rng.uniform(0.8, 2.0), rng.uniform(5.5, 7.0)), (0.0, 0.6, 0), rng.uniform(39, 57)
        )
        bodies = []
        for j, z in enumerate([-0.95, 0.6]):
            r = rng.uniform(0.27, 0.72)
            center = (rng.uniform(-1.32, 1.32), rng.uniform(r, r + 0.5), z)
            bodies.append(
                Object(
                    j + 1,
                    rng.choice(("sphere", "cube", "cone", "cylinder")),
                    center,
                    r,
                    rgb(names[j]),
                    rng.choice(("plastic", "rubber")),
                    rng.random(),
                )
            )
        light = (rng.uniform(-1.0, 1.0), rng.uniform(0.35, 0.8), rng.uniform(-0.2, 1.0))
        image, ids, _ = render(model, camera, bodies, size, light, fast=True)
        # A small share of genuinely absent targets.
        index = 2 if i % 9 == 0 else i % 2
        views.append(image)
        labels.append((ids == index + 1).float())
        targets.append(rgb(names[index]))
    return torch.stack(views), torch.stack(labels), views[0].new_tensor(targets)


def train(weights, out, device, steps, resume, chroma=False):
    if steps < 1:
        raise ValueError("steps must be positive")
    out.mkdir(parents=True, exist_ok=resume)
    torch.manual_seed(650)
    g = torch.Generator(device=device).manual_seed(65001)
    model = Observer(chroma).to(device, memory_format=torch.channels_last)
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    ckpt = out / "latest.pt"
    source = hashlib.sha256(weights.read_bytes()).hexdigest()
    start = 0
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if (device, steps, source) != (state["device"], state["steps"], state["source"]):
            raise ValueError("Resume with original device, steps and geometry checkpoint")
        start = state["step"]
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
    images, labels, targets = synthetic(load_field(weights, device), 65002, 768)
    print(
        "Training frames",
        len(images),
        "parameters",
        sum(p.numel() for p in model.parameters()),
        flush=True,
    )
    for step in range(start + 1, steps + 1):
        opt.param_groups[0]["lr"] = 0.0001 + 0.00145 * (1 + math.cos(math.pi * (step - 1) / steps))
        idx = torch.randint(len(images), (16,), generator=g, device=device)
        x, y = images[idx], labels[idx]
        # Simulate mild quantisation, chroma blur and subpixel mixing.
        blur = F.avg_pool2d(x.permute(0, 3, 1, 2), 3, 1, 1).permute(0, 2, 3, 1)
        x = torch.lerp(x, blur, torch.rand(16, 1, 1, 1, generator=g, device=device) * 0.55)
        x = (x + 0.012 * torch.randn(x.shape, generator=g, device=device)).clamp(0, 1)
        logits = model(x, targets[idx])
        pred = logits.sigmoid()
        loss = F.binary_cross_entropy_with_logits(logits, y, pos_weight=x.new_tensor(4.0))
        loss = loss + 1 - (2 * (pred * y).sum() + 1) / (pred.sum() + y.sum() + 1)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if step % 250 == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("nonfinite loss")
            temp = ckpt.with_suffix(".tmp")
            torch.save(
                dict(
                    steps=steps,
                    step=step,
                    model=model.state_dict(),
                    source=source,
                    device=device,
                    opt=opt.state_dict(),
                    rng=g.get_state(),
                ),
                temp,
            )
            temp.replace(ckpt)
            print(step, loss.item(), flush=True)
    torch.save(model.state_dict(), out / "observer.pt")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--steps", type=int, default=2500)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--chroma", action="store_true")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
