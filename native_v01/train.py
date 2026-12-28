"""Stream synthetic labels into a randomly initialised native renderer."""

import argparse
import json
import math
from pathlib import Path
import torch
from torch.nn import functional as F
from model import BG, FLOOR, FRAMES, Native, grid, scenes


def trajectory(s):
    # Time in units of the initial free fall. End at second contact.
    t = torch.linspace(0, 1, FRAMES, device=s.device)
    elapsed = t * (1 + 2 * s[:, 4:5])
    h = torch.where(
        elapsed <= 1, 1 - elapsed.square(), (elapsed - 1) * (2 * s[:, 4:5] - (elapsed - 1))
    )
    return torch.stack([torch.lerp(s[:, :1], s[:, 1:2], t), FLOOR - s[:, 3:4] - s[:, 2:3] * h], -1)


def labels(xy, rgb):
    d = xy.square().sum(-1, keepdim=True)
    z = (1 - d).clamp_min(0).sqrt()
    light = (-0.48 * xy[:, :, :1] - 0.6 * xy[:, :, 1:] + 0.64 * z).clamp(0, 1)
    return rgb * (0.3 + 0.7 * light), (d <= 1).float()


@torch.no_grad()
def evaluate(model, device):
    samples = scenes(64, torch.Generator(device=device).manual_seed(90210))
    errors, scores, colors = [], [], []
    for s in samples.split(4):
        truth = trajectory(s)
        errors.append((model.centers(s) - truth).norm(dim=-1).flatten())
        repeated = s.repeat_interleave(FRAMES, 0)
        xy = (grid(device) - truth.reshape(-1, 1, 2)) / repeated[:, None, 3:4]
        rgb, mask = labels(xy, repeated[:, None, 5:])
        output = model(s).view(len(repeated), -1, 3)
        # Measure visible pixels from the final composite, not the path head alone.
        pred = (output - s.new_tensor(BG)).abs().amax(-1, keepdim=True) > 0.045
        union = pred | mask.bool()
        scores.append(((pred & mask.bool()).sum(1) / union.sum(1)).flatten())
        colors.append((((output - rgb).abs() * mask).sum((1, 2)) / (3 * mask.sum((1, 2)))))
    err = torch.cat(errors)
    return dict(
        mean_center_px=err.mean().item(),
        p95_center_px=err.quantile(0.95).item(),
        mean_visible_iou=torch.cat(scores).mean().item(),
        foreground_mae=torch.cat(colors).mean().item(),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--steps", type=int, default=5000)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    a = p.parse_args()
    if a.steps < 1:
        p.error("steps must be positive")
    a.out.mkdir(parents=True, exist_ok=a.resume)
    where = a.out / "latest.pt"
    device = torch.device(a.device)
    torch.manual_seed(524)
    torch.set_float32_matmul_precision("high")
    g = torch.Generator(device=device).manual_seed(5241)
    m = Native().to(device)
    opt = torch.optim.AdamW(m.parameters(), lr=0.003)
    start = 0
    if a.resume:
        state = torch.load(where, map_location="cpu", weights_only=True)
        if state["steps"] != a.steps or state["device"] != str(device):
            p.error("resume with the original steps and device")
        m.load_state_dict(state["model"])
        opt.load_state_dict(state["optimizer"])
        g.set_state(state["rng"])
        start = state["step"]
    print("training", device, sum(w.numel() for w in m.parameters()), "parameters", flush=True)
    if not start:
        initial = evaluate(m, device)
        print("initial", initial, flush=True)
        (a.out / "initial.json").write_text(json.dumps(initial, indent=2))
    for i in range(start, a.steps):
        opt.param_groups[0]["lr"] = 0.00012 + 0.00288 * (1 + math.cos(math.pi * i / a.steps)) / 2
        s = scenes(128, g)
        delta = (m.centers(s) - trajectory(s)) / 64
        xy = torch.rand((128, 64, 2), generator=g, device=device) * 3 - 1.5
        xy[:, :8] *= 6
        rgb, mask = labels(xy, s[:, None, 5:])
        color, alpha = m.pixels(xy, s[:, None, 5:])
        loss = (
            delta.square().mean() * 100
            + F.binary_cross_entropy(alpha, mask)
            + ((color - rgb).square() * mask).mean() * 8
        )
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        step = i + 1
        if step % 500 == 0 or step == a.steps:
            if not torch.isfinite(loss):
                raise RuntimeError("nonfinite loss")
            tmp = where.with_suffix(".tmp")
            torch.save(
                dict(
                    step=step,
                    steps=a.steps,
                    device=str(device),
                    model=m.state_dict(),
                    rng=g.get_state(),
                    optimizer=opt.state_dict(),
                ),
                tmp,
            )
            tmp.replace(where)
            print(step, loss.item(), flush=True)
    # Reload the saved weights for the final evaluation.
    m.load_state_dict(torch.load(where, weights_only=True, map_location="cpu")["model"])
    metrics = evaluate(m, device)
    print(metrics)
    (a.out / "metrics.json").write_text(json.dumps(metrics, indent=2))
    torch.save(m.state_dict(), a.out / "native-v01.pt")


if __name__ == "__main__":
    main()
