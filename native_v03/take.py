"""Render a native studio take with the appropriate local models for the prompt."""

import argparse
import hashlib
import json
from pathlib import Path
import time

import imageio.v2 as io
import numpy as np
import torch

from appearance import OPAQUE, load_response
from camera import validate_reflections
from direct import RESOLUTIONS, export, parse, validate_blur
from grain import load_texture
from learn import load_field
from rebound import load_controller
from reflection import load_reflection
from reflector_guard import load_guard
import lens
from ground import FLOORS
from ambient import load_ambient, validate_cast
from verify_kit import ROOT, WEIGHTS, verify

MODELS = {
    "ambient": ("ambient-edges/ambient.pt", load_ambient),
    "geometry": ("edges2/geometry.pt", load_field),
    "response": ("relight-632-components/response.pt", load_response),
    "texture": ("wood-uniform/texture.pt", load_texture),
    "reflection": ("frost-informed/reflection.pt", load_reflection),
    "controller": ("rebound-timing/controller.pt", lambda path, device: load_controller(path)),
}


def modules(plan):
    names = ["geometry"]
    if any(o.material in OPAQUE and o.roughness is None for o in plan.objects):
        names.append("response")
    if any(o.material == "wood" for o in plan.objects):
        names.append("texture")
    if any(o.roughness is not None for o in plan.objects):
        names.append("reflection")
    if plan.rebound is not None:
        names.append("controller")
    return names


def check(clip, plan, resolution, buffers, *, focus=None, aperture=None, floor=None):
    w, h = RESOLUTIONS[resolution]
    meta = json.loads(clip.with_suffix(".json").read_text())
    if meta.get("spin", False) != plan.spin:
        raise ValueError("Spin differs from the requested take")
    if plan.spin and any(
        not np.isfinite(obj.get("roll", np.nan)) for row in meta["frames"] for obj in row["objects"]
    ):
        raise ValueError("Missing rotation in spinning take")
    if meta.get("floor") != floor:
        raise ValueError("Floor differs from the requested take")
    if len(meta["frames"]) != plan.frames:
        raise ValueError("Unexpected scene plan duration")
    if focus is not None:
        if meta.get("focus") != focus or meta.get("aperture") != (aperture or lens.DEFAULT_RADIUS):
            raise ValueError("Lens settings differ from the requested take")
        for i, row in enumerate(meta["frames"]):
            joint = meta.get("motion_blur") and 0 < i < plan.frames - 1
            depth = row.get("focus_distance", 0)
            if (
                not np.isfinite(depth)
                or depth <= 0
                or row.get("lens_samples") != (20 if joint else lens.SAMPLES)
            ):
                raise ValueError("Invalid focus or aperture sampling metadata")
    with io.get_reader(clip) as reader:
        if reader.get_meta_data()["fps"] != 16:
            raise ValueError("Unexpected playback rate")
        for rgb, row in zip(reader, meta["frames"], strict=True):
            if rgb.shape != (h, w, 3) or len(row["objects"]) != len(plan.objects):
                raise ValueError("Unexpected picture dimensions or subject count")
    if buffers:
        with np.load(clip.with_suffix(".npz"), allow_pickle=False) as data:
            ids = data["instance_id"]
            depth = data["range_world"]
            if (
                ids.shape != (plan.frames, h, w)
                or depth.shape != ids.shape
                or ids.max() > len(plan.objects)
            ):
                raise ValueError("Invalid instance or range buffers")
            if meta.get("object_reflections"):
                guard = load_guard(clip, ids.shape)
                mirrors = [
                    o.identity
                    for o in plan.objects
                    if o.material == "metal" and o.shape != "sphere"
                ]
                if not np.array_equal(guard, np.isin(ids, mirrors)):
                    raise ValueError("Reflector mask differs from the visible metal")
            for labels, z in zip(ids, depth, strict=True):
                hit = z[labels != 0]
                if not np.isfinite(hit).all() or (hit <= 0).any():
                    raise ValueError("Invalid foreground distance")


def take(
    prompt,
    out,
    *,
    weights=None,
    device="cpu",
    resolution="256x256",
    framing="fit",
    buffers=False,
    object_reflections=False,
    ambient=False,
    spin=False,
    floor=None,
    motion_blur=False,
    focus=None,
    aperture=None,
    lens_preview=False,
):
    plan = parse(prompt, spin=spin)
    lens.validate_focus(plan, focus, aperture, lens_preview)
    if motion_blur:
        validate_blur(plan)
    if ambient:
        validate_cast(plan.objects)
    if object_reflections:
        validate_reflections(plan.objects)
    if floor is not None and (
        floor not in FLOORS or any(o.material == "glass" for o in plan.objects)
    ):
        raise ValueError("Use a supported floor with opaque objects")
    if out.exists():
        raise FileExistsError(f"Use a fresh take directory: {out}")
    revision = None
    entries = None
    if weights is None:
        entries = verify(ROOT, quiet=True)
        revision = (ROOT / "REVISION.txt").read_text().strip()
        weights = WEIGHTS
    models = {}
    sources = {}
    start = time.perf_counter()
    names = modules(plan)
    if ambient:
        names.append("ambient")
    for name in names:
        relative, loader = MODELS[name]
        path = weights / relative
        if entries is not None and path.relative_to(ROOT).as_posix() not in entries:
            raise ValueError(f"Missing model from kit manifest: {relative}")
        sources[name] = dict(file=relative, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        models[name] = loader(path, device)
    out.mkdir(parents=True)
    clip = out / "take.mp4"
    export(
        models.pop("geometry"),
        prompt,
        clip,
        quality="studio",
        resolution=resolution,
        framing=framing,
        object_shadows=len(plan.objects) > 1,
        object_reflections=object_reflections,
        spin=spin,
        floor=floor,
        motion_blur=motion_blur,
        focus=focus,
        aperture=aperture,
        lens_preview=lens_preview,
        buffers=buffers,
        **models,
    )
    seconds = time.perf_counter() - start
    check(clip, plan, resolution, buffers, focus=focus, aperture=aperture, floor=floor)
    report = dict(
        kit_revision=revision,
        device=device,
        models=sources,
        resolution=resolution,
        framing=framing,
        frames=plan.frames,
        buffers=buffers,
        load_and_render_seconds=seconds,
        object_reflections=object_reflections,
        **(dict(spin=True) if spin else {}),
        **(dict(floor=floor) if floor else {}),
        **({"motion_blur": True} if motion_blur else {}),
        **(dict(focus=focus, aperture=aperture or lens.DEFAULT_RADIUS) if focus else {}),
        **(dict(lens_preview=True) if lens_preview else {}),
    )
    (out / "verified.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    lens.arguments(p)
    p.add_argument(
        "--spin",
        action="store_true",
        help="Rotate wooden spheres during bounces and collisions",
    )
    p.add_argument("--floor", choices=FLOORS)
    p.add_argument("--ambient", action="store_true", help="Enable ambient floor occlusion")
    p.add_argument("prompt")
    p.add_argument("out", type=Path, help="New take directory")
    p.add_argument(
        "--weights",
        type=Path,
        help="Trusted native-v03 weight directory for source use outside a kit",
    )
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", choices=RESOLUTIONS, default="256x256")
    p.add_argument("--framing", choices=("square", "fit"), default="fit")
    p.add_argument("--buffers", action="store_true")
    p.add_argument("--motion-blur", action="store_true", help="Sample movement over half a frame")
    p.add_argument(
        "--object-reflections",
        action="store_true",
        help="Reflect surrounding opaque objects on sharp metal",
    )
    torch.set_num_threads(4)
    print(json.dumps(take(**vars(p.parse_args())), indent=2))
