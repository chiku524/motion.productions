"""Offline horizontal trajectory inference for two native reference boxes."""

import argparse
import json
import random
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_v05"))
from matcher import boxes_from_ids, load, load_shapes, raster, Stage  # noqa: E402
from pairs import renderer, scene  # noqa: E402

VERSION = "native-v06"
CHANNELS = 12


def specs(seed, count):
    rng = random.Random(seed)
    for i in range(count):
        kind = rng.choice(("mixed", "shape", "colour", "glass", "twins", "twins", "twins"))
        cut = rng.randint(9, 25)
        spec = scene(seed + i, kind, cut)
        spec.update(pace=rng.uniform(-0.55, 0.55), cut_side=1 if spec["view"] < 0 else -1)
        if i % 3 == 0:
            spec.update(reverse=True, low=0.31, lateral=0, radii=[0.31, 0.31])
            if i % 2 == 0:
                spec["radii"] = [0.245, 0.38]
            spec["hold"] = rng.randint(1, 6)
        elif i % 3 == 1:
            spec.update(reverse=True, low=rng.uniform(0.32, 1.43), lateral=rng.uniform(-0.55, 0.55))
        elif i % 4 == 2:
            spec["cut"] = None
        yield spec


def times(spec):
    hold = spec.get("hold", 0)
    if not hold:
        return list(range(32))
    # Sample the same physical instant repeatedly to include sustained occlusions.
    start = 15 - hold // 2
    return [
        round(15 * j / start)
        if j < start
        else 15
        if j < start + hold
        else 15 + round(15 * (j - start - hold + 1) / (32 - start - hold))
        for j in range(32)
    ]


def frozen(root, prior, device):
    return load_shapes(root / "semantic-mixed/shapes.pt", device), load(prior, device)


def features(models, x, boxes):
    observer, matcher = models
    roi = raster(boxes, x.shape[2], x.shape[3], x.device)[None]
    parts = []
    for i, batch in enumerate(x.split(8)):
        inputs = torch.cat([batch, observer.mask(batch).sigmoid()], 1)
        pixels = matcher.embed(inputs)
        if not i:
            vectors = matcher.encode(pixels[:1], inputs[:1], roi)
        parts.append(matcher.predict(inputs, pixels, vectors))
    logits = torch.cat(parts)
    p = logits.softmax(1)[:, 1:]
    fg = p.sum(1, keepdim=True)
    rows = torch.linspace(-1, 1, x.shape[2], device=x.device)[None, None, :, None]
    mass = fg.sum(2).clamp_min(0.1)
    colours = (fg * x).sum(2) / mass
    # The time axis and image columns form the two spatial axes of the network.
    profile = torch.cat(
        [
            p.sum(2) / 16,
            fg.amax(2),
            (fg * rows).sum(2) / mass,
            colours,
            roi.sum(2).expand(len(x), -1, -1) / 16,
            (p * rows).sum(2) / mass,
            fg.sum(2) / 16,
        ],
        1,
    )
    return profile.transpose(0, 1), logits


@torch.inference_mode()
def build(root, prior, scenes, device):
    render = renderer(root, device)
    models = frozen(root, prior, device)
    data, targets = [], []
    for index, s in enumerate(scenes, 1):
        views, ids = [], []
        for image, label, _ in render(s, times(s), 96):
            views.append(image)
            ids.append(label)
        ids = torch.stack(ids)
        x = torch.stack(views).permute(0, 3, 1, 2)
        x = (x + torch.randn_like(x) * 0.009).clamp(0, 1)
        profile, _ = features(models, x, boxes_from_ids(ids[0]))
        data.append(profile)
        targets.append(torch.stack([(ids == k).sum(1) for k in (1, 2)]).float())
        if index % 16 == 0:
            print("scenes", index, flush=True)
    return torch.stack(data), torch.stack(targets)


def train(root, prior, out, device):
    out.mkdir(parents=True)
    torch.manual_seed(60219)
    scenes = list(specs(60219, 160))
    (out / "training.json").write_text(json.dumps(scenes, indent=2))
    data, truth = build(root, prior, scenes, device)
    net = Stage(CHANNELS, 2).to(device)
    opt = torch.optim.AdamW(net.parameters(), lr=0.001)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, 2000)
    for step in range(1, 2001):
        idx = torch.randint(len(data), (12,), device=device)
        x, y = data[idx], truth[idx]
        if step % 2:
            x, y = x.flip(-1), y.flip(-1)
        if step % 4 < 2:
            x = x[:, [1, 0, 2, 3, 4, 5, 6, 8, 7, 10, 9, 11]]
            y = y.flip(1)
        pred = net(x)
        # Weight pure single-subject frames to penalise hallucinated identities.
        weight = 1 + (y.sum(3).amin(1, keepdim=True) == 0).float()[:, :, :, None] * 2
        loss = -(pred.log_softmax(1) * y * weight).sum() / (y * weight).sum()
        opt.zero_grad()
        loss.backward()
        opt.step()
        schedule.step()
        if step % 400 == 0:
            print(step, float(loss.detach()), flush=True)
            torch.save(
                dict(model=net.state_dict(), version=VERSION, step=step), out / f"motion-{step}.pt"
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "prior", "out"):
        p.add_argument(key, type=Path)
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
