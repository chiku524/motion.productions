"""Synthetic colour-conditioned visibility estimator. Inputs are RGB and requested colour only."""

from pathlib import Path
from dataclasses import replace
import argparse
import hashlib
import math
import random
import time

import torch
from torch import nn
from torch.nn import functional as F

from camera import Camera, Object, render
from direct import PALETTE
from learn import load_field

CHECKPOINT_INTERVAL = 250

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


TWINS = {"magenta": "purple", "cyan": "teal"}
TWINS.update({v: k for k, v in TWINS.items()})


def rgb(name):
    return tuple(c / 255 for c in PALETTE[name])


class Observer(nn.Module):
    def __init__(self, chroma=False, context=False):
        super().__init__()
        self.chroma = chroma
        self.context = context
        self.net = nn.Sequential(
            nn.Conv2d(9 if chroma else 6, 24, 1),
            nn.SiLU(),
            nn.Conv2d(24, 24, 3, padding=1),
            nn.SiLU(),
            nn.Conv2d(24, 16, 3, padding=1),
            nn.SiLU(),
            nn.Conv2d(16, 1, 1),
        )
        if context:
            # Use a wider neighbourhood to distinguish shading from dark pigment.
            self.surround = nn.Sequential(
                nn.Conv2d(24, 16, 3, padding=1),
                nn.SiLU(),
                nn.Conv2d(16, 16, 3, padding=2, dilation=2),
                nn.SiLU(),
            )
            self.net[4] = nn.Conv2d(40, 16, 3, padding=1)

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
        if self.context:
            local = self.net[:4](x)
            reduced = F.adaptive_avg_pool2d(local, (40, 40))
            context = F.interpolate(self.surround(reduced), size=x.shape[-2:], mode="bilinear")
            return self.net[4:](torch.cat([local, context], 1)).squeeze(1)
        return self.net(x).squeeze(1)


class SphereObserver(nn.Module):
    """One small opaque sphere in a scene with non-spherical blockers."""

    def __init__(self):
        super().__init__()
        self.inference_height = 144

        def block(n, m):
            return nn.Sequential(
                nn.Conv2d(n, m, 3, padding=1), nn.SiLU(), nn.Conv2d(m, m, 3, padding=1), nn.SiLU()
            )

        self.detail = block(9, 12)
        self.middle = block(12, 20)
        self.deep = block(20, 32)
        self.recover = block(52, 20)
        self.decode = nn.Sequential(block(32, 12), nn.Conv2d(12, 1, 1))

    def forward(self, frames, target):
        return self.segment(self.prepare(frames), target, frames.shape[1:3])

    def prepare(self, frames):
        h, w = frames.shape[1:3]
        x = frames.permute(0, 3, 1, 2)
        # Training samples use 96 rows. At inference a larger grid preserves more
        # of the small silhouette when the camera follows a three-object shot.
        size = 96 if self.training else min(self.inference_height, h)
        if h != size or w % 4:
            x = F.interpolate(x, size=(size, 4 * round(size * w / (4 * h))), mode="area")
        return x

    def segment(self, x, target, output_size):
        t = target[:, :, None, None].expand_as(x)
        diff = (F.normalize(x, dim=1, eps=0.1) - F.normalize(t, dim=1)).abs()
        a = self.detail(torch.cat([x, t, diff], 1))
        b = self.middle(F.avg_pool2d(a, 2))
        c = self.deep(F.avg_pool2d(b, 2))

        def combine(skip, low):
            return torch.cat([skip, F.interpolate(low, size=skip.shape[-2:], mode="bilinear")], 1)

        mask = self.decode(combine(a, self.recover(combine(b, c))))
        return F.interpolate(mask, size=output_size, mode="bilinear").squeeze(1)


@torch.no_grad()
def spheres(
    field,
    seed,
    count,
    varied=False,
    finishes=None,
    shape_negatives=False,
    backlight=False,
    floors=False,
):
    if finishes:
        from reflection import MetalResponse, load_reflection
        from grain import WoodResponse, load_texture

        device = next(field.parameters()).device
        metal = load_reflection(finishes[1], device)
        wood = WoodResponse(load_texture(finishes[0], device))
        # Keep camera, shape and palette draws paired with the original dataset.
        materials = random.Random(seed + 7000)
        foils = random.Random(seed + 7100)
    grounds = [None]
    floor_rng = random.Random(seed + 9500)
    if floors:
        from ground import FLOORS, Ground

        # Keep geometry, finishes and camera draws paired with the grid control.
        grounds = [None, None] + [Ground(k, next(field.parameters()).device) for k in FLOORS]
    lighting = random.Random(seed + 8500)
    rng = random.Random(seed)
    images, labels, targets = [], [], []
    for i in range(count):
        name, other = rng.sample(COLORS, 2)
        cue = rgb(name)
        z = rng.uniform(5.4, 10)
        x = rng.uniform(-1.0, 1.0)
        camera = Camera(
            (x, rng.uniform(0.76, 1.9), z), (rng.uniform(-0.7, 0.7), 0.52, 0), rng.uniform(39, 55)
        )
        bodies = []
        r = rng.uniform(0.21, 0.39)
        target_x = rng.uniform(-1.9, 1.9)
        if i % 10 != 0:
            bodies.append(
                Object(1, "sphere", (target_x, r, 0), r, cue, rng.choice(("plastic", "rubber")))
            )
        for j in range(1 + i % 2):
            radius = rng.uniform(0.52, 0.77)
            px = (
                rng.uniform(-1.3, 1.3)
                if not i % 2
                else (-1 if j == 0 else 1) * rng.uniform(0.85, 1.75)
            )
            pz = 1.25 if rng.random() < 0.8 else -1.25
            bodies.append(
                Object(
                    j + 2,
                    rng.choice(("cube", "cylinder")),
                    (px, radius, pz),
                    radius,
                    cue if rng.random() < 0.72 else rgb(other),
                    rng.choice(("plastic", "rubber")),
                    rng.uniform(-0.3, 0.3),
                )
            )
        response = None
        if finishes:
            for index, body in enumerate(bodies):
                chance = materials.random()
                if body.identity != 1 and materials.random() > 0.3:
                    continue
                if chance < 0.35:
                    bodies[index] = replace(body, material="metal")
                elif chance < 0.6:
                    spin = materials.uniform(-math.pi, math.pi) if body.shape == "sphere" else None
                    bodies[index] = replace(body, material="wood", roll=spin)
            if shape_negatives and i % 10 == 0:
                # ID 4 gets no positive pixels even when the colour and size match.
                shape = foils.choice(("cube", "cylinder", "cone"))
                material = foils.choice(("plastic", "rubber", "wood", "metal"))
                bodies.append(
                    Object(4, shape, (target_x, r, 0), r, cue, material, foils.uniform(-0.25, 0.25))
                )
            response = MetalResponse(metal, materials.uniform(0.05, 0.43), wood)
        light = (rng.uniform(-1, 1), rng.uniform(0.55, 0.9), rng.uniform(0.3, 0.85))
        if backlight and lighting.random() < 0.35:
            light = (*light[:2], -light[2])
        ground = floor_rng.choice(grounds)
        if varied:
            z = rng.uniform(5.8, 13.5)
            focus = rng.uniform(-1.15, 1.15)
            camera = Camera(
                (focus, rng.uniform(0.68, 1.35), z),
                (focus, rng.uniform(0.19, 0.59), 0),
                rng.uniform(36, 49),
            )
            image, ids, _ = render(
                field,
                camera,
                bodies,
                192,
                light,
                fast=True,
                shadows=True,
                response=response,
                ground=ground,
            )
            image = image.view(96, 2, 96, 2, 3).mean((1, 3))
            ids = ((ids == 1).view(96, 2, 96, 2).sum((1, 3)) >= 3).long()
        else:
            image, ids, _ = render(
                field, camera, bodies, 96, light, fast=True, response=response, ground=ground
            )
        images.append(image)
        labels.append((ids == 1).float())
        targets.append(cue)
    return torch.stack(images), torch.stack(labels), images[0].new_tensor(targets)


@torch.no_grad()
def shadow_pairs(field, seed, count, finishes):
    """Change only the small object's shape. Keep the same floor, light and cue."""
    from ground import Ground
    from grain import WoodResponse, load_texture
    from reflection import MetalResponse, load_reflection

    device = next(field.parameters()).device
    metal = load_reflection(finishes[1], device)
    wood = WoodResponse(load_texture(finishes[0], device))
    floors = [Ground(k, device) for k in ("stone", "oak", "slate")]
    rng = random.Random(seed)
    images, labels, targets = [], [], []
    for i in range(count):
        floor = floors[rng.choice((0, 0, 0, 0, 1, 2))]
        # Emphasize pale targets against lit stone and shadow boundaries.
        name = "white" if i % 3 == 0 else rng.choice(COLORS)
        cue = rgb(name)
        r = rng.uniform(0.19, 0.34)
        radius = rng.uniform(0.39, 0.74)
        z = rng.uniform(0.64, 1.6)
        x = rng.uniform(-1.65, 1.65)
        blocker = Object(
            2,
            rng.choice(("cube", "cylinder", "cone")),
            (rng.uniform(-0.4, 0.4), radius, z),
            radius,
            rgb(rng.choice(COLORS)),
            rng.choice(("plastic", "rubber")),
            yaw=rng.uniform(-0.2, 0.2),
        )
        material = rng.choice(("wood", "metal", "plastic", "rubber"))
        eye = x + rng.uniform(-0.8, 0.8)
        camera = Camera(
            (eye, rng.uniform(0.64, 1.45), rng.uniform(5.6, 7.5)),
            (eye, rng.uniform(0.2, 0.76), 0),
            rng.uniform(37, 51),
        )
        light = (rng.uniform(-1, 1), rng.uniform(0.55, 0.95), rng.uniform(0.36, 0.93))
        response = MetalResponse(metal, rng.uniform(0.06, 0.39), wood)
        # Match the observer's two inference scales without shrinking the subject.
        size = rng.choice((144, 192))
        crop = slice((size - 96) // 2, (size + 96) // 2)
        for shape in ("sphere", rng.choice(("cube", "cylinder", "cone"))):
            obj = Object(1, shape, (x, r, -z), r, cue, material)
            image, ids, _ = render(
                field,
                camera,
                [obj, blocker],
                size,
                light,
                fast=True,
                shadows=True,
                object_shadows=True,
                response=response,
                ground=floor,
            )
            images.append(image[crop, crop].clone())
            labels.append(((ids[crop, crop] == 1) & (shape == "sphere")).float())
            targets.append(cue)
    return torch.stack(images), torch.stack(labels), images[0].new_tensor(targets)


@torch.no_grad()
def reflective_examples(field, seed, count):
    rng = random.Random(seed)
    images, targets, labels = [], [], []
    for i in range(count):
        cue = rng.choice(COLORS)
        side = rng.choice([-1, 1])
        camera = Camera(
            (rng.uniform(-0.45, 0.45), rng.uniform(0.75, 1.85), rng.uniform(5.4, 7.25)),
            (0, rng.uniform(0.6, 1.1), 0),
            rng.uniform(36, 52),
        )
        r = rng.uniform(0.65, 1.18)
        mirror = Object(
            2,
            rng.choice(("cube", "cube", "cube", "cylinder", "cone")),
            (rng.uniform(-0.3, 0.3), r, 0),
            r,
            rgb(rng.choice(("white", "white", rng.choice(COLORS)))),
            "metal",
            yaw=side * rng.uniform(0.12, 0.58),
        )
        if i % 4 == 0:
            center = side * rng.uniform(2.35, 3.9), rng.uniform(0.35, 1.6), rng.uniform(3.0, 4.25)
            radius = rng.uniform(0.2, 0.52)
        else:
            center = rng.uniform(-1.65, 1.65), rng.uniform(0.22, 1.47), rng.uniform(1.75, 2.5)
            radius = rng.uniform(0.12, 0.35)
        ball = Object(
            1,
            "sphere",
            center,
            radius,
            rgb(cue),
            rng.choice(("metal", "plastic", "rubber", "rubber")),
        )
        light = (rng.uniform(-1, 1), rng.uniform(0.5, 0.95), rng.uniform(-0.9, 0.85))
        image, ids, _ = render(
            field,
            camera,
            [mirror, ball],
            96,
            light,
            fast=True,
            shadows=True,
            object_reflections=True,
        )
        images.append(image)
        labels.append((ids == 1).float())
        targets.append(rgb(cue))
    return torch.stack(images), torch.stack(labels), images[0].new_tensor(targets)


def load_observer(path, device):
    state = torch.load(path, map_location="cpu", weights_only=True)
    m = (
        SphereObserver()
        if "detail.0.weight" in state
        else Observer(
            chroma=state["net.0.weight"].shape[1] == 9, context="surround.0.weight" in state
        )
    )
    m.load_state_dict(state)
    return m.eval().to(device)


@torch.no_grad()
def synthetic(model, seed, count, size=80, paired=False):
    rng = random.Random(seed)
    views = []
    labels = []
    targets = []
    for i in range(count):
        names = rng.sample(COLORS, 4)
        index = 2 if i % 9 == 0 else i % 2
        if paired:
            cue = rng.choice(tuple(TWINS))
            other = rng.choice([n for n in COLORS if n not in (cue, TWINS[cue])])
            names = [TWINS[cue], other if i % 3 == 0 else cue, cue]
            if rng.random() < 0.5:
                names[:2] = reversed(names[:2])
            index = names.index(cue)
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
        views.append(image)
        labels.append((ids == index + 1).float())
        targets.append(rgb(names[index]))
    return torch.stack(views), torch.stack(labels), views[0].new_tensor(targets)


def publish(temp, ckpt):
    # Sync clients on Windows briefly lock the source or the previous snapshot.
    for attempt in range(9):
        try:
            temp.replace(ckpt)
            return
        except PermissionError:
            if attempt == 8:
                raise
            time.sleep(min(0.05 * 2**attempt, 1.0))


def nearest_colours(targets):
    """Return the closest *other* trained pigment for each synthetic sphere."""
    palette = targets.new_tensor([rgb(c) for c in COLORS])
    unit = F.normalize(palette, dim=-1)
    distance = torch.cdist(unit, unit) + 0.25 * torch.cdist(palette, palette)
    neighbours = distance.fill_diagonal_(float("inf")).argmin(1)
    return palette[neighbours[torch.cdist(targets, palette).argmin(1)]]


def train(
    weights,
    out,
    device,
    steps,
    resume,
    chroma=False,
    context=False,
    sphere=False,
    varied=False,
    hard_negatives=False,
    finishes=None,
    shape_negatives=False,
    reflections=False,
    backlight=False,
    floors=False,
    paired_shadows=False,
):
    if paired_shadows and not (floors and finishes):
        raise ValueError("Use --paired-shadows with --floors and --finishes")
    if floors and not sphere:
        raise ValueError("Use --floors with --sphere")
    if backlight and not sphere:
        raise ValueError("Use --backlight with --sphere")
    if reflections and not varied:
        raise ValueError("Use --reflections with --sphere --varied")
    if shape_negatives and not finishes:
        raise ValueError("Use --shape-negatives with --finishes")
    if finishes is not None and (not varied or len(finishes) != 2):
        raise ValueError("Use --finishes with two checkpoints, --sphere and --varied")
    material_sources = (
        [hashlib.sha256(path.read_bytes()).hexdigest() for path in finishes] if finishes else None
    )
    if hard_negatives and not varied:
        raise ValueError("Use --hard-negatives with --sphere --varied")
    if varied and not sphere:
        raise ValueError("Varied training requires --sphere")
    if sphere and (context or chroma):
        raise ValueError("Choose sphere or general colour training")
    if steps < 1:
        raise ValueError("steps must be positive")
    out.mkdir(parents=True, exist_ok=resume)
    torch.manual_seed(650)
    g = torch.Generator(device=device).manual_seed(65001)
    model = (SphereObserver() if sphere else Observer(chroma or context, context)).to(
        device, memory_format=torch.channels_last
    )
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    ckpt = out / "latest.pt"
    source = hashlib.sha256(weights.read_bytes()).hexdigest()
    start = 0
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if (
            state.get("varied", False) != varied
            or state.get("hard_negatives", False) != hard_negatives
            or state.get("reflections", False) != reflections
            or state.get("backlight", False) != backlight
            or state.get("floors", False) != floors
            or state.get("paired_shadows", False) != paired_shadows
            or state.get("material_sources") != material_sources
            or state.get("shape_negatives", False) != shape_negatives
        ):
            raise ValueError("Resume with matching training data")
        if (device, steps, source) != (state["device"], state["steps"], state["source"]):
            raise ValueError("Resume with original device, steps and geometry checkpoint")
        start = state["step"]
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
    field = load_field(weights, device)
    data = (
        spheres(
            field,
            67001,
            2048,
            finishes=finishes,
            shape_negatives=shape_negatives,
            backlight=backlight,
            floors=floors,
        )
        if sphere
        else synthetic(field, 65002, 768)
    )
    if varied:
        extra = spheres(
            field,
            67002,
            1536,
            varied=True,
            finishes=finishes,
            shape_negatives=shape_negatives,
            backlight=backlight,
            floors=floors,
        )
        data = tuple(torch.cat(pair) for pair in zip(data, extra, strict=True))
    if paired_shadows:
        extra = shadow_pairs(field, 78613, 768, finishes)
        data = tuple(torch.cat(pair) for pair in zip(data, extra, strict=True))
    if reflections:
        extra = reflective_examples(field, 71036, 1536)
        data = tuple(torch.cat(pair) for pair in zip(data, extra, strict=True))
    if context:
        extra = synthetic(field, 65400, 768, paired=True)
        data = tuple(torch.cat(pair) for pair in zip(data, extra, strict=True))
    images, labels, targets = data
    if hard_negatives:
        nearest = nearest_colours(targets)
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
        cues = targets[idx]
        if varied:
            alternate = cues.roll(1, 0)
            dissimilar = F.cosine_similarity(cues, alternate) < 0.88
            choice = torch.rand(16, device=device, generator=g)
            if hard_negatives:
                hard = choice < 0.16
                negative = hard | (dissimilar & (choice < 0.30))
                alternate = torch.where(hard[:, None], nearest[idx], alternate)
            else:
                negative = dissimilar & (choice < 0.18)
            cues = torch.where(negative[:, None], alternate, cues)
            y = y.masked_fill(negative[:, None, None], 0)
        logits = model(x, cues)
        pred = logits.sigmoid()
        loss = F.binary_cross_entropy_with_logits(logits, y, pos_weight=x.new_tensor(4.0))
        loss = loss + 1 - (2 * (pred * y).sum() + 1) / (pred.sum() + y.sum() + 1)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if step % CHECKPOINT_INTERVAL == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("nonfinite loss")
            temp = ckpt.with_suffix(".tmp")
            torch.save(
                dict(
                    steps=steps,
                    step=step,
                    model=model.state_dict(),
                    source=source,
                    varied=varied,
                    hard_negatives=hard_negatives,
                    reflections=reflections,
                    backlight=backlight,
                    floors=floors,
                    paired_shadows=paired_shadows,
                    material_sources=material_sources,
                    shape_negatives=shape_negatives,
                    device=device,
                    opt=opt.state_dict(),
                    rng=g.get_state(),
                ),
                temp,
            )
            publish(temp, ckpt)
            print(step, loss.item(), flush=True)
    temp = out / "observer.tmp"
    torch.save(model.state_dict(), temp)
    publish(temp, out / "observer.pt")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--steps", type=int, default=2500)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--chroma", action="store_true")
    p.add_argument(
        "--shape-negatives",
        action="store_true",
        help="Include small non-spheres in absent-target examples with --finishes",
    )
    p.add_argument(
        "--finishes",
        type=Path,
        nargs=2,
        metavar=("TEXTURE", "REFLECTION"),
        help="Mix learned wood and metal into sphere training",
    )
    p.add_argument(
        "--hard-negatives",
        action="store_true",
        help="Include nearest-colour sphere queries with empty masks",
    )
    p.add_argument(
        "--sphere", action="store_true", help="Specialise for a small sphere among blocks"
    )
    p.add_argument(
        "--context", action="store_true", help="Train with wider context and hard negatives"
    )
    p.add_argument(
        "--varied",
        action="store_true",
        help="Include distant cameras, shadows and mismatched queries",
    )
    p.add_argument(
        "--reflections",
        action="store_true",
        help="Add sharp metal reflectors, offscreen targets and backlighting",
    )
    p.add_argument(
        "--backlight",
        action="store_true",
        help="Reverse the key depth for 35 percent of ordinary sphere examples",
    )
    p.add_argument(
        "--floors", action="store_true", help="Vary synthetic floors independently of sphere layout"
    )
    p.add_argument(
        "--paired-shadows",
        action="store_true",
        help="Include matched sphere and non-sphere crops under the same lighting",
    )
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
