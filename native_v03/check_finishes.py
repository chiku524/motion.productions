"""Compare sphere masks and colour decisions across controlled material changes."""

import argparse
import json
from pathlib import Path
import random
import re

import imageio.v2 as io
import numpy as np
import torch

from check_tracking import metrics, palette_shots
from direct import RESOLUTIONS
from ground import FLOORS
from observe import estimate, require_presence, select_colour, sphere_scores, strongest
from observer import COLORS, load_observer
from take import take


def shots(seed):
    rng = random.Random(seed + 540)
    for name in ("original", "wooden", "satin metal"):
        for cue, prompt in palette_shots(seed):
            if cue is None:
                continue
            if name != "original":
                prompt = re.sub("plastic|rubber", name, prompt)
            yield name, cue, prompt
        finish = name if name != "original" else "plastic"
        for j in range(6):
            cue, other = rng.sample(COLORS, 2)
            shape = ("cube", "cylinder", "cone")[j % 3]
            if j % 2:
                action = f"passes behind a large {other} cube under light moving from left to right with a tracking camera"
            else:
                action = (
                    f"stands directly behind a medium {other} cylinder with a truck left camera"
                )
            yield name, None, f"a small {finish} {cue} {shape} {action}"


@torch.inference_mode()
def decisions(model, video):
    """Compare the existing frame count rule and two experimental pooling areas."""
    counts, fixed, scaled = sphere_scores(model, video)
    return dict(
        count=select_colour(counts, len(video)), fixed=strongest(fixed), scaled=strongest(scaled)
    )


def summarize(rows, name):
    masks = [row[name] for row in rows if row["expected"] is not None]
    controls = [row[name] for row in rows if row["expected"] is None]
    visible = sum(m["visible"] for m in masks)
    return dict(
        clips=len(rows),
        correct=sum(r[name]["scaled"] == r["expected"] for r in rows),
        absent=len(controls),
        false_colours=sum(m["scaled"] is not None for m in controls),
        mean_iou=sum(m["overlap_sum"] for m in masks) / visible if visible else None,
        matched=sum(m["matched"] for m in masks),
        returns=sum(m["returns"] for m in masks),
        hidden_false_frames=sum(m["false_positive"] for m in masks),
    )


def run(weights, out, resolution, seed, device, existing, candidate=None, floors=False):
    if floors:
        folders = {"floors": "observer-floors"}
        if candidate:
            folders["candidate"] = candidate
        else:
            folders["controls"] = "observer-foils"
    elif candidate:
        folders = {"candidate": candidate}
    else:
        folders = {
            "prior": "observer-sphere-plus",
            "materials": "observer-finishes",
            "controls": "observer-foils",
        }
    models = {
        name: load_observer(weights / folder / "observer.pt", device)
        for name, folder in folders.items()
    }
    out.mkdir(parents=True)
    rows = []
    for i, (material, cue, prompt) in enumerate(shots(seed)):
        floor = FLOORS[(i + seed) % len(FLOORS)] if floors else None
        dest = (existing or out) / str(i)
        if not existing:
            take(
                prompt,
                dest,
                weights=weights,
                device=device,
                resolution=resolution,
                buffers=bool(cue),
                floor=floor,
            )
        meta = json.loads((dest / "take.json").read_text())
        assert meta.get("floor") == floor
        assert meta["prompt"] == prompt and meta["framing"] == "fit"
        video = np.stack(io.mimread(dest / "take.mp4", memtest=False))
        assert video.shape == (32, *reversed(RESOLUTIONS[resolution]), 3)
        row = dict(prompt=prompt, expected=cue, material=material)
        if floor:
            row["floor"] = floor
        if cue:
            with np.load(dest / "take.npz", allow_pickle=False) as data:
                truth = data["instance_id"] == 1
        for name, model in models.items():
            model.inference_height = 192 if "truck" in prompt else 144
            result = {} if name == "prior" else decisions(model, video)
            if cue:
                result.update(metrics(estimate(model, video, cue), truth))
            row[name] = result
        rows.append(row)
        if (i + 1) % 17 == 0:
            (out / "metrics.json").write_text(json.dumps(rows, indent=2))
            print(resolution, material, flush=True)
    results = {k: summarize(rows, k) for k in models if k != "prior"}
    report = dict(seed=seed, resolution=resolution, models=folders, results=results)
    if floors and candidate:
        votes = [require_presence(r["floors"]["scaled"], r["candidate"]["scaled"]) for r in rows]
        report["presence_gate"] = dict(
            correct=sum(v == r["expected"] for v, r in zip(votes, rows, strict=True)),
            false_colours=sum(
                v is not None and r["expected"] is None for v, r in zip(votes, rows, strict=True)
            ),
        )
    (out / "summary.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(results))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument(
        "--floors",
        action="store_true",
        help="Compare floor training with the grid-only shape controls on textured shots",
    )
    p.add_argument("--candidate", help="Evaluate one alternative observer folder")
    p.add_argument("--resolution", choices=RESOLUTIONS, default="256x256")
    p.add_argument("--seed", type=int, default=130152)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--existing", type=Path, help="Reuse an existing matching set of numbered takes")
    torch.set_num_threads(4)
    run(**vars(p.parse_args()))
