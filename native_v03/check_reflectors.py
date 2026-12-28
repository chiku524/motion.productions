"""Matched RGB and auxiliary-mask evaluation for real and reflected spheres."""

from pathlib import Path
import argparse
import json
import random
import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from camera import Camera, Object, render_sequence
from learn import load_field
from observer import COLORS, rgb, load_observer
from observe import estimate, sphere_scores, strongest
from reflector_guard import load_guard, save_guard, non_spherical_metal
from direct import RESOLUTIONS


def scene(rng, cue, kind):
    side = rng.choice([-1, 1])
    eye = rng.uniform(-0.1, 0.1)
    cam = Camera((eye, 1.0, 6.0), (0.0, 1.0, 0.0))
    metal = Object(
        1,
        "cube",
        (0.0, 1.0, 0.0),
        1.0,
        (1.0, 1.0, 1.0),
        "metal",
        yaw=side * rng.uniform(0.38, 0.46),
    )
    for t in np.linspace(-1, 1, 32):
        if kind == "reflected":
            x, y, z, r = side * (2.74 + 0.31 * t), 1.0, 3.45, 0.36
        else:
            x, y, z, r = side * 1.15 * t, 0.86, 2.0, 0.22
        yield (
            cam,
            [
                metal,
                Object(
                    2, "sphere", (x, y, z), r, rgb(cue), "metal" if kind == "metal" else "rubber"
                ),
            ],
        )


@torch.inference_mode()
def run(weights, out, seed, resolution, device, lighting, edge_margin, candidate="observer-foils"):
    folder = out / lighting / resolution
    folder.mkdir(parents=True)
    size = RESOLUTIONS[resolution]
    rng = random.Random(seed)
    field = load_field(weights / "edges2/geometry.pt", device)
    response = load_response(weights / "relight-632-components/response.pt", device)
    observer = load_observer(weights / candidate / "observer.pt", device)
    observer.inference_height = 144
    prior = load_observer(weights / "observer-sphere-plus/observer.pt", device)
    prior.inference_height = 144
    rows = []
    for kind in ("reflected", "direct", "metal"):
        for cue in COLORS:
            frames = list(scene(rng, cue, kind))
            side = np.sign(frames[0][1][0].yaw)
            path = folder / f"{cue}-{kind}.mp4"
            labels = []
            with io.get_writer(path, fps=16, quality=9, codec="libx264") as writer:
                for color, ids, _ in render_sequence(
                    field,
                    frames,
                    size,
                    (0.6 * side, 0.75, -0.5 if lighting == "back" else 0.65),
                    response=response,
                    fast=True,
                    shadows=True,
                    object_shadows=True,
                    object_reflections=True,
                ):
                    labels.append(ids.byte())
                    writer.append_data(color.mul(255).round().byte().cpu().numpy())
            ids = torch.stack(labels)
            truth = (ids == 2).cpu().numpy()
            assert (not truth.any()) if kind == "reflected" else truth.any((1, 2)).all()
            save_guard(path, non_spherical_metal(ids, frames[0][1]))
            video = np.stack(io.mimread(path, memtest=False))
            guard = load_guard(path, video.shape[:3])
            raw = estimate(observer, video, cue)
            earlier = estimate(prior, video, cue)
            row = dict(kind=kind, cue=cue)
            for mode, exclusion in [("rgb", None), ("guard", guard)]:
                masks = raw if exclusion is None else raw & ~exclusion
                pixels = masks.sum((1, 2))
                overlap = (masks & truth).sum((1, 2)) / np.maximum(1, (masks | truth).sum((1, 2)))
                chosen = strongest(
                    sphere_scores(observer, video, exclusion, edge_margin=edge_margin)[2]
                )
                old = earlier if exclusion is None else earlier & ~exclusion
                old_overlap = (old & truth).sum((1, 2)) / np.maximum(1, (old | truth).sum((1, 2)))
                row[mode] = dict(
                    prior_iou=float(old_overlap.mean()),
                    prior_visible=int((old.sum((1, 2)) >= 12).sum()),
                    visible=int((pixels >= 12).sum()),
                    iou=float(overlap.mean()),
                    selected=chosen,
                )
            rows.append(row)
            if cue == "green":
                io.imwrite(folder / f"{kind}.png", np.hstack([video[i] for i in (0, 16, 31)]))
        (folder / "metrics.json").write_text(json.dumps(rows, indent=2))
        for mode in ("rgb", "guard"):
            results = [r[mode] for r in rows if r["kind"] == kind]
            print(
                resolution,
                kind,
                mode,
                sum(r["visible"] for r in results),
                round(np.mean([r["iou"] for r in results]), 4),
                sum(
                    r["selected"] == (None if kind == "reflected" else c)
                    for c, r in zip(COLORS, results)
                ),
                flush=True,
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument(
        "--candidate", default="observer-foils", help="Sphere checkpoint folder in the kit"
    )
    p.add_argument("--edge-margin", action="store_true", help="Match the assisted CLI colour vote")
    p.add_argument("--lighting", choices=("front", "back"), required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--resolution", choices=RESOLUTIONS, required=True)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    run(**vars(p.parse_args()))
