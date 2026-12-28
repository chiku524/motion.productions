"""Matched controlled-English comparison on decoded exports, without ground-truth masks."""

import argparse
import json
from pathlib import Path
import sys
import time

import imageio.v2 as io
import numpy as np
import torch

import direct
from learn import load_field

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_v02"))
import render as earlier  # noqa: E402

ACTIONS = [
    "bounces left",
    "bounces right",
    "passes behind a cyan ball",
    "passes in front of a cyan ball",
    "collides with a cyan ball",
]


def score(video, action):
    # Use hue differences to exclude studio backgrounds and white highlights.
    r, g, b = video.astype(float).transpose(3, 0, 1, 2)
    red = (r - g > 45) & (r - b > 45)
    cyan = (g - r > 45) & (b - r > 45)

    size = video.shape[1]

    def trajectory(mask):
        mass = mask.sum(axis=(1, 2))
        x = mask.sum(1) @ (np.arange(size) + 0.5) / mass.clip(1) / size
        y = mask.sum(2) @ (np.arange(size) + 0.5) / mass.clip(1) / size
        return x, y, mass

    x, y, area = trajectory(red)
    other, _, area2 = trajectory(cyan)
    visible = area > size**2 * 0.002
    along = x[visible]
    complete = visible[0] and visible[-1]
    change = float(x[-1] - x[0])
    facts = dict(
        horizontal_change=change,
        red_hidden_frames=int((~visible).sum()),
        red_end_area_ratio=float(area[-1] / max(area[0], 1)),
    )
    if action.startswith("bounces"):
        sign = -1 if action.endswith("left") else 1
        # Detect a visible rise after a descent, robust to different bounce timing.
        fall = np.maximum.accumulate(y) - y
        facts["rebound"] = float(fall.max())
        passed = (
            visible.all() and change * sign > 0.3 and (y.max() - y[0] > 0.25) and fall.max() > 0.12
        )
    elif action.startswith("passes"):
        behind = "behind" in action
        fraction = area if behind else area2
        retained = area2 if behind else area
        facts["back_min_fraction"] = float(fraction.min() / max(fraction[0], 1))
        facts["front_min_fraction"] = float(retained.min() / max(retained[0], 1))
        passed = (
            complete
            and change > 0.35
            and (np.diff(along) > -0.02).all()
            and facts["back_min_fraction"] < 0.68
            and facts["front_min_fraction"] > 0.75
            and 0.7 < facts["red_end_area_ratio"] < 1.3
        )
    else:
        gap = other - x
        facts["gap_at_contact"] = float(gap.min())
        passed = (
            visible.all()
            and (area2 > size**2 * 0.002).all()
            and gap.min() > 0
            and gap[0] - gap.min() > 0.2
            and gap[-1] - gap.min() > 0.2
            and x.max() - x[-1] > 0.1
            and other[-1] - other.min() > 0.1
        )
    facts["passed"] = bool(passed)
    return facts


def run(old, new, out, device, quality="baseline", response=None):
    out.mkdir(parents=True, exist_ok=True)
    baseline = earlier.load(old, device)
    model = load_field(new, device)
    if response:
        from appearance import load_response

        response = load_response(response, device)
    report = []
    reel = []
    for light in ["left", "right"]:
        for i, action in enumerate(ACTIONS):
            prompt = f"A glossy red ball {action} under light from the {light}."
            row = {"prompt": prompt, "quality": quality, "neural_response": response is not None}
            for version in ["v02", "v03"]:
                path = out / f"{light}-{i}-{version}.mp4"
                start = time.monotonic()
                if version == "v02":
                    earlier.save(path, earlier.compose(baseline, earlier.parse(prompt))[0])
                else:
                    direct.export(model, prompt, path, quality=quality, response=response)
                elapsed = time.monotonic() - start
                video = np.asarray(io.mimread(path))
                expected = (16, 128, 128, 3) if version == "v02" else (32, 256, 256, 3)
                assert video.shape == expected
                row[version] = score(video, action)
                row[version]["export_seconds"] = elapsed
                if version == "v02":
                    left = video.repeat(2, 0).repeat(2, 1).repeat(2, 2)
                else:
                    reel.append(np.concatenate((left, video), axis=2))
            report.append(row)
            print(prompt, row["v02"]["passed"], row["v03"]["passed"], flush=True)
    (out / "paired.json").write_text(json.dumps(report, indent=2))
    io.mimwrite(out / "paired.mp4", np.concatenate(reel), fps=16, codec="libx264", quality=9)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("old", type=Path)
    p.add_argument("new", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--quality", choices=("baseline", "fast", "studio"), default="baseline")
    p.add_argument("--response", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
