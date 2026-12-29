"""Compare frozen observers on unseen stills and identically encoded paired-colour shots."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from appearance import load_response
from camera import render
from check_observer import mask_metrics
from direct import export, parse, timeline
from learn import load_field
from observer import TWINS, load_observer, rgb, synthetic
from observe import moving_pixels, trajectory, mark_center


def shots():
    for i, (cue, other) in enumerate(TWINS.items()):
        for j, side in enumerate(("left", "centre", "right")):
            shape = ("cube", "sphere", "cylinder")[(i + j) % 3]
            blocker = ("cube", "cylinder")[(i + j) % 2]
            finish = ("rubber", "plastic")[i % 2]
            direction = "left to right" if j % 2 else "right to left"
            yield (
                cue,
                (
                    f"a small {finish} {cue} {shape} passes behind a large {other} {blocker} "
                    f"from {direction} under light from the {side}"
                ),
            )


def repeated():
    for i, cue in enumerate(TWINS):
        for j, pace in enumerate(("quickly", "", "slowly")):
            side = ("right", "left", "centre")[(i + j) % 3]
            direction = "right to left" if (i + j) % 2 else "left to right"
            finish = "plastic" if j % 2 else "rubber"
            yield (
                cue,
                (
                    f"a small {finish} {cue} sphere {pace} passes behind a large {cue} cube "
                    f"and a large {TWINS[cue]} cylinder from {direction} under light from the {side}"
                ),
            )


def projected_center(cam, obj, width=256, height=256):
    eye = np.array(cam.eye)
    forward = np.array(cam.target) - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 1, 0])
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    rel = np.array(obj.center) - eye
    return np.array([width / 2, height / 2]) + height / 2 * np.array([rel @ right, -rel @ up]) / (
        (rel @ forward) * np.tan(np.radians(cam.fov / 2))
    )


def score(models, x, truth, t, results, preview=None, centers=None):
    panels = [preview] if preview is not None else []
    masks = {
        name: torch.cat([model(a, b) > 0 for a, b in zip(x.split(32), t.split(32), strict=True)])
        for name, model in models.items()
    }
    if preview is not None:
        masks["fixed"] = masks["prior"] & torch.as_tensor(moving_pixels(preview), device=x.device)
    for name, mask in masks.items():
        metrics = mask_metrics(mask, truth, t)
        if name == "fixed":
            track = trajectory(mask.cpu().numpy())
            metrics["track"] = track
            if track:
                hidden = (truth.sum((1, 2)) == 0).cpu().numpy()
                distances = np.linalg.norm(np.asarray(centers) - track["fit_xy"], axis=1)
                metrics["hidden_error"] = distances[hidden].tolist()
        results[name].append(metrics)
        if preview is not None:
            panel = preview.copy()
            panel[mask.cpu().numpy()] = [255, 255, 255]
            if name == "fixed" and track:
                for frame, point in zip(panel, track["fit_xy"], strict=True):
                    mark_center(frame, point)
            panels.append(panel)
    if panels:
        return np.concatenate(panels, axis=2)


def summarise(rows):
    values = {
        k: sum(row[k] for row in rows)
        for k in ("present", "detected", "absent", "absent_false_positives")
    }
    values["mean_iou"] = sum(row["present"] * row["mean_iou"] for row in rows) / values["present"]
    if "track" in rows[0]:
        values["tracks"] = sum(row["track"] is not None for row in rows)
        errors = [v for row in rows for v in row.get("hidden_error", [])]
        values["hidden_estimates"] = len(errors)
        if errors:
            values["hidden_mean_px"] = float(np.mean(errors))
            values["hidden_max_px"] = max(errors)
    return values


@torch.inference_mode()
def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    field = load_field(args.geometry, args.device)
    models = {
        k: load_observer(path, args.device)
        for k, path in [("prior", args.prior), ("candidate", args.candidate)]
    }
    report = {}
    for group in ("video",) if args.video_only or args.repeated else ("random", "paired", "video"):
        results = {name: [] for name in models}
        if group != "video":
            for seed in range(args.seed, args.seed + 4):
                x, y, t = synthetic(field, seed, 256, paired=group == "paired")
                score(models, x, y.bool(), t, results)
        else:
            results["fixed"] = []
            response = load_response(args.response, args.device)
            with io.get_writer(
                args.out / "review.mp4", fps=16, codec="libx264", quality=9
            ) as writer:
                for i, (cue, prompt) in enumerate(repeated() if args.repeated else shots()):
                    path = args.out / f"{i:02}.mp4"
                    export(field, prompt, path, quality="studio", response=response)
                    frames = np.asarray(io.mimread(path))
                    plan = parse(prompt)
                    assert frames.shape == (len(list(timeline(plan))), 256, 256, 3)
                    # Reference is the majority of four subpixel ID samples before compression.
                    labels = []
                    centers = []
                    for cam, objects in timeline(plan):
                        centers.append(projected_center(cam, objects[0]))
                        _, ids, _ = render(
                            field,
                            cam,
                            objects,
                            size=512,
                            light=plan.light,
                            response=response,
                            fast=True,
                            shadows=True,
                        )
                        labels.append((ids == 1).view(256, 2, 256, 2).sum((1, 3)) >= 3)
                    x = torch.tensor(frames, device=args.device, dtype=torch.float32) / 255
                    t = x.new_tensor(rgb(cue))[None].expand(len(x), -1)
                    panel = score(models, x, torch.stack(labels), t, results, frames, centers)
                    for frame in panel:
                        writer.append_data(frame)
        report[group] = {k: summarise(rows) for k, rows in results.items()}
        print(group, report[group], flush=True)
        report[group]["detail"] = results
        (args.out / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "prior", "candidate", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--seed", type=int, default=65500)
    p.add_argument("--video-only", action="store_true")
    p.add_argument("--repeated", action="store_true")
    torch.set_num_threads(4)
    run(p.parse_args())
