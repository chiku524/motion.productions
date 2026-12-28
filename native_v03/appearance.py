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
CHECKPOINT_INTERVAL = 500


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

    def coefficients(self, normal, eye, light):
        diffuse = dot(normal, light)
        facing = dot(normal, eye)
        half = dot(normal, normalize(light + eye, dim=-1))
        # Multiscale angular features resolve narrow lobes without prescribing their strengths.
        features = torch.cat([diffuse, facing, half, half.pow(16), half.pow(64)], -1)
        return self.net(features).unflatten(-1, (len(OPAQUE), 4))

    def forward(self, normal, eye, light, base, environment=studio):
        reflected = environment(2 * normal * dot(normal, eye) - eye)
        coeff = self.coefficients(normal, eye, light)
        a, b, c, d = coeff.split(1, -1)
        return a + b * base.unsqueeze(-2) + (c + d * base.unsqueeze(-2)) * reflected.unsqueeze(-2)

    def shade(self, material, position, local, normal, eye, light, base, environment=studio):
        if material not in OPAQUE:
            return shader(material, position, local, normal, eye, light, base, environment)
        return self(normal, eye, light, base, environment)[..., OPAQUE.index(material), :]


class LobeResponse(Response):
    """Fit independent highlight, diffuse and grazing responses for each finish."""

    def __init__(self):
        nn.Module.__init__(self)
        self.lobes = nn.Parameter(torch.rand(len(OPAQUE), 10) * 0.4)
        with torch.no_grad():
            # Large initial highlights slow width fitting for dim finishes.
            self.lobes[:, 0] *= 0.2
            self.lobes[:, 1] += math.log(24)
            self.lobes[:, [6, 9]] += math.log(3)

    def coefficients(self, normal, eye, light):
        amp, width, bias, slope, clear, edge, falloff, tint, rim, roll = self.lobes.unbind(-1)
        h = dot(normal, normalize(light + eye, dim=-1))
        grazing = 1 - dot(normal, eye)
        return torch.stack(
            (
                amp * h.pow(width.exp()),
                bias + slope * dot(normal, light),
                clear + edge * grazing.pow(falloff.exp()),
                tint + rim * grazing.pow(roll.exp()),
            ),
            -1,
        )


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
    state = torch.load(path, map_location="cpu", weights_only=True)
    model = LobeResponse() if "lobes" in state else Response()
    model.load_state_dict(state)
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


def targets(normal, eye, light):
    """Exact synthetic contributions in the order constant, base, reflection, tinted reflection."""
    half = dot(normal, normalize(light + eye, dim=-1))
    zero = torch.zeros_like(half)
    one = torch.ones_like(half)
    matte = 0.14 + 0.82 * dot(normal, light)
    fresnel = 0.04 + 0.96 * (1 - dot(normal, eye)) ** 5
    return torch.stack(
        [
            torch.cat([0.035 * half**10, matte, zero, zero], -1),
            torch.cat([0.72 * half**80, matte, 0.42 * fresnel, zero], -1),
            torch.cat([0.58 * half**55, zero, 0.4 * one, 0.6 * one], -1),
        ],
        -2,
    )


def train(out, device, steps, resume, objective="rgb", seed=631):
    if steps < 1:
        raise ValueError("Steps must be positive")
    if objective not in ("rgb", "components", "lobes") or not 0 <= seed < 2**32:
        raise ValueError("Expected rgb, components or lobes and an unsigned 32-bit seed")
    out.mkdir(exist_ok=resume, parents=True)
    torch.manual_seed(seed)
    g = torch.Generator(device=device).manual_seed(seed * 100 + 1)
    compact = objective == "lobes"
    model = (LobeResponse() if compact else Response()).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.003, weight_decay=0 if compact else 0.01)
    ckpt = out / "latest.pt"
    start = 0
    if resume:
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        if (objective, seed) != (state.get("objective", "rgb"), state.get("seed", 631)):
            raise ValueError("Use original objective and seed")
        if (device, steps) != (state["device"], state["steps"]):
            raise ValueError("Use original device and step count")
        start = state["step"]
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["opt"])
        g.set_state(state["rng"])
    else:
        (out / "initial.json").write_text(json.dumps(evaluate(model, device), indent=2))
    for step in range(start + 1, steps + 1):
        schedule = 1 + math.cos(math.pi * (step - 1) / steps)
        opt.param_groups[0]["lr"] = (
            1e-6 + 0.0125 * schedule if compact else 0.000025 + 0.0014875 * schedule
        )
        batch = sample(4096, g)
        if objective in ("components", "lobes"):
            delta = model.coefficients(*batch[:3]) - targets(*batch[:3])
        else:
            delta = model(*batch) - reference(*batch)
        loss = delta.square().mean() if compact else (delta.square() + 0.01 * delta.abs()).mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if step % CHECKPOINT_INTERVAL == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("Nonfinite response loss")
            tmp = ckpt.with_suffix(".tmp")
            torch.save(
                dict(
                    steps=steps,
                    seed=seed,
                    objective=objective,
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
    p.add_argument("--objective", choices=("rgb", "components", "lobes"), default="rgb")
    p.add_argument("--seed", type=int, default=631)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resume", action="store_true")
    torch.set_num_threads(4)
    train(**vars(p.parse_args()))
