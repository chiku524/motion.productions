"""Frozen three-object checks using alternate colour masks and mixed directions."""

import argparse
import json
from pathlib import Path
import random

import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from direct import export
from learn import load_field


def prompts():
    rng = random.Random(64905)
    for i in range(16):
        color = "green" if i % 2 else "magenta"
        finish = rng.choice(("plastic", "rubber"))
        side = rng.choice(("left", "right", "centre"))
        start, end = ("right", "left") if i % 4 >= 2 else ("left", "right")
        order = (
            ("behind", "behind"),
            ("behind", "in front of"),
            ("in front of", "behind"),
            ("in front of", "in front of"),
        )[i // 4]
        first, second = rng.sample(["cube", "cylinder"], 2)
        pace = rng.choice(["quickly", "slowly"])
        prompt = (
            f"A {finish} small {color} sphere {pace} passes {order[0]} a large blue {first} "
            f"and {order[1]} a large orange {second} from {start} to {end} under light from the {side}."
        )
        yield prompt, color, order, start == "left", 24 if pace == "quickly" else 64


def score(path, color, order, rightward, n):
    frames = np.asarray(io.mimread(path))
    assert frames.shape == (n, 256, 256, 3)
    r, g, b = frames.astype(float).transpose(3, 0, 1, 2)
    mask = ((g - r > 35) & (g - b > 35)) if color == "green" else ((r - g > 35) & (b - g > 35))
    area = mask.sum((1, 2))
    x = mask.sum(1) @ (np.arange(256) + 0.5) / area.clip(1)
    assert area[0] > 90 and area[-1] > 90 and area[n // 2] > 60
    sign = 1 if rightward else -1
    assert (x[-1] - x[0]) * sign > 160
    # The first and second halves correspond to the two ordered passes.
    hidden = []
    for section, relation in zip(np.split(area, 2), order, strict=True):
        gone = np.flatnonzero(section < 4)
        if relation == "behind":
            assert len(gone) >= 2 and np.all(np.diff(gone) == 1), (path, relation, area)
        else:
            assert section.min() > 0.6 * area[0], (path, relation, area)
        hidden.append(len(gone))
    expected = np.linspace(x[0], x[-1], n)
    visible = area > 0.78 * np.median(area[[0, -1]])
    err = abs(x[visible] - expected[visible])
    assert err.max() < 4, (path, err)
    return dict(
        frames=n,
        hidden=hidden,
        measured_frames=len(err),
        max_px=float(err.max()),
        mean_px=float(err.mean()),
    ), np.hstack(frames[[0, n // 4, n // 2, 3 * n // 4, -1]])[::3, ::3]


def run(args):
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    rows = []
    samples = []
    for i, (prompt, color, order, rightward, n) in enumerate(prompts()):
        path = args.out / f"{i:02d}.mp4"
        if not args.verify_only:
            export(model, prompt, path, quality="studio", response=response)
        result, preview = score(path, color, order, rightward, n)
        rows.append(dict(prompt=prompt, **result))
        samples.append(preview)
        print(i, result, flush=True)
    (args.out / "results.json").write_text(json.dumps(rows, indent=2))
    io.imwrite(args.out / "review.png", np.vstack(samples))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("geometry", type=Path)
    p.add_argument("response", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--verify-only", action="store_true")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    run(p.parse_args())
