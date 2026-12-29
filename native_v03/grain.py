"""Train object-local synthetic grain, keeping world lighting independent."""

import argparse
import json
import math
from pathlib import Path

import torch
from torch import nn

from materials import shader, wood_radius

MODES = ("uniform", "volume", "sin", "silu")
INTERVAL = 500


class Texture(nn.Module):
    def __init__(self, mode="uniform"):
        super().__init__()
        if mode not in MODES:
            raise ValueError(mode)
        self.mode = mode
        fourier = mode in ("uniform", "volume")
        self.layers = nn.ModuleList(
            [nn.Linear(28 if fourier else 3, 64), nn.Linear(64, 64), nn.Linear(64, 64)]
        )
        if fourier:
            self.register_buffer("bands", torch.tensor([1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0]))
        self.head = nn.Linear(64, 1)
        if mode == "sin":
            with torch.no_grad():
                for i, layer in enumerate(self.layers):
                    scale = math.sqrt(6 / 64) / 30 if i else 1 / 3
                    layer.weight.uniform_(-scale, scale)

    def forward(self, p):
        if hasattr(self, "bands"):
            x, y, z = p.unbind(-1)
            f = torch.stack([wood_radius(x, y, z), y], -1).unsqueeze(-1) * self.bands
            p = torch.cat([f.sin(), f.cos()], -1).flatten(-2)
        for layer in self.layers:
            v = layer(p)
            p = torch.sin(30 * v) if self.mode == "sin" else nn.functional.silu(v)
        return 0.65 + 0.22 * self.head(p)


class WoodResponse:
    def __init__(self, texture, response=None):
        self.texture = texture
        self.other = response.shade if response is not None else shader

    def grain(self, local):
        return torch.cat(
            [self.texture(chunk) for chunk in local.reshape(-1, 3).split(32768)]
        ).reshape(*local.shape[:-1], 1)

    def shade(self, material, *args):
        if material == "wood":
            return shader(material, *args, texture=self.grain)
        return self.other(material, *args)


def load_texture(path, device, mode="uniform"):
    model = Texture(mode)
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    return model.to(device).eval()


def batch(g, n, uniform=False):
    xyz = torch.rand((n, 3), device=g.device, generator=g) * 2 - 1
    if uniform:
        # Cover even the rare outer rings at the corners of the unit cube.
        y = xyz[:, 1] * 1.01
        radius = (xyz[:, 0] + 1) * 1.05
        xyz = torch.stack(
            [radius - 0.16 * torch.sin(3 * y) - 0.42, y, torch.full_like(y, -0.32)], 1
        )
    up = xyz.new_tensor([0.0, 1.0, 0.0])
    target = (shader("wood", None, xyz, up, up, up, up)[..., :1] - 0.07) / 0.97
    return xyz, target


def save(path, data):
    temp = path.with_suffix(".tmp")
    torch.save(data, temp)
    temp.replace(path)


def fit(path, mode="uniform", steps=6000, device="cuda", resume=False):
    if steps < 1:
        raise ValueError("Expected positive training steps")
    path.mkdir(parents=True, exist_ok=resume)
    torch.manual_seed(107)
    g = torch.Generator(device=device).manual_seed(10754)
    model = Texture(mode).to(device)
    opt = torch.optim.AdamW(model.parameters())
    held, target = batch(torch.Generator(device=device).manual_seed(10755), 65536)
    config = dict(mode=mode, steps=steps, device=device)
    first, report = 0, []
    if resume:
        state = torch.load(path / "latest.pt", map_location="cpu", weights_only=True)
        if config != state["config"]:
            raise ValueError("Resume requires the original mode, device and schedule")
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
        report = state["report"]
        first = report[-1]["step"] + 1
    for step in range(first, steps + 1):
        if step:
            lr = 0.00018 if mode == "sin" else 0.002
            opt.param_groups[0]["lr"] = lr * (
                0.02 + 0.49 * (1 + math.cos(math.pi * (step - 1) / steps))
            )
            p, y = batch(g, 8192, mode == "uniform")
            loss = ((model(p) - y) / 0.22).square().mean()
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
        if step % INTERVAL == 0 or step == steps:
            with torch.no_grad():
                err = (model(held) - target).abs()
                if not torch.isfinite(err).all():
                    raise ArithmeticError("Nonfinite validation")
                report.append(dict(step=step, mae=err.mean().item(), p99=err.quantile(0.99).item()))
            save(
                path / "latest.pt",
                dict(
                    config=config,
                    report=report,
                    model=model.state_dict(),
                    opt=opt.state_dict(),
                    rng=g.get_state(),
                ),
            )
            print(report[-1], flush=True)
    save(path / "texture.pt", model.state_dict())
    with torch.no_grad():
        torch.testing.assert_close(
            load_texture(path / "texture.pt", device, mode)(held), model(held)
        )
    (path / "report.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--mode", choices=MODES, default="uniform")
    parser.add_argument("--steps", type=int, default=6000)
    parser.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    parser.add_argument("--resume", action="store_true")
    torch.set_num_threads(4)
    fit(**vars(parser.parse_args()))
