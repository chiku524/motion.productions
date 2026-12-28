"""Learn cosine-weighted sky occlusion on the floor from synthetic primitive rays."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import torch
from torch import nn
from geometry import SHAPES, rotation
from learn import load_field
from surface import first_hit


def hemisphere(device, n, phase=0.0):
    i = torch.arange(n, device=device)
    angle = i * (math.pi * (3 - math.sqrt(5))) + phase
    r = ((i + 0.5) / n).sqrt()
    return torch.stack(
        [r * torch.cos(angle), (1 - r * r).clamp_min(0).sqrt(), r * torch.sin(angle)], 1
    )


@torch.no_grad()
def dense(field, shape, xyz, n=1024, phase=0.0):
    rays = hemisphere(xyz.device, n, phase)
    return torch.cat(
        [
            first_hit(field, shape, points[:, None, :], rays).isfinite().float().mean(1)
            for points in xyz.split(1024)
        ]
    )


class Ambient(nn.Module):
    def __init__(self, edges=True):
        super().__init__()
        self.edges = edges
        width = 48 if edges else 32
        self.net = nn.Sequential(
            nn.Linear(16 if edges else 12, width),
            nn.SiLU(),
            nn.Linear(width, width),
            nn.SiLU(),
            nn.Linear(width, 1),
            nn.Sigmoid(),
        )

    def forward(self, xyz, cue):
        x, h, z = xyz.abs().unbind(1)
        a, b = torch.maximum(x, z), torch.minimum(x, z)
        r = torch.sqrt(a * a + b * b)
        gap = (h - 1).clamp_min(0.001)
        cube = cue[:, 1].bool()
        edge = torch.where(cube, a, r) - 1
        if self.edges:
            # Only the cube depends on azimuth. Preserve the angular extent
            # of both adjoining faces even as the gap tends to zero.
            a = torch.where(cube, a, r)
            b = torch.where(cube, b, torch.zeros_like(b))
        feats = [
            a,
            b,
            h,
            r,
            1 / (r * r + h * h),
            gap.log(),
            torch.atan(edge / gap),
            torch.atan((b - 1) / gap),
        ]
        if self.edges:
            feats.extend(
                [
                    torch.atan((b - 1) / torch.hypot(gap, edge)),
                    torch.atan(edge / torch.hypot(gap, b - 1)),
                    torch.atan(edge / (h + 1)),
                    torch.atan((b - 1) / (h + 1)),
                ]
            )
        return self.net(torch.cat((torch.stack(feats, 1), cue), 1)).flatten()


def sphere(xyz):
    return xyz[:, 1].abs() / xyz.square().sum(1).clamp_min(1e-8).pow(1.5)


def data(field, seed, n, k, device):
    g = torch.Generator(device=device).manual_seed(seed)
    rows = []
    for i, shape in enumerate(SHAPES):
        x, z, h = torch.rand(3, n, device=device, generator=g)
        scale = torch.where(z > 0.5, 2.0, 5.0)
        h = 1.001 + 4 * h**4
        h[::5] = 1.001
        xyz = torch.stack((x * scale, -h, ((z * 2) % 1) * scale), 1)
        cue = torch.eye(4, device=device)[i].expand(n, -1)
        label = dense(field, shape, xyz, k, seed * 0.01)
        rows.append((xyz, cue, label))
    return tuple(torch.cat(part) for part in zip(*rows))


def validate_cast(objects):
    if any(o.pitch or o.material == "glass" or o.center[1] < o.radius - 1.0e-6 for o in objects):
        raise ValueError("Ambient floor occlusion requires upright opaque objects above the floor")


def obstruction(net, obj, points, field=None):
    """Fraction of diffuse skylight blocked by one upright opaque object."""
    delta = (points - points.new_tensor(obj.center)) / obj.radius
    if obj.yaw:
        delta = delta @ rotation(obj.yaw, 0, points.device)
    flat = delta.reshape(-1, 3)
    # Exact for spheres. Outside the marked training region blend to a
    # smooth spherical approximation rather than extrapolating the network.
    result = sphere(flat).clamp(0, 1)
    if obj.shape != "sphere":
        extent = flat.abs().amax(1)
        near = (extent < 5).nonzero(as_tuple=True)[0]
        if near.numel():
            cue = flat.new_zeros(4)
            cue[SHAPES.index(obj.shape)] = 1
            values = torch.cat(
                [net(flat[idx], cue.expand(len(idx), -1)) for idx in near.split(65536)]
            )
            weight = (5 - extent[near]).clamp(0, 1)
            result[near] = torch.lerp(result[near], values, weight)
            # The fitted base can clear the floor by much less than the
            # network's minimum training gap. Resolve only a narrow band
            # at that contact edge and feather the transition.
            if field is not None and obj.center[1] < obj.radius * 1.08:
                local = flat[near]
                x, h, z = local.abs().unbind(-1)
                radial = torch.maximum(x, z) if obj.shape == "cube" else torch.hypot(x, z)
                width = torch.maximum((radial - 1).abs() / 0.04, (h - 1).abs() / 0.08)
                rim = (width < 1).nonzero(as_tuple=True)[0]
                if rim.numel():
                    idx = near[rim]
                    traced = dense(field, obj.shape, flat[idx], 512)
                    blend = (2 * (1 - width[rim])).clamp(0, 1)
                    result[idx] = torch.lerp(result[idx], traced, blend)
    return result.view(*points.shape[:-1], 1)


def load_ambient(path, device):
    weights = torch.load(path, map_location="cpu", weights_only=True)
    net = Ambient(edges=weights["net.0.weight"].shape[1] == 16)
    net.load_state_dict(weights)
    return net.to(device).eval()


@torch.no_grad()
def evaluate(net, field, device, previous=None):
    x, c, y = data(field, 74561, 4096, 4096, device)
    models = {"sphere": sphere(x), "candidate": net(x, c)}
    if previous:
        models["pilot"] = load_ambient(previous, device)(x, c)
    scores = {}
    for name, values in models.items():
        scores[name] = {
            shape: dict(mae=float(err.mean()), p99=float(err.quantile(0.99)), peak=float(err.max()))
            for shape, err in zip(SHAPES, (values - y).abs().chunk(4), strict=True)
        }
    return scores


def save(path, state):
    tmp = path.with_suffix(".tmp")
    torch.save(state, tmp)
    tmp.replace(path)


def train(geometry, out, device, steps=3000, resume=False, previous=None, baseline=False):
    if steps < 1:
        raise ValueError("Expected positive steps")
    out.mkdir(parents=True, exist_ok=resume)
    field = load_field(geometry, device)
    config = dict(
        version=1,
        geometry=hashlib.sha256(geometry.read_bytes()).hexdigest(),
        device=device,
        steps=steps,
        baseline=baseline,
    )
    torch.manual_seed(73246)
    net = Ambient(edges=not baseline).to(device)
    opt = torch.optim.AdamW(net.parameters(), lr=0.005)
    rng = torch.Generator(device=device).manual_seed(73246)
    ckpt = out / "latest.pt"
    start = 0
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if state.get("config") != config:
            raise ValueError("Resume with matching geometry, device, architecture and steps")
        net.load_state_dict(state["model"])
        opt.load_state_dict(state["optimizer"])
        rng.set_state(state["rng"])
        start = state["step"]
    if start < steps:
        x, c, y = data(field, 72353, 16384, 1024, device)
    for i in range(start + 1, steps + 1):
        idx = torch.randint(len(x), (1024,), device=device, generator=rng)
        opt.param_groups[0]["lr"] = 0.0002 + 0.0048 * (1 - i / steps)
        err = net(x[idx], c[idx]) - y[idx]
        loss = err.abs().mean() + 2 * err.square().mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if i % 500 == 0 or i == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("Non-finite loss")
            print(i, float(loss.detach()), flush=True)
            save(
                ckpt,
                dict(
                    step=i,
                    config=config,
                    model=net.state_dict(),
                    optimizer=opt.state_dict(),
                    rng=rng.get_state(),
                ),
            )
    save(out / "ambient.pt", net.state_dict())
    scores = evaluate(net, field, device, previous)
    (out / "metrics.json").write_text(json.dumps(scores, indent=2))
    for shape, values in scores["candidate"].items():
        print(shape, values)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("geometry", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--steps", type=int, default=3000)
    parser.add_argument("--resume", action="store_true")
    train(**vars(parser.parse_args()))
