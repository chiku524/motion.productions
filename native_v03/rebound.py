"""Fit a compact inverse map from sampled height and travel goals to launch parameters.

Only the controller is learned. The forward path always comes from motion.simulate.
"""

import argparse
import json
import math
from pathlib import Path
import random
import time

import torch
from torch import nn
from motion import Ball, simulate

DURATION = 31 / 16
GRAVITY = 9.81


def roll(radius, drop, vx, e, mu):
    return [
        row[0]
        for row in simulate([Ball(0, radius + drop, vx, 0, radius)], friction=mu, restitution=e)
    ]


def measure(states):
    start = states[0]
    drop = start.y - start.radius
    first = math.ceil(math.sqrt(2 * drop / GRAVITY) * 16)
    peak = max(b.y - start.radius for b in states[first:])
    return peak / drop, states[-1].x - start.x


def solve(radius, drop, fraction, distance, mu):
    """Solve the sampled peak directly, then correct horizontal travel."""
    fall = math.sqrt(2 * drop / GRAVITY)
    impact = GRAVITY * fall
    # The first flight reaches the requested clearance on at least one
    # frame if we take the smallest required upward speed across samples.
    times = (i / 16 - fall for i in range(1, 32) if i / 16 > fall)
    e = min((fraction * drop / t + 0.5 * GRAVITY * t) / impact for t in times)
    vx = distance / DURATION
    x = roll(radius, drop, vx, e, mu)[-1].x
    # In the calibrated range there is no horizontal stop, so friction removes
    # the same distance for any launch speed at this restitution.
    return vx + (distance - x) / DURATION, e


def dataset(seed, n):
    rng = random.Random(seed)
    features = []
    targets = []
    while len(features) < n:
        r = rng.uniform(0.2, 0.7)
        drop = rng.uniform(1.85, 2.8)
        vx = rng.uniform(1.05, 2.20)
        e = rng.uniform(0.30, 0.97)
        mu = rng.uniform(0.004, 0.036)
        states = roll(r, drop, vx, e, mu)
        if states[-1].vx < 0.05:
            continue
        fraction, distance = measure(states)
        features.append((drop, fraction, distance, mu))
        targets.append((vx, e))
    return torch.tensor(features), torch.tensor(targets)


class Controller(nn.Module):
    def __init__(self, timing=False):
        super().__init__()
        self.timing = timing
        self.net = nn.Sequential(
            nn.Linear(8 if timing else 4, 32),
            nn.SiLU(),
            nn.Linear(32, 32),
            nn.SiLU(),
            nn.Linear(32, 2),
        )
        self.register_buffer("offset", torch.tensor([2.35, 0.45, 2.9, 0.02]))
        self.register_buffer("scale", torch.tensor([0.5, 0.45, 1.5, 0.016]))

    def forward(self, x):
        features = (x - self.offset) / self.scale
        if self.timing:
            # The continuous apex rarely falls on the output frame grid.
            drop_time = (2 * x[..., 0] / GRAVITY).sqrt()
            e = x[..., 1].sqrt()
            peak = 16 * drop_time * (1 + e)
            extra = [4 * (peak - peak.round()).square()]
            contact = drop_time
            flight = 2 * drop_time
            for _ in range(3):
                flight = flight * e
                contact = contact + flight
                extra.append((DURATION - contact).relu())
            features = torch.cat((features, torch.stack(extra, dim=-1)), dim=-1)
        correction = self.net(features)
        # Learn the residual over a frictionless continuous-time launch.
        base = torch.stack((x[..., 2] / DURATION, x[..., 1].sqrt()), dim=-1)
        return base + correction * correction.new_tensor([0.25, 0.005])


@torch.inference_mode()
def predict(net, drop, fraction, distance, mu):
    if not (
        1.95 <= drop <= 2.7
        and 0.12 <= fraction <= 0.90
        and 2.15 <= distance <= 3.45
        and 0.006 <= mu <= 0.03
    ):
        raise ValueError("Requested rebound is outside the controller's supported range")
    vx, e = net(torch.tensor([drop, fraction, distance, mu])).tolist()
    if not (0 < vx < 3 and 0 < e <= 1):
        raise ValueError("Invalid predicted launch")
    return vx, e


def load_controller(path):
    state = torch.load(path, map_location="cpu", weights_only=True)
    net = Controller(timing=state["net.0.weight"].shape[1] == 8)
    net.load_state_dict(state)
    return net.eval()


def save(data, path):
    tmp = path.with_suffix(".partial")
    torch.save(data, tmp)
    for i in range(8):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if i == 7:
                raise
            time.sleep(min(0.05 * 2**i, 1.0))


def train(out, steps, resume, timing=False):
    if steps < 1:
        raise ValueError("Positive step count required")
    out.mkdir(parents=True, exist_ok=resume)
    torch.manual_seed(68200)
    model = Controller(timing)
    rng = torch.Generator().manual_seed(68201)
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    start = 0
    checkpoint = out / "latest.pt"
    if resume:
        saved = torch.load(checkpoint, map_location="cpu", weights_only=True)
        if saved["steps"] != steps:
            raise ValueError("Use original step count")
        start = saved["step"]
        model.load_state_dict(saved["model"])
        opt.load_state_dict(saved["opt"])
        rng.set_state(saved["rng"])
    x, y = dataset(68202, 8192)
    print(
        "parameters",
        sum(p.numel() for p in model.parameters()),
        "training scenes",
        len(x),
        flush=True,
    )
    scale = x.new_tensor([0.25, 0.005])
    for i in range(start + 1, steps + 1):
        ids = torch.randint(len(x), (256,), generator=rng)
        opt.param_groups[0]["lr"] = 0.00004 + 0.00148 * (1 + math.cos(math.pi * (i - 1) / steps))
        loss = ((model(x[ids]) - y[ids]) / scale).square().mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if i % 1000 == 0 or i == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("nonfinite loss")
            save(
                dict(
                    step=i,
                    steps=steps,
                    model=model.state_dict(),
                    opt=opt.state_dict(),
                    rng=rng.get_state(),
                ),
                checkpoint,
            )
            print(i, float(loss.detach()), flush=True)
    save(model.state_dict(), out / "controller.pt")


def test(out, seed, n=1024):
    net = load_controller(out / "controller.pt")
    rng = random.Random(seed)
    rows = {"continuous": [], "learned": [], "sampled": []}
    for i in range(n):
        radius = rng.uniform(0.21, 0.68)
        drop = rng.uniform(1.95, 2.7)
        fraction = rng.uniform(0.12, 0.90)
        distance = rng.uniform(2.15, 3.45)
        mu = rng.uniform(0.006, 0.03)
        for key in rows:
            if key == "continuous":
                vx, e = distance / DURATION, math.sqrt(fraction)
            elif key == "learned":
                vx, e = predict(net, drop, fraction, distance, mu)
            else:
                vx, e = solve(radius, drop, fraction, distance, mu)
            states = roll(radius, drop, vx, e, mu)
            assert all(b.y >= radius and b.vx >= 0 for b in states)
            height, x = measure(states)
            rows[key].append([abs(height - fraction) * drop, abs(x - distance)])
    report = {}
    for key, vals in rows.items():
        errors = torch.tensor(vals)
        report[key] = {
            "mean": errors.mean(0).tolist(),
            "max": errors.amax(0).tolist(),
            "p95": errors.quantile(0.95, dim=0).tolist(),
        }
    print(report)
    (out / f"test-{seed}.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--steps", type=int, default=8000)
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--timing", action="store_true", help="Include contact and frame timing features"
    )
    p.add_argument("--test-only", action="store_true")
    p.add_argument("--seed", type=int, default=68203)
    args = p.parse_args()
    torch.set_num_threads(1)
    if not args.test_only:
        train(args.out, args.steps, args.resume, args.timing)
    test(args.out, args.seed)
