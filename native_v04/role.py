"""Native v0.4. Learn the visible small-subject mask in a two-scale cast."""

import argparse
import json
import random
import sys
from pathlib import Path

import torch
from torch.nn import functional as F

# Reuse native rendering and the frozen v0.3 foreground observer in place.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_v03"))
from camera import render_sequence  # noqa: E402
from direct import parse, timeline  # noqa: E402
from grain import WoodResponse  # noqa: E402
from ground import FLOORS, Ground  # noqa: E402
from observer import COLORS  # noqa: E402
from shape_net import CLASSES, Stage, load_shapes  # noqa: E402
from take import MODELS  # noqa: E402

ROLES = ("background", "small", "obstacle")


def scenes(seed, count):
    rng = random.Random(seed)
    for i in range(count):
        a = rng.choice(CLASSES[1:])
        b = rng.choice(("cube", "cylinder", "sphere"))
        colour = rng.choice(COLORS)
        other = colour if i % 4 == 0 else rng.choice(COLORS)
        solid = ("plastic", "rubber", "wooden", "metal")
        first = "glass" if i % 7 == 1 else rng.choice(solid)
        second = "glass" if i % 3 == 0 and first != "glass" else rng.choice(solid)
        camera = rng.choice(("fixed", "tracking", "smooth tracking", "truck left", "truck right"))
        action = "stands directly behind" if camera.startswith("truck") else "passes behind"
        direction = (
            " from right to left" if action.startswith("passes") and rng.random() < 0.5 else ""
        )
        extra = ""
        if i % 8 == 2 and action == "passes behind" and "glass" not in (first, second):
            extra = " and behind a large orange cylinder"
        prompt = f"A small {colour} {first} {a} {action} a large {other} {second} {b}{extra}{direction} with a {camera} camera"
        yield prompt


@torch.inference_mode()
def examples(root, device, prompts, seed):
    def load(name):
        file, loader = MODELS[name]
        return loader(root / file, device)

    field = load("geometry")
    surface = WoodResponse(load("texture"), load("response"))
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    floors = [None, None, None] + [Ground(k, device) for k in FLOORS]
    rng = random.Random(seed + 1)
    xs, ys = [], []
    for i, prompt in enumerate(prompts):
        plan = parse(prompt)
        times = sorted(rng.sample(range(32), 12))
        shots = list(timeline(plan))
        light = (rng.uniform(-1, 1), rng.uniform(0.6, 1), rng.uniform(0.1, 1))
        seq = render_sequence(
            field,
            [shots[t] for t in times],
            192,
            light,
            fast=True,
            shadows=True,
            object_shadows=True,
            response=surface,
            ground=rng.choice(floors),
        )
        views, labels = [], []
        for rgb, ids, _ in seq:
            views.append(rgb)
            labels.append(ids[::2, ::2].clamp_max(2))
        x = F.avg_pool2d(torch.stack(views).permute(0, 3, 1, 2), 2)
        x = (x + torch.randn_like(x) * rng.uniform(0.001, 0.018)).clamp(0, 1)
        xs.append(torch.cat((x, observer.mask(x).sigmoid()), 1).half())
        ys.append(torch.stack(labels).byte())
        if (i + 1) % 24 == 0:
            print("scenes", i + 1, flush=True)
    return torch.cat(xs), torch.cat(ys)


def load_role(file, device):
    state = torch.load(file, map_location="cpu", weights_only=True)
    if state["roles"] != ROLES:
        raise ValueError("Invalid native role checkpoint")
    net = Stage(4, 3)
    net.load_state_dict(state["model"])
    return net.to(device).eval()


def train(root, out, device, seed=40281, count=240, steps=2000):
    prompts = list(scenes(seed, count))
    for prompt in prompts:
        parse(prompt)
    out.mkdir(parents=True)
    (out / "scenes.json").write_text(json.dumps(prompts, indent=2))
    torch.manual_seed(seed)
    x, y = examples(root, device, prompts, seed)
    model = Stage(4, 3).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.001)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, steps)
    weights = torch.tensor([0.35, 5.0, 1.0], device=device)
    for step in range(1, steps + 1):
        idx = torch.randint(len(x), (24,), device=device)
        batch, target = x[idx].float(), y[idx].long()
        if step % 2:
            batch, target = batch.flip(-1), target.flip(-1)
        if step % 3:
            shift = random.Random(seed + step).randint(-12, 12)
            batch, target = batch.roll(shift, -1), target.roll(shift, -1)
        logits = model(batch)
        prob = logits.softmax(1)[:, 1]
        pos = target == 1
        dice = 1 - (2 * (prob * pos).sum() + 1) / (prob.sum() + pos.sum() + 1)
        loss = F.cross_entropy(logits, target, weight=weights) + 0.25 * dice
        opt.zero_grad()
        loss.backward()
        opt.step()
        schedule.step()
        if step % 400 == 0 or step == steps:
            print(step, float(loss.detach()), flush=True)
            torch.save(
                dict(roles=ROLES, model=model.state_dict(), seed=seed, count=count, step=step),
                out / f"role-{step}.pt",
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
