"""Track a small sphere through a foreground occlusion against a curved mirror."""

import argparse
import json
from pathlib import Path
import random
import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from camera import Camera, Object, render_sequence
from check_tracking import metrics
from direct import RESOLUTIONS
from grain import WoodResponse, load_texture
from learn import load_field
from observe import estimate
from observer import COLORS, load_observer, rgb
from reflector_guard import non_spherical_metal, save_guard, load_guard


def crossing(seed, cue, finish):
    rng = random.Random(seed)
    side = rng.choice((-1, 1))
    mirror = Object(1, "cylinder", (rng.uniform(-0.25, 0.25), 1.0, 0.0), 1.0, rgb("white"), "metal")
    blocker = Object(
        3,
        "cube",
        (0.0, 0.38, 2.6),
        0.38,
        rgb(rng.choice([c for c in COLORS if c != cue])),
        "plastic",
    )
    h = rng.uniform(1.05, 1.45)
    z = rng.uniform(6.6, 7.1)
    for t in np.linspace(-1, 1, 32):
        x = side * 1.45 * t
        camera = Camera((-0.45 * x, h, z - 0.3 * t), (0.15 * x, 0.56, 1.8), 42.0)
        ball = Object(2, "sphere", (x, 0.24, 1.72), 0.24, rgb(cue), finish, roll=-x / 0.24)
        yield camera, [mirror, ball, blocker]


@torch.inference_mode()
def run(weights, out, seed, resolution, device, candidate, existing):
    folder = out / resolution
    folder.mkdir(parents=True)
    size = RESOLUTIONS[resolution]
    if not existing:
        field = load_field(weights / "edges2/geometry.pt", device)
        response = WoodResponse(
            load_texture(weights / "wood-uniform/texture.pt", device),
            load_response(weights / "relight-632-components/response.pt", device),
        )
    models = {
        name: load_observer(weights / name / "observer.pt", device)
        for name in dict.fromkeys(
            (
                "observer-sphere-plus",
                "observer-finishes",
                "observer-foils",
                "observer-spec-dev",
                candidate,
            )
        )
    }
    rows = []
    for finish in ("rubber", "metal", "wood"):
        for i, cue in enumerate(COLORS):
            frames = list(crossing(seed + i, cue, finish))
            path = ((existing / resolution) if existing else folder) / f"{cue}-{finish}.mp4"
            if not existing:
                labels = []
                with io.get_writer(path, fps=16, quality=9, codec="libx264") as writer:
                    for color, ids, _ in render_sequence(
                        field,
                        frames,
                        size,
                        (-0.65, 0.73, -0.55),
                        response=response,
                        fast=True,
                        shadows=True,
                        object_shadows=True,
                        object_reflections=True,
                    ):
                        labels.append(ids.byte())
                        writer.append_data(color.mul(255).round().byte().cpu().numpy())
                ids = torch.stack(labels)
                save_guard(path, non_spherical_metal(ids, frames[0][1]))
                np.savez_compressed(
                    path.with_suffix(".npz"), truth=(ids == 2).cpu().numpy(), seed=seed
                )
            with np.load(path.with_suffix(".npz")) as data:
                assert int(data["seed"]) == seed
                truth = data["truth"]
            assert truth[0].any() and truth[-1].any() and (~truth.any((1, 2))).any()
            video = np.stack(io.mimread(path, memtest=False))
            assert video.shape == (32, size[1], size[0], 3)
            guard = load_guard(path, video.shape[:3])
            row = dict(cue=cue, finish=finish)
            for name, model in models.items():
                raw = estimate(model, video, cue)
                row[name] = dict(rgb=metrics(raw, truth), guard=metrics(raw & ~guard, truth))
                if name == candidate and cue == "green":
                    marked = video.copy()
                    marked[raw & ~guard] = 255
                    io.imwrite(
                        folder / f"{finish}.png",
                        np.vstack([np.hstack([video[j], marked[j]]) for j in (4, 15, 23)]),
                    )
            rows.append(row)
        (folder / "metrics.json").write_text(json.dumps(rows, indent=2))
        for name in models:
            for mode in ("rgb", "guard"):
                group = [r[name][mode] for r in rows if r["finish"] == finish]
                print(
                    resolution,
                    finish,
                    name,
                    mode,
                    round(
                        sum(r["overlap_sum"] for r in group) / sum(r["visible"] for r in group), 4
                    ),
                    sum(r["matched"] for r in group),
                    sum(r["false_positive"] for r in group),
                    flush=True,
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--resolution", choices=RESOLUTIONS, required=True)
    parser.add_argument("--candidate", default="observer-spec-dev")
    parser.add_argument("--existing", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    run(**vars(parser.parse_args()))
