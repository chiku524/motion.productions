"""Learn opaque material response from the local synthetic shader, without textures or photos."""

import argparse
import json
import math
from pathlib import Path
import torch
from torch import nn
from torch.nn.functional import normalize
from materials import shader, studio

OPAQUE = ("rubber", "plastic", "metal")


def dot(a, b):
    return (a * b).sum(-1, keepdim=True).clamp(0, 1)


class Response(nn.Module):
    """Shared angular network with four transport coefficients per finish."""

    def __init__(self):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(5, 48),
            nn.SiLU(),
            nn.Linear(48, 48),
            nn.SiLU(),
            nn.Linear(48, 4 * len(OPAQUE)),
        )

    def forward(self, normal, eye, light, base):
        diffuse = dot(normal, light)
        facing = dot(normal, eye)
        half = dot(normal, normalize(light + eye, dim=-1))
        reflected = studio(2 * normal * facing - eye)
        # Multiscale angular features resolve narrow lobes without prescribing their strengths.
        features = torch.cat([diffuse, facing, half, half.pow(16), half.pow(64)], -1)
        coeff = self.net(features).unflatten(-1, (len(OPAQUE), 4))
        a, b, c, d = coeff.split(1, -1)
        return a + b * base.unsqueeze(-2) + (c + d * base.unsqueeze(-2)) * reflected.unsqueeze(-2)

    def shade(self, material, position, local, normal, eye, light, base):
        if material not in OPAQUE:
            return shader(material, position, local, normal, eye, light, base)
        return self(normal, eye, light, base)[..., OPAQUE.index(material), :]


def sample(n, g):
    def vectors():
        return normalize(torch.randn(n, 3, generator=g, device=g.device), dim=-1)

    normal, eye, light = vectors(), vectors(), vectors()
    eye = torch.where((normal * eye).sum(-1, keepdim=True) < 0, -eye, eye)
    # Include direct highlights as well as independent incident light.
    mirror = 2 * dot(normal, eye) * normal - eye
    light[: n // 3] = normalize(mirror[: n // 3] + 0.125 * light[: n // 3], dim=-1)
    base = torch.rand(n, 3, generator=g, device=g.device)
    return normal, eye, light, base


def reference(normal, eye, light, base):
    return torch.stack([shader(m, None, None, normal, eye, light, base) for m in OPAQUE], -2)


def load_response(path, device):
    model = Response()
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    return model.to(device).eval()


@torch.no_grad()
def evaluate(model, device):
    inputs = sample(65536, torch.Generator(device=device).manual_seed(63142))
    diff = (model(*inputs) - reference(*inputs)).abs()
    n, e, light, _ = inputs
    highlight = dot(n, normalize(e + light, dim=-1)).squeeze(-1) > 0.99
    return {
        name: dict(
            mae=diff[:, j].mean().item(),
            p99=diff[:, j].quantile(0.99).item(),
            highlight_mae=diff[highlight, j].mean().item(),
        )
        for j, name in enumerate(OPAQUE)
    }


def train(out, device, steps, resume):
    if steps < 1:
        raise ValueError("Steps must be positive")
    out.mkdir(exist_ok=resume, parents=True)
    torch.manual_seed(631)
    g = torch.Generator(device=device).manual_seed(63101)
    model = Response().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    ckpt = out / "latest.pt"
    start = 0
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if (device, steps) != (state["device"], state["steps"]):
            raise ValueError("Use original device and step count")
        start = state["step"]
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
    else:
        (out / "initial.json").write_text(json.dumps(evaluate(model, device), indent=2))
    for step in range(start + 1, steps + 1):
        opt.param_groups[0]["lr"] = 0.000025 + 0.0014875 * (
            1 + math.cos(math.pi * (step - 1) / steps)
        )
        batch = sample(4096, g)
        delta = model(*batch) - reference(*batch)
        loss = (delta.square() + 0.01 * delta.abs()).mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if step % 500 == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("Nonfinite response loss")
            tmp = ckpt.with_suffix(".tmp")
            torch.save(
                dict(
                    steps=steps,
                    device=device,
                    step=step,
                    model=model.state_dict(),
                    opt=opt.state_dict(),
                    rng=g.get_state(),
                ),
                tmp,
            )
            tmp.replace(ckpt)
            print(step, loss.item(), flush=True)
    weights = out / "response.pt"
    torch.save(model.state_dict(), weights)
    result = evaluate(load_response(weights, device), device)
    print(result, flush=True)
    (out / "metrics.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--steps", type=int, default=6000)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resume", action="store_true")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
