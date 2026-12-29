"""Paired decoded light sweeps and centre-ray geometry checks on synthetic footage."""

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


def cases(seed):
    g = random.Random(seed)
    for i, action in enumerate(
        (
            "stands still",
            "moves left",
            "moves right",
            "bounces left",
            "passes behind a large yellow cube",
            "stands still",
            "collides with a red ball",
            "passes in front of a large orange cylinder",
        )
    ):
        color = g.choice(["cyan", "green", "magenta", "blue"])
        finish = g.choice(["plastic", "rubber"])
        shape = g.choice(["sphere", "cylinder", "cone", "cube"]) if i in (1, 2, 7) else "sphere"
        tail = {
            2: " with a tracking camera",
            3: " with a dolly in camera",
            5: " with an orbit camera",
        }.get(i, "")
        source, dest = ("left", "right") if i % 2 == 0 else ("right", "left")
        subject = f"a {color} {finish} {shape} {action} under light "
        yield (
            subject + f"from the {source}" + tail,
            subject + f"moving from {source} to {dest}" + tail,
        )


def read(path):
    frames = np.asarray(io.mimread(path))
    assert frames.shape == (32, 256, 256, 3)
    meta = json.loads(path.with_suffix(".json").read_text())
    with np.load(path.with_suffix(".npz"), allow_pickle=False) as values:
        ids = values["instance_id"]
        depth = values["range_world"]
    assert ids.shape == depth.shape == frames.shape[:3]
    assert ids.dtype == np.uint8 and depth.dtype == np.float32
    assert np.all(depth > 0) and np.isfinite(depth[ids > 0]).all()
    return frames, meta, ids, depth


def sphere_error(frames, mask, depth):
    """Independently back-project visible world positions using JSON extrinsics."""
    if frames[0]["objects"][0]["shape"] != "sphere":
        return None
    errors = []
    for row, visible, dist in zip(frames, mask, depth, strict=True):
        if not visible.any():
            continue
        cam = row["camera"]
        obj = row["objects"][0]
        eye = np.asarray(cam["eye"])
        forward = np.asarray(cam["target"]) - eye
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, [0, 1, 0])
        right /= np.linalg.norm(right)
        up = np.cross(right, forward)
        y, x = np.where(visible)
        step = np.tan(np.deg2rad(cam["fov"]) / 2) / 128
        rays = forward + step * ((x[:, None] - 127.5) * right + (127.5 - y[:, None]) * up)
        rays /= np.linalg.norm(rays, axis=1, keepdims=True)
        points = eye + rays * dist[visible, None]
        errors.append(abs(np.linalg.norm(points - obj["center"], axis=1) - obj["radius"]))
    maximum = float(np.max(np.concatenate(errors)))
    assert maximum < 0.002, maximum
    return maximum


def evaluate(fixed, sweep):
    a, ma, ia, da = read(fixed)
    b, mb, ib, db = read(sweep)
    assert np.array_equal(ia, ib) and np.array_equal(da, db)
    for first, second in zip(ma["frames"], mb["frames"], strict=True):
        assert first == {k: v for k, v in second.items() if k != "light"}
    light = np.array([r["light"][0] for r in mb["frames"]])
    assert light[0] == ma["light"][0] == -light[-1]
    assert np.all(np.diff(light) * light[0] < 0)
    mask = ia == 1
    error = sphere_error(mb["frames"], mask, db)
    # Average only visible pixels. Compare chromatic direction independent of intensity.
    color = np.array(mb["frames"][0]["objects"][0]["color"])
    means = b[mask].mean(0)
    similarity = float(means @ color / (np.linalg.norm(means) * np.linalg.norm(color)))
    assert similarity > 0.96, similarity
    difference = np.abs(a.astype(float) - b)
    change = float(difference[16:][mask[16:]].mean())
    assert change > 1, (fixed, change)
    # Confirm the actual decoded shading moves relative to a stationary sphere.
    shift = None
    if "stands still" in ma["prompt"] and "camera" not in ma["prompt"]:
        offset = []
        for i in (0, -1):
            x = np.where(mask[i])[1]
            offset.append(np.average(x, weights=b[i][mask[i]].mean(1)) - x.mean())
        shift = float((offset[1] - offset[0]) * np.sign(light[-1]))
        assert shift > 2, shift
    depth_preview = (np.clip((11 - db) / 9, 0, 1) * 255).astype(np.uint8)
    panels = np.concatenate([a, b, np.repeat(depth_preview[..., None], 3, axis=-1)], axis=2)
    return dict(
        prompt=mb["prompt"],
        late_rgb_change=change,
        highlight_shift=shift,
        max_radial_error=error,
        colour_cosine=similarity,
    ), panels


def run(args):
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    args.out.mkdir(parents=True, exist_ok=False)
    results = []
    with io.get_writer(args.out / "review.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, pair in enumerate(cases(args.seed)):
            paths = [args.out / f"{i:02}-{label}.mp4" for label in ("fixed", "sweep")]
            for path, prompt in zip(paths, pair, strict=True):
                export(model, prompt, path, response=response, quality="studio", buffers=True)
            row, panels = evaluate(*paths)
            results.append(row)
            print(i, row, flush=True)
            for frame in panels:
                writer.append_data(frame)
    (args.out / "results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--seed", type=int, default=66000)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    run(p.parse_args())
