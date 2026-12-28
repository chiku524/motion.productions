"""Check the camera projection away from impact and at sudden velocity changes."""

import argparse
import itertools
import imageio.v2 as io
import torch
from camera import Camera
from take import take
import json
from pathlib import Path
import numpy as np
from direct import parse, timeline, RESOLUTIONS
from rebound import load_controller


def projected(cams, centres):
    eyes = np.array([c.eye for c in cams])
    forward = np.array([c.target for c in cams]) - eyes
    forward /= np.linalg.norm(forward, axis=1, keepdims=True)
    right = np.cross(forward, [0, 1, 0])
    right /= np.linalg.norm(right, axis=1, keepdims=True)
    basis = np.stack([right, np.cross(right, forward), forward], axis=-1)
    points = np.array([[(x, 0, -3) for x in (-1, 0, 1)] + [p] for p in centres])
    local = (points - eyes[:, None]) @ basis
    scale = 0.5 / np.tan(np.radians([c.fov for c in cams]) / 2)
    return scale[:, None, None] * local[:, :, :2] / local[:, :, 2:]


def metrics(prompt, controller, aspect):
    result = []
    control = None
    for mode in ("tracking", "smooth tracking"):
        plan = parse(prompt + " with a " + mode + " camera", spin=True)
        cams, casts = zip(*timeline(plan, controller, aspect=aspect))
        if control is not None:
            assert casts == control
        control = casts
        xy = projected(cams, [o[0].center for o in casts])

        def peak(n):
            return np.linalg.norm(np.diff(xy[:, :3], n=n, axis=0), axis=-1).max()

        result.append(np.array([peak(2), peak(3), np.linalg.norm(xy[:, 3], axis=-1).max()]))
    return np.array([*(result[1][:2] / result[0][:2]), result[1][-1]])


def audit(weights):
    controller = load_controller(weights / "rebound-timing/controller.pt")
    sizes = ("small ", "medium ", "large ", "")
    cases = {
        "bounce": [
            f"a {size}orange wooden sphere bounces {direction} with a {pc} percent rebound"
            for direction, size, pc in itertools.product(("left", "right"), sizes, range(12, 91))
        ],
        "impact": [
            f"a {a}yellow wooden ball collides with a {b}red sphere at frame {i}"
            for a, b, i in itertools.product(sizes, sizes, range(13, 26))
        ],
    }
    report = {}
    for aspect in [1, 16 / 9, 832 / 480]:
        for name, prompts in cases.items():
            rows = np.array(
                [metrics(p, controller if name == "bounce" else None, aspect) for p in prompts]
            )
            assert np.all(rows.max(0) < np.array([0.32, 0.11, 0.09]))
            record = dict(
                cases=len(rows), average=rows.mean(0).tolist(), maximum=rows.max(0).tolist()
            )
            report[f"{aspect}-{name}"] = record
            print(aspect, name, np.round(rows.max(0), 4), flush=True)
    return report


PILOT = [
    "a medium orange wooden sphere bounces right with a 72 percent rebound",
    "a small red wooden sphere collides with a large yellow sphere at frame 19",
    "a large purple wooden sphere rolls clockwise around a white cube",
    "a medium yellow ball moves left with a smooth start and stop",
    "a large white wooden sphere bounces left with a 34 percent rebound with a fixed camera then cut to a tracking camera at frame 11",
]
HELD = [
    "a large blue wooden sphere bounces left with a 19 percent rebound",
    "a large orange wooden sphere collides with a medium yellow wooden ball at frame 25",
    "a medium white wooden sphere rolls counterclockwise around a large orange cylinder",
    "a small purple ball rolls behind a large green cube",
    "a medium yellow wooden ball bounces right with a 90 percent rebound with a static camera then cut to a tracking camera at frame 11",
]


def clips(root, out, resolution, device):
    pilot = resolution == "512x288"
    prompts = PILOT if pilot else HELD
    out.mkdir(parents=True)
    rows = []
    height = RESOLUTIONS[resolution][1]
    with io.get_writer(out / "pairs.mp4", fps=16, quality=9, codec="libx264") as writer:
        for i, base in enumerate(prompts):
            prompt = base if "camera" in base else base + " with a tracking camera"
            versions = []
            scores = []
            for j, word in enumerate(("tracking", "smooth tracking")):
                dst = out / f"{i}-{j}"
                take(
                    prompt.replace("tracking", word),
                    dst,
                    weights=root,
                    device=device,
                    resolution=resolution,
                    spin=i in (0, 1, 4),
                    motion_blur=pilot and i in (0, 4),
                    floor="oak" if pilot else "slate",
                    buffers=True,
                )
                meta = json.loads((dst / "take.json").read_text())
                with io.get_reader(dst / "take.mp4") as v:
                    versions.append(np.stack([f for f in v]))
                with np.load(dst / "take.npz") as d:
                    ids = d["instance_id"]
                    assert not any(
                        np.any(edge)
                        for edge in [ids[:, :2], ids[:, -2:], ids[:, :, :2], ids[:, :, -2:]]
                    )
                frames = meta["frames"]
                if j == 0:
                    control = frames
                assert all(
                    x["objects"] == y["objects"] for x, y in zip(control, frames, strict=True)
                )
                if i == 4:
                    assert frames[:10] == control[:10]
                    frames = frames[10:]
                cams = [Camera(**f["camera"]) for f in frames]
                xy = projected(cams, [f["objects"][0]["center"] for f in frames]) * height
                layout = xy[:, :3]
                targets = xy[:, 3]
                scores.append(
                    dict(
                        peak=float(np.linalg.norm(np.diff(layout, n=2, axis=0), axis=-1).max()),
                        jerk=float(np.linalg.norm(np.diff(layout, n=3, axis=0), axis=-1).max()),
                        off=float(np.linalg.norm(targets, axis=-1).max()),
                    )
                )
            if i in (0, 1, 4):
                assert scores[1]["peak"] < scores[0]["peak"] and scores[1]["off"] < height * 0.09
            rows.append(dict(prompt=prompt, metrics=scores))
            for f in np.concatenate(versions, axis=2):
                writer.append_data(f)
    (out / "results.json").write_text(json.dumps(rows, indent=2))
    with io.get_reader(out / "pairs.mp4") as reader:
        assert reader.count_frames() == 160
        io.imwrite(
            out / "samples.png",
            np.vstack(
                [reader.get_data(i * 32 + t)[::2, ::2] for i, t in enumerate((11, 18, 7, 25, 11))]
            ),
        )
    print(resolution, "passed", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", choices=RESOLUTIONS, nargs="*", default=[])
    args = p.parse_args()
    torch.set_num_threads(4)
    args.out.mkdir(parents=True, exist_ok=True)
    if not args.resolution:
        (args.out / "layouts.json").write_text(json.dumps(audit(args.weights), indent=2))
    for resolution in args.resolution:
        clips(args.weights, args.out / resolution, resolution, args.device)
