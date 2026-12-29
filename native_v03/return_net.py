"""Train a temporal shape classifier on synthetic passes behind foreground objects."""

import argparse
import random
from pathlib import Path

import torch
from torch.nn import functional as F

from camera import render_sequence
from direct import parse, timeline
from grain import WoodResponse
from ground import Ground, FLOORS
from observer import COLORS
from shape_net import CLASSES, Stage, load_shapes
from take import MODELS

OFFSETS = (0, -2, 2, -5, 5, -9, 9)


def features(rgb, scores):
    return torch.cat([rgb, scores.softmax(1)], 1)


def windows(x, indices):
    times = indices[:, None] + x.new_tensor(OFFSETS, dtype=torch.long)
    return x[times.clamp(0, len(x) - 1)].flatten(1, 2)


def load_return(path, device):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["classes"] != CLASSES or state["offsets"] != OFFSETS:
        raise ValueError("Unexpected return model classes or frame offsets")
    net = network()
    net.load_state_dict(state["model"])
    return net.to(device).eval()


def refine(model, x, scores, votes):
    # Each call is one uninterrupted camera shot. Clamp at shot boundaries.
    inputs = features(x, scores)
    parts = [model(windows(inputs, idx)) for idx in torch.arange(len(x), device=x.device).split(8)]
    learned = torch.cat(parts).softmax(1)
    ordinary = votes / votes.sum(1, keepdim=True).clamp_min(1e-8)
    return torch.lerp(ordinary, learned, 0.6)


def network():
    return Stage(len(OFFSETS) * 8, 4)


@torch.inference_mode()
def data(root, device, count, seed):
    def load(name):
        path, loader = MODELS[name]
        return loader(root / path, device)

    field = load("geometry")
    response = WoodResponse(load("texture"), load("response"))
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    grounds = [None, None, None] + [Ground(k, device) for k in FLOORS]
    rng = random.Random(seed)
    inputs, targets = [], []
    for i in range(count):
        a, b = rng.choices(CLASSES[1:], k=2)
        colour = rng.choice(COLORS)
        other = colour if rng.random() < 0.21 else rng.choice(COLORS)
        materials = ("rubber", "wooden", "metal", "plastic", "glass")
        camera = rng.choice(("fixed", "tracking", "smooth tracking"))
        direction = rng.choice(("", " from right to left"))
        first = rng.choice(materials)
        second = rng.choice(materials[:-1] if first == "glass" else materials)
        prompt = f"A small {colour} {first} {a} passes behind a large {other} {second} {b}{direction} with a {camera} camera"
        plan = parse(prompt)
        mapping = torch.tensor([0, CLASSES.index(a), CLASSES.index(b)], device=device)
        light = (rng.uniform(-1, 1), rng.uniform(0.6, 1), rng.uniform(0.1, 1))
        sequence = render_sequence(
            field,
            timeline(plan),
            192,
            light,
            fast=True,
            shadows=True,
            object_shadows=True,
            response=response,
            ground=rng.choice(grounds),
        )
        views, labels = [], []
        for rgb, ids, _ in sequence:
            views.append(rgb)
            labels.append(ids[::2, ::2])
        x = F.avg_pool2d(torch.stack(views).permute(0, 3, 1, 2), 2)
        x = (x + torch.randn_like(x) * 0.009).clamp(0, 1)
        inputs.append(features(x, torch.cat([observer(part) for part in x.split(8)])).half())
        instances = torch.stack(labels)
        targets.append(torch.stack((mapping[instances], instances == 1), 1).byte())
        if (i + 1) % 10 == 0:
            print("clips", i + 1, flush=True)
    return torch.stack(inputs), torch.stack(targets)


def train(root, out, device, count=128, steps=1200, seed=9317, balance=False):
    out.mkdir(parents=True)
    torch.manual_seed(seed)
    x, y = data(root, device, count, seed)
    net = network().to(device)
    opt = torch.optim.AdamW(net.parameters(), lr=0.001)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, steps)
    for step in range(1, steps + 1):
        clips = torch.randint(count, (16,), device=device)
        frames = torch.randint(32, (16,), device=device)
        times = frames[:, None] + frames.new_tensor(OFFSETS)
        batch = x[clips[:, None], times.clamp(0, 31)].flatten(1, 2).float()
        labels, subject = y[clips, frames].unbind(1)
        target = labels.long() - 1
        if balance:
            # Give a reappearing sliver a useful gradient even beside a large occluder.
            area = subject.sum((1, 2), keepdim=True).clamp_min(8)
            weight = 1 + subject * (800 / area).clamp_max(40)
            if step % 2:
                batch, target, weight = (v.flip(-1) for v in (batch, target, weight))
            pixels = F.cross_entropy(net(batch), target, ignore_index=-1, reduction="none")
            loss = (pixels * weight).sum() / (weight * (target >= 0)).sum().clamp_min(1)
        else:
            loss = F.cross_entropy(net(batch), target, ignore_index=-1)
        opt.zero_grad()
        loss.backward()
        opt.step()
        schedule.step()
        if step % 200 == 0 or step == steps:
            print(step, float(loss.detach()), flush=True)
            torch.save(
                dict(
                    model=net.state_dict(),
                    classes=CLASSES,
                    offsets=OFFSETS,
                    seed=seed,
                    balance=balance,
                    count=count,
                    steps=step,
                ),
                out / f"return-{step}.pt",
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--balance", action="store_true")
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
