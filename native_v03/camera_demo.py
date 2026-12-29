"""Perspective camera and identity benchmarks with decoded-video checks."""

import argparse
import json
import math
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from camera import Camera, Object, render
from learn import load_field

RED = (1.0, 0.11, 0.035)
CYAN = (0.03, 0.8, 1.0)
SHOTS = ("truck", "tracking", "occlusion", "dolly", "orbit", "pan")


def stage(name, t):
    u = t * t * (3 - 2 * t)
    if name == "truck":
        x = u - 0.5
        return Camera((x, 1.1, 6), (x, 1.1, 0)), [
            Object(1, "sphere", (-0.64, 0.36, 1.4), 0.36, RED),
            Object(2, "sphere", (0.88, 0.54, -1.5), 0.54, CYAN),
        ]
    if name == "tracking":
        x = 3.6 * t - 1.8
        return Camera((x, 1.45, 5.0), (x, 0.46, 0)), [
            Object(1, "sphere", (x, 0.46, 0), 0.46, RED),
            Object(2, "cylinder", (1.5, 0.56, -2.0), 0.56, CYAN),
        ]
    if name == "occlusion":
        return Camera((0.0, 1.1, 6), (0.0, 0.52, 0)), [
            Object(1, "sphere", (3.8 * t - 1.9, 0.37, -0.65), 0.37, RED),
            Object(2, "cube", (0, 0.62, 0.72), 0.62, CYAN),
        ]
    if name == "dolly":
        return Camera((0, 0.55, 7 - 3 * u), (0, 0.55, 0)), [
            Object(1, "sphere", (0, 0.55, 0), 0.55, RED)
        ]
    if name == "pan":
        return Camera((0, 1.25, 6), (2 * u - 1, 0.55, 0)), [
            Object(1, "sphere", (0, 0.55, 0), 0.55, RED)
        ]
    if name == "orbit":
        angle = (u - 0.5) * math.pi * 0.85
        return Camera((4.7 * math.sin(angle), 2.5, 4.7 * math.cos(angle)), (0, 0.6, 0)), [
            Object(1, "cube", (-0.65, 0.45, 0.05), 0.45, RED, "wood", 0.25),
            Object(2, "cone", (0.65, 0.64, -0.15), 0.64, CYAN),
        ]
    raise ValueError(name)


def measure(frames):
    r, g, b = frames.astype(float).transpose(3, 0, 1, 2)
    rows = []
    for mask in [r - b > 55, (g - r > 55) & (b - r > 55)]:
        counts = mask.sum(axis=(1, 2))
        x = (mask.sum(axis=1) @ (np.arange(mask.shape[2]) + 0.5)) / np.maximum(counts, 1)
        rows.append((x, counts))
    return rows


def verify(out):
    results = {}
    preview = []
    for shot in SHOTS:
        frames = np.asarray(io.mimread(out / (shot + ".mp4")))
        assert frames.shape == (32, 256, 256, 3)
        preview.append(np.hstack(frames[[0, 8, 16, 24, 31]]))
        (x, a), (far, b) = measure(frames)
        if shot == "truck":
            # Magnification for a sphere centre projected as a point; allow finite radius.
            focal = 128 / math.tan(math.radians(21))
            errors = []
            for row, z in [(x, 1.4), (far, -1.5)]:
                errors.append(abs(row[0] - row[-1] - focal / (6 - z)))
            results[shot] = [x[0] - x[-1], far[0] - far[-1], max(errors)]
            assert a.min() > 850 and b.min() > 850 and max(errors) < 2
        elif shot == "tracking":
            results[shot] = abs(x - 128).max()
            assert a.min() > 1000 and results[shot] < 2
        elif shot == "occlusion":
            hidden = np.where(a < 4)[0]
            results[shot] = dict(hidden=hidden.tolist(), area_ratio=a[-1] / a[0])
            assert len(hidden) >= 4 and np.all(np.diff(hidden) == 1)
            assert a[0] > 800 and a[-1] > 800 and b.min() > 3000
            assert x[0] < 55 and x[-1] > 200 and 0.94 < a[-1] / a[0] < 1.06
            assert np.min(np.diff(x[a > 200])) >= -1
        elif shot == "dolly":
            ratio = a[-1] / a[0]
            results[shot] = ratio
            assert abs(ratio - ((7**2 - 0.55**2) / (4**2 - 0.55**2))) < 0.1
        elif shot == "pan":
            results[shot] = x[0] - x[-1]
            assert results[shot] > 90 and np.max(np.diff(x)) < 1
        elif shot == "orbit":
            assert np.abs(frames[0].astype(float) - frames[-1]).mean() > 5
    io.imwrite(out / "camera.png", np.vstack(preview))
    print(results)
    (out / "measured.json").write_text(json.dumps(results, indent=2))


def demo(weights, out, device):
    model = load_field(weights, device)
    out.mkdir(exist_ok=True, parents=True)
    for key in SHOTS:
        images = []
        for i in range(32):
            cam, entities = stage(key, i / 31)
            rgb, ids, depth = render(model, cam, entities)
            images.append(rgb)
        video = torch.stack(images).mul(255).round().byte().cpu().numpy()
        io.mimwrite(out / (key + ".mp4"), video, fps=16, codec="libx264", quality=9)
        print(key, flush=True)
    verify(out)


def project(camera, obj, width, height):
    """Horizontal centroid of the projected ideal sphere, including finite radius."""
    eye = np.asarray(camera["eye"])
    forward = np.subtract(camera["target"], eye)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right)
    delta = np.subtract(obj["center"], eye)
    z = delta @ forward
    f = height / (2 * math.tan(math.radians(camera["fov"]) / 2))
    return width / 2 + f * (delta @ right) * z / (z * z - obj["radius"] ** 2)


def surface_error(states, ids, ranges):
    """Back-project object pixels from the sidecar using the reported pose and range."""
    _, height, width = ids.shape
    maximum = 0.0
    for row, labels, depth in zip(states, ids, ranges, strict=True):
        camera = row["camera"]
        eye = np.asarray(camera["eye"])
        view = np.subtract(camera["target"], eye)
        view /= np.linalg.norm(view)
        right = np.cross(view, [0.0, 1.0, 0.0])
        right /= np.linalg.norm(right)
        up = np.cross(right, view)
        focal = height / (2 * math.tan(math.radians(camera["fov"]) / 2))
        for obj in row["objects"]:
            y, x = np.nonzero(labels == obj["identity"])
            if not len(y):
                continue
            ray = (
                focal * view
                + (x[:, None] + 0.5 - width / 2) * right
                + (height / 2 - y[:, None] - 0.5) * up
            )
            point = (
                eye
                - obj["center"]
                + ray * (depth[y, x, None] / np.linalg.norm(ray, axis=1, keepdims=True))
            )
            assert obj["shape"] in ("sphere", "cube") and obj["yaw"] == obj["pitch"] == 0
            distance = np.linalg.norm(point, ord=2 if obj["shape"] == "sphere" else np.inf, axis=1)
            maximum = max(maximum, float(np.max(np.abs(distance - obj["radius"]))))
    return maximum


def parallax(weights, out, device, response, resolution, seed):
    from direct import export, RESOLUTIONS
    from appearance import load_response

    model = load_field(weights, device)
    network = load_response(response, device)
    rng = np.random.default_rng(seed)
    width, height = RESOLUTIONS[resolution]
    out.mkdir(exist_ok=False, parents=True)
    report = []
    modes = [
        "truck right",
        "truck left",
        "truck right",
        "truck left",
        "pan right",
        "dolly in",
        "truck right",
        "truck left",
    ]
    with io.get_writer(out / "review.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, mode in enumerate(modes):
            aligned = i >= 6
            near = 0 if i in (0, 1, 4, 7) else 1
            rel = "in front of" if near == 0 else "behind"
            finish = rng.choice(["rubber", "plastic"])
            size = rng.choice(["small", "medium", "large"], size=2)
            pair = [f"a {size[0]} red {finish} sphere", f"a {size[1]} cyan {finish} sphere"]
            if aligned:
                pair[near] = "a medium cyan cube"
                pair[1 - near] = "a small red ball"
                rel = "directly " + rel
            text = f"{pair[0]} stands {rel} {pair[1]} with a {mode} camera"
            path = out / f"{i}.mp4"
            export(
                model,
                text,
                path,
                response=network,
                quality="studio",
                resolution=resolution,
                buffers=True,
                object_shadows=True,
            )
            states = json.loads(path.with_suffix(".json").read_text())["frames"]
            assert len(states) == 32 and all(
                row["objects"] == states[0]["objects"] for row in states
            )
            video = np.asarray(io.mimread(path))
            assert video.shape == (32, height, width, 3)
            with np.load(path.with_suffix(".npz"), allow_pickle=False) as fields:
                ids = fields["instance_id"]
                ranges = fields["range_world"]
            assert ids.shape == ranges.shape == video.shape[:3]
            assert np.all(np.isfinite(ranges[ids > 0])) and np.all(ranges > 0)
            assert not np.any(ids[:, [0, -1], :]) and not np.any(ids[:, :, [0, -1]])
            error = surface_error(states, ids, ranges)
            assert error < 0.001
            data = dict(prompt=text, surface_max=error)
            masks = measure(video)
            if aligned:
                x, area = masks[0]
                hidden = np.flatnonzero((ids == 2 - near).sum((1, 2)) == 0)
                assert len(hidden) >= 4 and np.all(np.diff(hidden) == 1)
                assert np.all(area[hidden] < 5) and min(area[0], area[-1]) > 40
                assert masks[1][1].min() > 200
                assert (x[0] - x[-1]) * (1 if mode == "truck right" else -1) > 0
                data.update(
                    hidden_frames=(hidden + 1).tolist(), return_ratio=float(area[-1] / area[0])
                )
            else:
                shifts = []
                errors = []
                for j, (x, area) in enumerate(masks):
                    assert area.min() > 40
                    expected = np.array(
                        [project(row["camera"], row["objects"][j], width, height) for row in states]
                    )
                    errors.append(float(np.max(np.abs(x - expected))))
                    shifts.append(float(x[0] - x[-1]))
                assert max(errors) < 2.0
                data.update(max_error_px=errors, shift_px=shifts)
                if mode.startswith("truck"):
                    assert min(np.multiply(shifts, 1 if mode == "truck right" else -1)) > 0
                    ratio = shifts[near] / shifts[1 - near]
                    assert 1.55 < ratio < 1.8
                    data.update(near_far_ratio=ratio)
                if mode.startswith("pan"):
                    assert min(shifts) > 0 and abs(shifts[0] / shifts[1] - 1) < 0.1
                if mode.startswith("dolly"):
                    assert all(area[-1] > 2 * area[0] for _, area in masks)
            for frame in video:
                writer.append_data(frame)
            report.append(data)
            print(data, flush=True)
    (out / "results.json").write_text(json.dumps(dict(seed=seed, shots=report), indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    p.add_argument(
        "--parallax", type=Path, help="Appearance weights for the stationary pair benchmark"
    )
    p.add_argument("--seed", type=int, default=95321)
    p.add_argument("--resolution", default="256x256")
    args = p.parse_args()
    if args.parallax:
        parallax(args.weights, args.out, args.device, args.parallax, args.resolution, args.seed)
    else:
        demo(args.weights, args.out, args.device)
