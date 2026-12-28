"""Restricted English shot descriptions -> inspectable scene plans -> fitted 3D renders."""

import argparse
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
import re
import imageio.v2 as io
import numpy as np
import torch
from camera import Camera, Object, render
from learn import load_field
from motion import Ball, simulate
from surface import valid_fit

PALETTE = json.loads(
    (Path(__file__).resolve().parents[1] / "native_v02" / "primaries.json").read_text()
)
FINISH = {
    "plastic": "plastic",
    "glossy": "plastic",
    "rubber": "rubber",
    "matte": "rubber",
    "metal": "metal",
    "metallic": "metal",
    "wood": "wood",
    "wooden": "wood",
    "glass": "glass",
}
NOUN = r"(?:an? )?([a-z]+(?: [a-z]+)?) (sphere|ball|cube|cylinder|cone)"
ACTION = (
    r"(?:(stands still|bounces left|bounces right|moves left|moves right)|(passes behind|passes in front of|collides with) "
    + NOUN
    + r")"
)
GRAMMAR = re.compile(
    NOUN
    + " "
    + ACTION
    + r"(?: under light from the (left|right|centre))?(?: with (?:an? )?(fixed|tracking|orbit|dolly in|dolly out|pan left|pan right|truck left|truck right) camera)?"
)


@dataclass(frozen=True)
class Plan:
    action: str
    objects: tuple
    camera: str
    light: tuple


def subject(i, modifiers, noun):
    words = modifiers.split()
    colors = [w for w in words if w in PALETTE]
    finishes = [w for w in words if w in FINISH]
    if len(colors) != 1 or len(finishes) + 1 != len(words):
        raise ValueError(f"Use one registry colour and at most one finish: {modifiers}")
    material = FINISH[finishes[0]] if finishes else "plastic"
    shape = "sphere" if noun == "ball" else noun
    return Object(
        i, shape, (0, 0.52, 0), 0.52, tuple(c / 255 for c in PALETTE[colors[0]]), material
    )


def parse(prompt):
    text = " ".join(prompt.lower().strip().rstrip(".").split())
    match = GRAMMAR.fullmatch(text)
    if not match:
        raise ValueError("Unsupported instruction. See native_v03/README.md for the grammar.")
    m1, n1, single, pair, m2, n2, side, cam = match.groups()
    objects = [subject(1, m1, n1)]
    if pair:
        objects.append(subject(2, m2, n2))
        if all(o.material == "glass" for o in objects):
            raise ValueError("Only one glass object is supported")
    action = pair or single
    if (action.startswith("bounces") or action == "collides with") and any(
        o.shape != "sphere" for o in objects
    ):
        raise ValueError("Dynamics require spherical bodies")
    if cam == "tracking" and action == "stands still":
        raise ValueError("A tracking shot needs a moving subject")
    if cam == "orbit" and action != "stands still":
        raise ValueError("Orbits require a stationary subject")
    if pair and cam not in (None, "fixed", "tracking"):
        raise ValueError("Two-object shots support a fixed or tracking camera")
    light = ({"left": -0.8, "right": 0.8, "centre": 0.0}[side or "left"], 0.75, 0.65)
    return Plan(action, tuple(objects), cam or "fixed", light)


def unframed(plan):
    action = plan.action
    direction = -1 if action.endswith("left") else 1
    states = None
    if action.startswith("bounces"):
        states = simulate([Ball(-direction * 1.45, 2.8, direction * 1.6, 0, 0.3)], friction=0.012)
    elif action == "collides with":
        states = simulate(
            [Ball(-1.45, 0.32, 1.7, 0, 0.32), Ball(1.45, 0.32, -1.7, 0, 0.32)],
            restitution=0.79,
            friction=0.02,
        )
    for i in range(32):
        t = i / 31
        u = t * t * (3 - 2 * t)
        objects = list(plan.objects)
        if states:
            objects = [
                replace(o, center=(b.x, b.y, 0), radius=b.radius)
                for o, b in zip(objects, states[i], strict=True)
            ]
        elif action.startswith("moves"):
            objects[0] = replace(
                objects[0], center=(direction * (3 * t - 1.5), 0.42, 0), radius=0.42
            )
        elif action.startswith("passes"):
            behind = action.endswith("behind")
            objects[0] = replace(
                objects[0],
                center=((3.8 if behind else 3.0) * (t - 0.5), 0.37, -0.7 if behind else 0.7),
                radius=0.37,
            )
            objects[1] = replace(objects[1], center=(0, 0.62, 0.7 if behind else -0.7), radius=0.62)
        target_y = 1.5 if action.startswith("bounces") else 0.58
        eye_y = target_y + 0.58
        x = aim = 0.0
        z = 6.0
        mode = plan.camera
        sign = -1 if mode.endswith("left") else 1
        if mode == "tracking":
            x = aim = objects[0].center[0]
            target_y = objects[0].center[1]
        elif mode == "orbit":
            theta = (u - 0.5) * math.pi * 1.4
            x, z, eye_y = 4.2 * math.sin(theta), 4.2 * math.cos(theta), 2.25
        elif mode.startswith("dolly"):
            z = 7.5 - 3 * (u if mode.endswith("in") else 1 - u)
        elif mode.startswith("pan"):
            aim = sign * (1.25 * u - 0.625)
        elif mode.startswith("truck"):
            x = aim = sign * (1.25 * u - 0.625)
        yield Camera((x, eye_y, z), (aim, target_y, 0)), objects


def timeline(plan):
    """Choose one lens for the whole take, retaining a 3% border on each side."""
    frames = list(unframed(plan))
    eyes = np.array([cam.eye for cam, _ in frames])
    forward = np.array([cam.target for cam, _ in frames]) - eyes
    forward /= np.linalg.norm(forward, axis=1, keepdims=True)
    right = np.cross(forward, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right, axis=1, keepdims=True)
    up = np.cross(right, forward)
    basis = np.stack((right, up, forward), axis=1)
    # Axis-aligned bounding boxes are conservative for all upright script primitives.
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)])
    lens = 42.0
    for j in range(len(plan.objects)):
        cast = [objects[j] for _, objects in frames]
        centers = np.array([o.center for o in cast]) - eyes
        scales = np.array([o.radius for o in cast])
        delta = centers[:, None, :] + scales[:, None, None] * corners
        projected = delta @ basis.transpose(0, 2, 1)
        if projected[:, :, 2].min() <= 0:
            raise ValueError("Object crosses camera near plane")
        slope = np.abs(projected[:, :, :2] / projected[:, :, 2:]).max()
        lens = max(lens, math.degrees(2 * math.atan(slope / 0.94)))
    for cam, objects in frames:
        yield replace(cam, fov=lens), objects


def export(model, prompt, out, *, response=None, quality="baseline"):
    plan = parse(prompt)
    if quality not in ("baseline", "fast", "studio"):
        raise ValueError("Expected baseline, fast or studio")
    if (
        quality == "baseline"
        and len(plan.objects) > 1
        and any(o.material == "glass" for o in plan.objects)
    ):
        raise ValueError("Use --quality fast or studio for a glass pair")
    if quality != "baseline":
        valid_fit(model)
    factor = 2 if quality == "studio" else 1
    frames = []
    metadata = []
    for cam, objects in timeline(plan):
        rgb, ids, _ = render(
            model,
            cam,
            objects,
            size=256 * factor,
            light=plan.light,
            response=response,
            fast=quality != "baseline",
            shadows=quality == "studio",
        )
        if factor > 1:
            rgb = rgb.view(256, factor, 256, factor, 3).mean((1, 3))
        frames.append(rgb)
        metadata.append(
            dict(
                camera=asdict(cam),
                objects=[asdict(o) for o in objects],
                visible_pixels=[round(int((ids == o.identity).sum()) / factor**2) for o in objects],
            )
        )
    out.parent.mkdir(exist_ok=True, parents=True)
    video = torch.stack(frames).mul(255).round().byte().cpu().numpy()
    io.mimwrite(out, video, fps=16, codec="libx264", quality=9)
    out.with_suffix(".json").write_text(
        json.dumps(
            dict(
                prompt=prompt,
                frames=metadata,
                light=plan.light,
                neural_response=response is not None,
                quality=quality,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("prompt")
    p.add_argument("--response", type=Path, help="Optional learned opaque material weights")
    p.add_argument("--quality", choices=("baseline", "fast", "studio"), default="baseline")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    if args.output.suffix.lower() != ".mp4":
        p.error("Use an MP4 destination")
    torch.set_num_threads(4)
    response = None
    if args.response:
        from appearance import load_response

        response = load_response(args.response, args.device)
    export(
        load_field(args.weights, args.device),
        args.prompt,
        args.output,
        response=response,
        quality=args.quality,
    )
