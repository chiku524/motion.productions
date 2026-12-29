"""Learn symmetric matching from two initial RGB reference boxes."""

import argparse
import json
import random
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F
from pairs import scene, renderer
from role import Stage, load_shapes


class Matcher(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = Stage(4, 16)
        self.match = nn.Sequential(
            nn.Conv2d(38, 24, 1), nn.SiLU(), nn.Conv2d(24, 12, 1), nn.SiLU(), nn.Conv2d(12, 1, 1)
        )

    def embed(self, x):
        return torch.cat([self.encoder(x), x[:, :3]], 1)

    def forward(self, x, reference, boxes):
        both = self.embed(torch.cat([x, reference]))
        pixels, anchors = both.chunk(2)
        return self.predict(x, pixels, self.encode(anchors, reference, boxes))

    def encode(self, anchors, reference, boxes):
        weights = boxes * reference[:, 3:4].clamp_min(0.1)
        return (
            torch.einsum("bkhw,bchw->bkc", weights, anchors)
            / weights.sum((2, 3)).clamp_min(0.01)[:, :, None]
        )

    def predict(self, x, pixels, vectors):
        delta = (pixels[:, None] - vectors[:, :, :, None, None]).abs()
        product = pixels[:, None] * vectors[:, :, :, None, None]
        features = torch.cat([delta, product], 2).flatten(0, 1)
        scores = self.match(features).reshape(len(x), -1, *x.shape[-2:])
        return torch.cat([torch.zeros_like(x[:, :1]), scores], 1)


def boxes_from_ids(ids):
    result = []
    for k in (1, 2):
        y, x = torch.where(ids == k)
        if not len(x):
            raise ValueError("Both references must be visible")
        result.append([int(x.min()), int(y.min()), int(x.max()) + 1, int(y.max()) + 1])
    return result


def raster(boxes, h, w, device):
    if len(boxes) != 2 or boxes[0] == boxes[1]:
        raise ValueError("Select two distinct reference boxes")
    result = torch.zeros(2, h, w, device=device)
    for i, (x, y, r, b) in enumerate(boxes):
        if not 0 <= x < r <= w or not 0 <= y < b <= h:
            raise ValueError("Box outside reference frame")
        result[i, y:b, x:r] = 1
    return result


@torch.inference_mode()
def data(root, device, specs):
    render = renderer(root, device)
    observer = load_shapes(root / "semantic-mixed/shapes.pt", device)
    inputs, targets, boxes = [], [], []
    for i, s in enumerate(specs):
        times = [0] + sorted(random.Random(s["seed"]).sample(range(1, 32), 7))
        frames, labels = [], []
        for image, ids, _ in render(s, times, 192):
            frames.append(image)
            labels.append(ids[::2, ::2])
        x = F.avg_pool2d(torch.stack(frames).permute(0, 3, 1, 2), 2)
        x = (x + torch.randn_like(x) * 0.012).clamp(0, 1)
        inputs.append(torch.cat([x, observer.mask(x).sigmoid()], 1).half())
        targets.append(torch.stack(labels).byte())
        boxes.append(raster(boxes_from_ids(labels[0]), 96, 96, device))
        if (i + 1) % 32 == 0:
            print("scenes", i + 1, flush=True)
    return torch.stack(inputs), torch.stack(targets), torch.stack(boxes)


def load(file, device):
    state = torch.load(file, map_location="cpu", weights_only=True)
    if state["version"] != "native-v05":
        raise ValueError("Expected a native v0.5 checkpoint")
    model = Matcher()
    model.load_state_dict(state["model"])
    return model.to(device).eval()


def train(root, out, device, seed=50923, steps=2400, varied=False):
    out.mkdir(parents=True)
    specs = [
        scene(
            seed + i,
            ("mixed", "shape", "colour", "glass", "colour")[i % 5],
            (None, 11, 16, 21)[i % 4],
        )
        for i in range(320)
    ]
    if varied:
        steps = 3200
        rng = random.Random(seed)
        for i, s in enumerate(specs):
            s["cut_side"] = 1 if s["view"] < 0 else -1
            s["pace"] = rng.uniform(-0.5, 0.5)
            if i % 3 == 0:
                s.update(
                    reverse=True,
                    cut=rng.randint(12, 23),
                    low=rng.uniform(0.28, 1.35),
                    lateral=rng.uniform(-0.5, 0.5),
                )
            elif i % 3 == 1:
                s["height"] = rng.uniform(0.28, 0.85)
    (out / "scenes.json").write_text(json.dumps(specs, indent=2))
    torch.manual_seed(seed)
    x, y, boxes = data(root, device, specs)
    model = Matcher().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.001)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, steps)
    for step in range(1, steps + 1):
        idx = torch.randint(len(x), (12,), device=device)
        frame = torch.randint(1, 8, (12,), device=device)
        query, target = x[idx, frame].float(), y[idx, frame].long()
        reference, roi = x[idx, 0].float(), boxes[idx]
        if step % 2:
            reference, roi = reference.flip(-1), roi.flip(-1)
        if step % 3:
            query, target = query.flip(-1), target.flip(-1)
        logits = model(query, reference, roi)
        pred = logits.softmax(1)[:, 1:]
        truth = F.one_hot(target, 3).permute(0, 3, 1, 2)[:, 1:]
        dice = 1 - (2 * (pred * truth).sum() + 1) / (pred.sum() + truth.sum() + 1)
        loss = (
            F.cross_entropy(logits, target, weight=query.new_tensor([0.25, 1.0, 1.0])) + 0.25 * dice
        )
        opt.zero_grad()
        loss.backward()
        opt.step()
        schedule.step()
        if step % 400 == 0:
            print(step, float(loss.detach()), flush=True)
            torch.save(
                dict(
                    version="native-v05",
                    step=step,
                    seed=seed,
                    varied=varied,
                    model=model.state_dict(),
                ),
                out / f"matcher-{step}.pt",
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda")
    p.add_argument("--varied", action="store_true")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
