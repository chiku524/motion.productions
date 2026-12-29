"""Small RGB-only semantic observer for native studio primitives."""

import argparse
import hashlib
import math
import numpy as np
import json
from pathlib import Path
import random
from dataclasses import replace

import torch
from torch import nn
from torch.nn import functional as F

from camera import Camera, Object, render
from geometry import SHAPES
from grain import WoodResponse
from ground import Ground, FLOORS
from observer import COLORS, rgb, publish
from reflection import MetalResponse, SelectedMap, load_reflection
from environments import EnvironmentResponse
from take import MODELS

INTERVAL = 250
CLASSES = ("background", *SHAPES)
SKY_WEIGHTS = "maps-sky-long/reflection.pt"
# Keep sampling independent of changes to CLI choices and their insertion order.
MIXED_LIGHTS = ("studio", "softbox", "sunset", "overcast", "sunset-fill")


class Pilot(nn.Module):
    def __init__(self):
        super().__init__()

        def block(n, m):
            return nn.Sequential(
                nn.Conv2d(n, m, 3, padding=1), nn.SiLU(), nn.Conv2d(m, m, 3, padding=1), nn.SiLU()
            )

        self.detail = block(3, 12)
        self.mid = block(12, 24)
        self.low = block(24, 32)
        self.context = block(32, 48)
        self.up1 = block(80, 32)
        self.up2 = block(56, 20)
        self.out = nn.Sequential(block(32, 16), nn.Conv2d(16, len(CLASSES), 1))

    def forward(self, x):
        def combine(a, b):
            return torch.cat((a, F.interpolate(b, size=a.shape[-2:], mode="bilinear")), 1)

        a = self.detail(x * 2 - 1)
        b = self.mid(F.avg_pool2d(a, 2))
        c = self.low(F.avg_pool2d(b, 2))
        d = self.context(F.avg_pool2d(c, 2))
        c = self.up1(combine(c, d))
        b = self.up2(combine(b, c))
        return self.out(combine(a, b))


class Stage(nn.Module):
    def __init__(self, nin, nout):
        super().__init__()

        def block(n, m):
            return nn.Sequential(
                nn.Conv2d(n, m, 3, padding=1),
                nn.GroupNorm(4, m),
                nn.SiLU(),
                nn.Conv2d(m, m, 3, padding=1),
                nn.GroupNorm(4, m),
                nn.SiLU(),
            )

        self.detail = block(nin, 12)
        self.mid = block(12, 24)
        self.low = block(24, 32)
        self.context = block(32, 48)
        self.up1 = block(80, 32)
        self.up2 = block(56, 20)
        self.out = nn.Sequential(block(32, 16), nn.Conv2d(16, nout, 1))

    def forward(self, x):
        def combine(a, b):
            return torch.cat((a, F.interpolate(b, size=a.shape[-2:], mode="bilinear")), 1)

        a = self.detail(x * 2 - 1)
        b = self.mid(F.avg_pool2d(a, 2))
        c = self.low(F.avg_pool2d(b, 2))
        d = self.context(F.avg_pool2d(c, 2))
        c = self.up1(combine(c, d))
        b = self.up2(combine(b, c))
        return self.out(combine(a, b))


class Shapes(nn.Module):
    def __init__(self):
        super().__init__()
        self.mask = Stage(3, 1)
        self.classifier = Stage(1, 4)

    def forward(self, x):
        binary = self.mask(x)
        probability = binary.sigmoid()
        if self.training:
            silhouette = probability.detach()
        else:
            silhouette = probability
        logits = self.classifier(silhouette)
        return torch.cat([F.logsigmoid(-binary), F.logsigmoid(binary) + logits.log_softmax(1)], 1)


@torch.no_grad()
def data(root, device, seed, count, pilot=False, *, mixed=False):
    def load(key):
        path, loader = MODELS[key]
        return loader(root / path, device)

    model = load("geometry")
    wood = WoodResponse(load("texture"), load("response"))
    metal = load("reflection")
    if mixed:
        sky = load_reflection(root / SKY_WEIGHTS, device, "sky")
    grounds = [None, None, None] + [Ground(k, device) for k in FLOORS]
    rng = random.Random(seed)
    views = []
    labels = []
    for i in range(count):
        z = rng.uniform(4.8, 9.0)
        x = rng.uniform(-2, 2)
        focus = rng.uniform(-1, 1)
        camera = Camera(
            (x, rng.uniform(0.75, 2.65), z),
            (focus, rng.uniform(0.28, 1.52), 0),
            rng.uniform(32, 55),
        )
        cue = rng.choice(COLORS)
        bodies = []
        layers = () if i % 19 == 0 else (0,) if i % 4 == 0 else (-0.92, 0.92)
        for j, depth in enumerate(layers):
            r = rng.uniform(0.21, 0.72)
            height = r if rng.random() < 0.82 else rng.uniform(r, 2.5)
            centre = (focus + rng.uniform(-1.6, 1.6), height, depth)
            shape = rng.choice(SHAPES)
            material = rng.choice(("plastic", "rubber", "plastic", "wood", "metal"))
            colour = cue if j == 0 or rng.random() < 0.26 else rng.choice(COLORS)
            yaw = 0 if rng.random() < 0.5 else rng.uniform(-1.57, 1.57)
            bodies.append(Object(j + 1, shape, centre, r, rgb(colour), material, yaw=yaw))
        light = (rng.uniform(-1, 1), rng.uniform(0.55, 0.95), rng.uniform(-0.9, 0.9))
        shading, filtered = wood, metal
        if mixed and bodies:
            # Include transparent foregrounds and the same object behind another.
            j = len(bodies) - 1 if rng.random() < 0.7 else 0
            glass = rng.random() < 0.65
            colour = (1.0, 1.0, 1.0) if rng.random() < 0.55 else bodies[j].color
            bodies[j] = replace(bodies[j], material="glass" if glass else "metal", color=colour)
            name = rng.choice(MIXED_LIGHTS)
            if name != "studio":
                shading = EnvironmentResponse(wood, name)
                filtered = SelectedMap(sky, name)
        response = (
            MetalResponse(filtered, rng.uniform(0.04, 0.42), shading)
            if rng.random() < 0.45
            else shading
        )
        size = rng.choice((96, 192))
        image, ids, _ = render(
            model,
            camera,
            bodies,
            size,
            light,
            fast=True,
            shadows=True,
            object_shadows=len(bodies) > 1,
            response=response,
            ground=rng.choice(grounds),
        )
        mapping = ids.new_tensor([0] + [CLASSES.index(o.shape) for o in bodies])
        if size == 192:
            ids = (
                ids[::2, ::2]
                if pilot
                else ids.reshape(96, 2, 96, 2).transpose(1, 2).reshape(96, 96, 4).mode(-1).values
            )
        labels.append(mapping[ids].byte())
        if size == 192:
            image = image.reshape(96, 2, 96, 2, 3).mean((1, 3))
        views.append(image)
    return torch.stack(views).permute(0, 3, 1, 2), torch.stack(labels)


def train(weights, out, steps, device, resume, pilot=False, mixed=False):
    if pilot and mixed:
        raise ValueError("Mixed training requires the two-stage observer")
    if steps < 1:
        raise ValueError("Expected positive steps")
    out.mkdir(parents=True, exist_ok=resume)
    torch.manual_seed(87203)
    net = (Pilot() if pilot else Shapes()).to(device, memory_format=torch.channels_last)
    opt = torch.optim.AdamW(net.parameters(), lr=0.002)
    rng = torch.Generator(device=device).manual_seed(87204)
    config = dict(
        architecture="silhouette",
        steps=steps,
        device=device,
        classes=CLASSES,
        hashes={
            k: hashlib.sha256((weights / MODELS[k][0]).read_bytes()).hexdigest()
            for k in ("geometry", "texture", "response", "reflection")
        },
    )
    if pilot:
        del config["architecture"]
    if mixed:
        config["mixed_views"] = 2048
        config["hashes"]["sky"] = hashlib.sha256((weights / SKY_WEIGHTS).read_bytes()).hexdigest()
    checkpoint = out / "latest.pt"
    start = 0
    if resume:
        saved = torch.load(checkpoint, map_location="cpu", weights_only=True)
        if saved["config"] != config:
            raise ValueError("Resume requires the original device, sources and schedule")
        net.load_state_dict(saved["model"])
        opt.load_state_dict(saved["opt"])
        rng.set_state(saved["rng"])
        start = saved["step"]
    images, truth = data(weights, device, 87205, 3072, pilot)
    if mixed:
        extra, labels = data(weights, device, 87209, config["mixed_views"], mixed=True)
        images = torch.cat((images, extra))
        truth = torch.cat((truth, labels))
        del extra, labels
    print("images", len(images), "parameters", sum(p.numel() for p in net.parameters()), flush=True)
    w = images.new_tensor([0.28, 1.0, 1.0, 1.0, 1.0])
    for step in range(start + 1, steps + 1):
        opt.param_groups[0]["lr"] = 0.00012 + 0.0012 * (1 + math.cos(math.pi * (step - 1) / steps))
        idx = torch.randint(len(images), (16,), generator=rng, device=device)
        x, y = images[idx], truth[idx].long()
        blur = F.avg_pool2d(x, 3, 1, 1, count_include_pad=False)
        x = torch.lerp(x, blur, 0.5 * torch.rand(16, 1, 1, 1, device=device, generator=rng))
        x = (x + 0.012 * torch.randn(x.shape, device=device, generator=rng)).clamp(0, 1)
        logits = net(x)
        probs = logits.softmax(1)[:, 1:]
        masks = y[:, None] == torch.arange(1, 5, device=device)[None, :, None, None]
        dims = (0, 2, 3)
        dice = (2 * (probs * masks).sum(dims) + 1) / (probs.sum(dims) + masks.sum(dims) + 1)
        if pilot:
            loss = F.cross_entropy(logits, y, weight=w) + 1 - dice.mean()
        else:
            binary = 1 - probs.sum(1)
            fg = 1 - binary
            target = y > 0
            mask_dice = (2 * (fg * target).sum() + 1) / (fg.sum() + target.sum() + 1)
            loss = F.nll_loss(logits, y, weight=w) + 1 - dice.mean() + 1 - mask_dice
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if step % INTERVAL == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("nonfinite loss")
            state = dict(
                model=net.state_dict(),
                config=config,
                step=step,
                opt=opt.state_dict(),
                rng=rng.get_state(),
            )
            torch.save(state, out / "latest.tmp")
            publish(out / "latest.tmp", checkpoint)
            print(step, round(float(loss.detach()), 5), flush=True)
    torch.save(dict(model=net.state_dict(), classes=CLASSES), out / "shapes.tmp")
    publish(out / "shapes.tmp", out / "shapes.pt")
    (out / "config.json").write_text(json.dumps(config, indent=2))


class JointClassifier(nn.Module):
    """Share one silhouette and average the two sets of class logits."""

    def __init__(self, primary, secondary):
        super().__init__()
        self.primary = primary
        self.secondary = secondary

    def forward(self, silhouette):
        return torch.lerp(self.primary(silhouette), self.secondary(silhouette), 0.5)


def load_shapes(path, device, *, second_classifier=None):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["classes"] != CLASSES:
        raise ValueError("Unexpected label order")
    net = Shapes() if "mask.detail.0.weight" in state["model"] else Pilot()
    net.load_state_dict(state["model"])
    if second_classifier is not None:
        other = load_shapes(second_classifier, "cpu")
        if not isinstance(net, Shapes) or not isinstance(other, Shapes):
            raise ValueError("Both checkpoints must be two-stage shape observers")
        net.classifier = JointClassifier(net.classifier, other.classifier)
    return net.to(device).eval()


@torch.inference_mode()
def classify(
    net, video, *, temporal=False, cuts=(), multiscale=False, extended=False, return_model=None
):
    """Estimate semantic labels from a short batch of decoded RGB frames."""
    if video.ndim != 4 or video.shape[-1] != 3 or video.dtype != np.uint8 or not len(video):
        raise ValueError("Expected nonempty 8-bit RGB frames")
    _, h, w, _ = video.shape
    if return_model is not None and (not temporal or extended or multiscale):
        raise ValueError("Return model requires ordinary temporal voting")
    if not temporal and cuts:
        raise ValueError("Cuts apply to temporal analysis only")
    if multiscale and not temporal:
        raise ValueError("Multi-scale voting requires temporal analysis")
    if extended and not temporal:
        raise ValueError("Extended voting requires temporal analysis")
    if temporal and (len(video) > 64 or any(not 2 <= cut <= len(video) for cut in cuts)):
        raise ValueError("Use at most 64 frames and one-based cuts inside the clip")
    device = next(net.parameters()).device

    def dims(height):
        return height, max(8, 8 * round(height * w / (8 * h)))

    def infer(height):
        def resize(part):
            x = torch.tensor(part, device=device, dtype=torch.float32).permute(0, 3, 1, 2) / 255
            return F.interpolate(x, size=dims(height), mode="area")

        x = torch.cat([resize(video[i : i + 8]) for i in range(0, len(video), 8)])
        return x, torch.cat([net(batch) for batch in x.split(8)])

    x, scores = infer(96)
    votes = None
    if temporal:
        boundaries = [0] + sorted(set(i - 1 for i in cuts)) + [len(video)]

        def evidence(rgb, logits):
            return torch.cat(
                [
                    pool(logits[a:b], rgb[a:b], extended=extended)
                    for a, b in zip(boundaries, boundaries[1:])
                ]
            )

        votes = evidence(x, scores)
        if return_model is not None:
            from return_net import refine

            votes = torch.cat(
                [
                    refine(return_model, x[a:b], scores[a:b], votes[a:b])
                    for a, b in zip(boundaries, boundaries[1:])
                ]
            )
        if multiscale:
            # Only vote on class. Preserve the 96-row foreground decision below.
            votes = F.interpolate(votes, size=dims(112), mode="bilinear")
            for height in (128, 80, 112):
                votes += F.interpolate(evidence(*infer(height)), size=dims(112), mode="bilinear")
    output = []
    for i in range(0, len(video), 8):
        labels = F.interpolate(scores[i : i + 8], size=(h, w), mode="bilinear").argmax(1)
        if temporal:
            candidate = F.interpolate(votes[i : i + 8], size=(h, w), mode="bilinear").argmax(1) + 1
            labels = torch.where(labels != 0, candidate, labels)
        output.append(labels.byte().cpu().numpy())
    return np.concatenate(output)


def pool(scores, x, *, extended=False):
    """Vote only on foreground type. Weight nearby frames by colour agreement."""
    evidence = scores.softmax(1)[:, 1:]
    total = evidence.clone()
    span, penalty = (17, 36) if extended else (9, 12)
    for d in range(1, min(span, len(x))):
        weight = (1 - d / span) * torch.exp(-penalty * (x[d:] - x[:-d]).abs().mean(1, keepdim=True))
        total[:-d] += evidence[d:] * weight
        total[d:] += evidence[:-d] * weight
    return total


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--steps", type=int, default=5000)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--mixed", action="store_true", help="Include glass and alternate reflection lighting"
    )
    p.add_argument(
        "--pilot", action="store_true", help="Reproduce the earlier single-stage baseline"
    )
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
