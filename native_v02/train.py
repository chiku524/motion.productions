"""Train path and field on independent streamed samples, with atomic recovery."""

import argparse
from pathlib import Path
import math
import torch
from engine import Native, features, samples, target_field, target_path


def train(out, steps, device, resume):
    if steps < 1:
        raise ValueError("steps must be positive")
    out.mkdir(exist_ok=resume, parents=True)
    checkpoint = out / "latest.pt"
    torch.manual_seed(202)
    torch.set_float32_matmul_precision("high")
    g = torch.Generator(device=device).manual_seed(20202)
    model = Native().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.0025)
    start = 0
    if resume:
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        if (state["device"], state["steps"]) != (device, steps):
            raise ValueError("resume with original device and step count")
        model.load_state_dict(state["model"])
        opt.load_state_dict(state["optimizer"])
        g.set_state(state["rng"])
        start = state["step"]
    print(
        "start", start, device, sum(w.numel() for w in model.parameters()), "parameters", flush=True
    )
    kinds = torch.eye(3, device=device)
    for i in range(start, steps):
        opt.param_groups[0]["lr"] = 0.00005 + 0.00245 * (1 + math.cos(math.pi * i / steps)) / 2
        s = samples(128, g)
        error = (model.centers(s) - target_path(s)) / 64
        xy = torch.rand((128, 80, 2), generator=g, device=device) * 3 - 1.5
        xy[:, :8] *= 6
        f = features(xy)
        kind = kinds[torch.randint(3, (128, 1), generator=g, device=device)]
        light = (torch.rand(128, 1, 1, generator=g, device=device) * 2 - 1) * 0.48
        truth = target_field(f, kind, light)
        diff = model.predict(f, kind, light) - truth
        d = truth[:, :, :1]
        contour = (diff[:, :, :1].square() * (1 + 12 * (d.abs() < 0.12))).mean()
        shading = (diff[:, :, 1:].square() * (d > -0.04)).mean()
        loss = 100 * error.square().mean() + contour + 4 * shading
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        step = i + 1
        if step % 500 == 0 or step == steps:
            if not torch.isfinite(loss):
                raise ArithmeticError("nonfinite loss")
            temp = checkpoint.with_suffix(".tmp")
            torch.save(
                dict(
                    device=device,
                    steps=steps,
                    step=step,
                    model=model.state_dict(),
                    optimizer=opt.state_dict(),
                    rng=g.get_state(),
                ),
                temp,
            )
            temp.replace(checkpoint)
            print(step, loss.item(), flush=True)
    torch.save(model.state_dict(), out / "native-v02.pt")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--steps", type=int, default=10000)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resume", action="store_true")
    train(**vars(p.parse_args()))
