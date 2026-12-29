"""Synthetic rough reflection experiment. Learn a filtered environment from scratch."""

import argparse
from pathlib import Path
import math
import torch
import json
from torch import nn
from torch.nn.functional import normalize
from materials import studio, shader
from appearance import dot
from environments import MAPS, fill_sunset

PROBES = ("softbox", "sunset", "overcast")


def probes(ray):
    return torch.cat([MAPS[name](ray) for name in PROBES], -1)


class MultiMap(nn.Module):
    """Joint filtered RGB for three reflection maps in PROBES order."""

    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        inputs = {"maps-basic": 4, "projected": 10, "sky": 13}[mode]
        self.layers = nn.Sequential(
            nn.Linear(inputs, 64),
            nn.SiLU(),
            nn.Linear(64, 64),
            nn.SiLU(),
            nn.Linear(64, 64),
            nn.SiLU(),
            nn.Linear(64, 9),
        )

    def forward(self, ray, w):
        p = torch.cat([ray, w], -1)
        if self.mode != "maps-basic":
            x, y, z = ray.split(1, -1)
            # Approximate the projected footprint of the strip and horizon.
            axis = x + 0.21 * z
            v = w.square()
            gain = (1 + 128 * v * (1.0441 - axis.square()).clamp_min(0)).rsqrt()
            strip = torch.exp(-64 * (axis * gain).square()) * gain
            fade = (1 + 64 * v * (1 - y.square()).clamp_min(0)).rsqrt()
            sun = torch.exp(-16 * ((y - 0.08) * fade).square()) * fade
            horizon = torch.sigmoid(14 * y * (1 + 77 * v).rsqrt())
            p = torch.cat(
                [
                    p,
                    gain,
                    strip,
                    fade,
                    sun,
                    horizon,
                    strip * torch.sigmoid(12 * (y + 0.3) * (1 + 56 * v).rsqrt()),
                ],
                -1,
            )
            if self.mode == "sky":
                p = torch.cat(
                    [p, sun * (1 + x), torch.sigmoid(6 * y * (1 + 14 * v).rsqrt()), y * horizon], -1
                )
        return self.layers(p)


class SelectedMap(nn.Module):
    def __init__(self, model, name):
        super().__init__()
        self.model = model
        self.environment_name = name
        self.offset = None if name == "sunset-fill" else 3 * PROBES.index(name)

    def forward(self, ray, w):
        rgb = self.model(ray, w)
        if self.offset is None:
            _, warm, cloudy = rgb.split(3, -1)
            return fill_sunset(warm, cloudy)
        return rgb[..., self.offset : self.offset + 3]


class MetalResponse:
    """Replace metal only. The highlight is separate from the studio reflection."""

    def __init__(self, reflection, roughness, response=None):
        if roughness is None or not 0.035 <= roughness <= 0.45:
            raise ValueError("Use --roughness from 0.035 to 0.45 with --reflection")
        self.reflection = reflection
        self.environment = getattr(response, "environment", studio)
        self.roughness = roughness
        self.texture = getattr(response, "texture", None)
        self.other = response.shade if response is not None else shader

    def shade(self, material, position, local, normal, eye, light, base):
        if material != "metal":
            return self.other(material, position, local, normal, eye, light, base)
        ray = 2 * normal * dot(normal, eye) - eye
        w = self.roughness
        env = torch.cat(
            [
                self.reflection(chunk, torch.full_like(chunk[:, :1], w))
                for chunk in ray.reshape(-1, 3).split(32768)
            ]
        ).reshape_as(ray)
        exponent = 55 / (1 + 13.75 * w * w)
        half = dot(normal, normalize(eye + light, dim=-1))
        return (0.4 + 0.6 * base) * env + (0.58 * (exponent + 2) / 57) * half**exponent


def disk(n, device):
    i = torch.arange(n, device=device, dtype=torch.float32)
    # Equal-probability samples of an isotropic two-dimensional Gaussian
    a = i * (math.pi * (3 - math.sqrt(5)))
    r = (-2 * ((i + 0.5) / n).log()).sqrt()
    return torch.stack([r * a.cos(), r * a.sin()], 1)


def target(ray, width, samples, angle=0.0, environment=studio):
    # Orthonormal axes in tangent plane.
    a = torch.as_tensor(angle, device=ray.device)
    xx, yy = samples.T
    x = xx * a.cos() - yy * a.sin()
    y = xx * a.sin() + yy * a.cos()
    base = torch.where(
        (ray[:, 1:2].abs() < 0.95), ray.new_tensor([0, 1, 0]), ray.new_tensor([1, 0, 0])
    )
    u = normalize(torch.linalg.cross(base.expand_as(ray), ray), dim=-1)
    v = torch.linalg.cross(ray, u)
    d = (
        ray[:, None, :]
        + (u * width)[:, None, :] * x[..., None]
        + (v * width)[:, None, :] * y[..., None]
    )
    return environment(normalize(d, dim=-1)).mean(1)


class Baseline(nn.Module):
    def __init__(self, features=True):
        super().__init__()
        self.features = features
        self.layers = nn.Sequential(
            nn.Linear(15 if features else 3, 64),
            nn.SiLU(),
            nn.Linear(64, 64),
            nn.SiLU(),
            nn.Linear(64, 64),
            nn.SiLU(),
            nn.Linear(64, 3),
        )
        self.register_buffer("bands", torch.tensor([2.0, 5.0, 11.0]))

    def forward(self, ray, w):
        xy = ray[..., :2]
        p = torch.cat([xy, w], -1)
        if self.features:
            f = xy[..., None] * self.bands
            p = torch.cat([p, f.cos().flatten(-2), f.sin().flatten(-2)], -1)
        return self.layers(p)


def batch(n, g):
    ray = normalize(torch.randn((n, 3), device=g.device, generator=g), dim=-1)
    w = 0.035 + 0.415 * torch.rand((n, 1), device=g.device, generator=g)
    return ray, w


class Reflection(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Linear(10, 48),
            nn.SiLU(),
            nn.Linear(48, 48),
            nn.SiLU(),
            nn.Linear(48, 48),
            nn.SiLU(),
            nn.Linear(48, 3),
        )
        self.register_buffer("sky", torch.tensor([0.75, 0.85, 1.0]))
        self.register_buffer("fill", torch.tensor([0.9, 0.58, 0.3]))

    def forward(self, ray, w):
        x, y = ray[..., :2].split(1, -1)
        # Approximate projected normal moments, then regress the non-Gaussian residual.
        v = w.square()
        shrink = (1 + 2 * v).rsqrt()
        mx, my = x * shrink, y * shrink
        vx, vy = v * (1 - mx.square()), v * (1 - my.square())

        def gauss(x, v, sharp):
            q = 1 + 2 * v * sharp
            return q.rsqrt() * torch.exp(-sharp * x.square() / q)

        sky = 0.08 + 0.52 * torch.sigmoid((my + 0.15) * (0.004444 + 0.36 * vy).rsqrt())
        strip = gauss(mx + 0.53, vx, 45)
        edge = torch.sigmoid((my + 0.1) * 1.7 / w)
        warm = gauss(mx - 0.7, vx, 32)
        cut = torch.sigmoid((0.3 - my) * (0.003086 + 0.36 * vy).rsqrt())
        approximation = sky * self.sky + strip * edge + warm * cut * self.fill
        p = torch.cat([x, y, w, sky, strip, edge, warm, cut, strip * edge, warm * cut], -1)
        return approximation + 0.1 * self.layers(p)


INTERVAL = 500
MULTI_MODES = ("maps-basic", "projected", "sky")
MODES = ("informed", "basic", "bands") + MULTI_MODES


def build(mode):
    if mode in MULTI_MODES:
        return MultiMap(mode)
    if mode not in MODES:
        raise ValueError(mode)
    return Reflection() if mode == "informed" else Baseline(mode == "bands")


def load_reflection(path, device, mode="informed"):
    model = build(mode)
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    return model.to(device).eval()


def load_environment(path, device, environment):
    if environment == "studio":
        return load_reflection(path, device)
    return SelectedMap(load_reflection(path, device, "sky"), environment).eval()


@torch.inference_mode()
def evaluate(model, device, seed=45212, count=8192, samples=4096):
    environment = (
        probes
        if isinstance(model, MultiMap)
        else MAPS[getattr(model, "environment_name", "studio")]
    )
    ray, w = batch(count, torch.Generator(device=device).manual_seed(seed))
    points = disk(samples, device)
    y = torch.cat(
        [
            target(a, b, points, 0.531, environment)
            for a, b in zip(ray.split(512), w.split(512), strict=True)
        ]
    )
    d = (model(ray, w) - y).abs()
    return dict(mae=d.mean().item(), p99=d.quantile(0.99).item(), worst=d.max().item())


def fit(path, mode="informed", steps=5000, seed=455, device="cuda", resume=False):
    if steps < 1 or not 0 <= seed < 2**32:
        raise ValueError("Expected positive steps and unsigned seed")
    path.mkdir(parents=True, exist_ok=resume)
    torch.manual_seed(seed)
    model = build(mode).to(device)
    g = torch.Generator(device=device).manual_seed(seed + 10000)
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    samples = disk(128, g.device)
    start = 0
    config = dict(mode=mode, steps=steps, device=device, seed=seed)
    ckpt = path / "latest.pt"
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if state["config"] != config:
            raise ValueError("Resume requires the same training configuration")
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
        start = state["step"]
    for step in range(start + 1, steps + 1):
        opt.param_groups[0]["lr"] = 0.00003 + 0.001485 * (
            1 + math.cos(math.pi * (step - 1) / steps)
        )
        ray, w = batch(2048, g)
        truth = target(
            ray,
            w,
            samples,
            torch.rand((2048, 1), device=g.device, generator=g) * math.tau,
            probes if mode in MULTI_MODES else studio,
        )
        d = model(ray, w) - truth
        loss = (d.square() + 0.01 * d.abs()).mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if step % INTERVAL == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("Nonfinite reflection loss")
            temp = ckpt.with_suffix(".tmp")
            torch.save(
                dict(
                    config=config,
                    model=model.state_dict(),
                    opt=opt.state_dict(),
                    rng=g.get_state(),
                    step=step,
                ),
                temp,
            )
            temp.replace(ckpt)
            print(step, loss.item(), flush=True)
    weights = path / "reflection.pt"
    torch.save(model.state_dict(), weights)
    report = evaluate(load_reflection(weights, device, mode), device)
    print(report)
    (path / "metrics.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path)
    p.add_argument("--device", default="cuda")
    p.add_argument("--mode", choices=MODES, default="informed")
    p.add_argument("--steps", type=int, default=5000)
    p.add_argument("--seed", type=int, default=455)
    p.add_argument("--resume", action="store_true")
    torch.set_num_threads(4)
    fit(**vars(p.parse_args()))
