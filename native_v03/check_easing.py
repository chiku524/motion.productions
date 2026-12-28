"""Recover variable-speed paths across repeated occlusion from the encoded video."""

from pathlib import Path
import argparse
import json
import random

import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from compare_visibility import projected_center
from direct import export, parse, timeline, RESOLUTIONS
from learn import load_field
from observe import estimate, moving_pixels, trajectory, mark_center
from observer import load_observer


def run(args):
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    detector = load_observer(args.observer, args.device)
    rng = random.Random(args.seed)
    w, h = RESOLUTIONS[args.resolution]
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    with io.get_writer(args.out / "paths.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, pace in enumerate(["quickly", "", "slowly"]):
            cue = rng.choice(["red", "green", "cyan", "magenta", "blue"])
            other = rng.choice(["orange", "yellow", cue])
            direction = rng.choice(["left to right", "right to left"])
            first, second = rng.sample(["cube", "cylinder"], 2)
            template = (
                f"a small {cue} sphere {pace} passes behind a large {cue} {first} "
                f"and a large {other} {second} from {direction}"
            )
            endpoints = None
            for j, mode in enumerate(("linear", "start", "stop", "start and stop")):
                prompt = template + ("" if not j else f" with a smooth {mode}")
                plan = parse(prompt)
                clips = list(timeline(plan))
                if endpoints is None:
                    endpoints = clips[0], clips[-1]
                assert (clips[0], clips[-1]) == endpoints
                # Independent midpoint progress checks catch swapped easing directions.
                cast = np.array([objects[0].center[0] for cam, objects in clips])
                progress = (cast - cast[0]) / (cast[-1] - cast[0])
                assert np.all(np.diff(progress) > 0)
                t = np.linspace(0, 1, len(cast))
                assert np.allclose(progress, (t, t**2, 1 - (1 - t) ** 2, 3 * t**2 - 2 * t**3)[j])
                path = args.out / f"{i}-{j}.mp4"
                export(
                    model,
                    prompt,
                    path,
                    response=response,
                    quality="studio",
                    resolution=args.resolution,
                )
                video = np.asarray(io.mimread(path))
                assert video.shape == (plan.frames, h, w, 3)
                masks = estimate(detector, video, cue) & moving_pixels(video)
                fitted = trajectory(masks, infer_easing=True)
                reference = np.array(
                    [projected_center(cam, objects[0], w, h) for cam, objects in clips]
                )
                meta = json.loads(path.with_suffix(".json").read_text())
                hidden = np.array([r["visible_pixels"][0] == 0 for r in meta["frames"]])
                assert hidden.any()
                assert fitted and fitted["easing"] == mode, (prompt, fitted and fitted["easing"])
                errors = np.linalg.norm(reference - fitted["fit_xy"], axis=1)
                assert errors.max() < 2 * h / 256, (prompt, errors.max())
                rows.append(
                    dict(
                        prompt=prompt,
                        mode=mode,
                        hidden=int(hidden.sum()),
                        mean_hidden_px=float(errors[hidden].mean()),
                        max_px=float(errors.max()),
                    )
                )
                for frame, point, mask in zip(video, fitted["fit_xy"], masks, strict=True):
                    overlay = frame.copy()
                    overlay[mask] = 255
                    mark_center(overlay, point)
                    writer.append_data(np.concatenate([frame, overlay], axis=1))
                print(i, mode, errors.max(), flush=True)
    (args.out / "results.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "observer", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--resolution", choices=RESOLUTIONS, default="256x256")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--seed", type=int, default=68400)
    torch.set_num_threads(4)
    run(p.parse_args())
