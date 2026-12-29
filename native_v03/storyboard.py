"""Build an offline shot timeline from a native prompt or an existing take."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

import imageio.v2 as io
import torch

from blind_review import encode
from camera import render
from direct import RESOLUTIONS, parse, timeline
from geometry import rotation
import lens
from looks import apply_grade
from surface import first_hit
from take import MODELS
from verify_kit import ROOT, WEIGHTS, verify


def header(plan, prompt, resolution, mode):
    return dict(
        prompt=prompt,
        mode=mode,
        resolution=resolution,
        schedule=plan.schedule() or [dict(first_frame=1, camera=plan.camera)],
        pause=plan.pause,
        light=plan.light_window,
        focus=plan.focus_window,
        focus_name=plan.focus,
        impact=plan.impact,
        **({"spin": True} if plan.spin else {}),
        frames=[],
    )


def visibility(field, cam, cast, ids, resolution):
    """Check small silhouettes on the studio ray grid without shading the whole shot."""
    counts = torch.bincount(ids.flatten(), minlength=len(cast) + 1)[1:].tolist()
    if min(counts) > 12:
        return counts, None
    w, h = RESOLUTIONS[resolution]
    eye, rays = cam.rays((2 * w, 2 * h), ids.device)
    dy = rays[..., 1]
    depth = (-eye[1] / dy.clamp_max(-1e-5)).masked_fill(dy >= 0, torch.inf)
    labels = torch.zeros_like(depth, dtype=torch.long)
    for obj in cast:
        turn = rotation(obj.yaw, obj.pitch, ids.device)
        origin = (eye - eye.new_tensor(obj.center)) @ turn / obj.radius
        t = first_hit(field, obj.shape, origin, rays @ turn) * obj.radius
        labels = torch.where(t < depth, obj.identity, labels)
        depth = torch.minimum(depth, t)
    refined = torch.bincount(labels.flatten(), minlength=len(cast) + 1)[1:].tolist()
    # Match the take sidecar's four samples per pixel and keep the chart
    # on one area scale even when adjacent frames use different grids.
    for k, count in enumerate(counts):
        if count <= 12:
            counts[k] = round(refined[k] / 4) * ids.numel() / (w * h)
    return counts, refined


@torch.inference_mode()
def draft(prompt, resolution, weights=None, device="cpu", spin=False):
    plan = parse(prompt, spin=spin)
    plan.stage_settings()
    if weights is None:
        verify(ROOT, quiet=True)
        weights = WEIGHTS

    def model(name):
        file, loader = MODELS[name]
        return loader(weights / file, device)

    field = model("geometry")
    controller = model("controller") if plan.rebound is not None else None
    aspect = RESOLUTIONS[resolution][0] / RESOLUTIONS[resolution][1]
    size = (round(180 * aspect), 180)
    data = header(plan, prompt, resolution, "Draft")
    for i, (cam, cast) in enumerate(timeline(plan, controller, aspect=aspect)):
        key = plan.light_at(i)
        rgb, ids, _ = render(field, cam, cast, size, key, fast=True, shadows=True)
        if plan.look:
            rgb = apply_grade(rgb, plan.look["preset"])
        counts, checked = visibility(field, cam, cast, ids, resolution)
        row = dict(
            camera=asdict(cam),
            objects=[asdict(o) for o in cast],
            light=key,
            visible_pixels=counts,
            image=encode(rgb.mul(255).round().byte().cpu().numpy()),
        )
        if checked is not None:
            row["studio_samples"] = checked
        if plan.focus:
            row["focus_distance"] = lens.distance(cam, cast, plan.focus, plan.focus_time(i))
        data["frames"].append(row)
    return data


def recorded(clip):
    meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf8"))
    plan = parse(meta["prompt"], spin=meta.get("spin", False))
    resolution = meta.get("resolution", "256x256")
    data = header(plan, meta["prompt"], resolution, "Recorded")
    data["focus_name"] = meta.get("focus")
    if len(meta["frames"]) != plan.frames or meta.get("camera_schedule") != plan.schedule():
        raise ValueError("Inconsistent duration or camera schedule")
    for name, interval in (
        ("pause", plan.pause),
        ("light", plan.light_window),
        ("focus", plan.focus_window),
    ):
        if meta.get(name + "_frames") != (list(interval) if interval else None):
            raise ValueError(f"Inconsistent {name} interval")
    if plan.focus and data["focus_name"] != plan.focus:
        raise ValueError("Inconsistent focus target")
    w, h = RESOLUTIONS[resolution]
    with io.get_reader(clip) as reader:
        if reader.get_meta_data()["fps"] != 16:
            raise ValueError("Expected a native 16 fps take")
        for row, pixels in zip(meta["frames"], reader, strict=True):
            if pixels.shape != (h, w, 3) or len(row["visible_pixels"]) != len(plan.objects):
                raise ValueError("Unexpected dimensions or subject count")
            if [(o["identity"], o["shape"]) for o in row["objects"]] != [
                (o.identity, o.shape) for o in plan.objects
            ]:
                raise ValueError("Unexpected subject identity or shape")
            if data["focus_name"] and not row.get("focus_distance", 0) > 0:
                raise ValueError("Missing focus distance")
            data["frames"].append(
                dict(row, light=row.get("light", meta["light"]), image=encode(pixels))
            )
    return data


def save(data, out):
    template = Path(__file__).with_name("storyboard.html").read_text(encoding="utf8")
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    with out.open("x", encoding="utf8") as f:
        f.write(template.replace("__SHOT__", payload))
    print(len(data["frames"]), "frames", data["mode"], out, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--prompt")
    source.add_argument("--clip", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--weights", type=Path)
    p.add_argument("--resolution", choices=RESOLUTIONS)
    p.add_argument("--spin", action="store_true")
    p.add_argument("--device", default="cpu")
    args = p.parse_args()
    if args.out.exists() or args.out.suffix.lower() != ".html":
        p.error("Use a new HTML path")
    if args.clip and (args.weights or args.resolution or args.spin):
        p.error("A recorded clip already has a resolution, rotation and weights")
    torch.set_num_threads(4)
    save(
        recorded(args.clip)
        if args.clip
        else draft(args.prompt, args.resolution or "832x480", args.weights, args.device, args.spin),
        args.out,
    )
