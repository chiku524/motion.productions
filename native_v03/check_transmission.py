"""Compare glass floor transmission with an 8x8 per-pixel reference and grid takes."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from camera import Camera, Object, render
from ground import Ground, surface, FLOORS
from learn import load_field
from take import take

SCENES = [
    ("oak", "A large white glass sphere moves right", 1, dict(motion_blur=True)),
    (
        "stone",
        "A medium white glass cube stands still with an orbit camera",
        1,
        dict(focus="first", lens_preview=True),
    ),
    ("slate", "A small red wooden sphere passes behind a large white glass cylinder", 2, {}),
]


@torch.inference_mode()
def reference(weights, device):
    field = load_field(weights / "edges2/geometry.pt", device)
    rows = []
    for kind in FLOORS:
        ground = Ground(kind, device)

        def point(world, **kwargs):
            return surface(world[..., 0], world[..., 2], kind)

        def naive(world, tiled=False, valid=None):
            return ground(world, tiled=tiled)

        for shape in ("sphere", "cube", "cylinder", "cone"):
            obj = Object(1, shape, (0, 0.8, 0), 0.8, (1, 1, 1), "glass", yaw=0.21)
            for x in (0.0, 1.2):
                cam = Camera(eye=(x, 1.8, 5), target=(0, 0.7, 0), fov=36)
                dense, ids, _ = render(field, cam, [obj], 1024, fast=True, ground=point)
                ref = dense.view(128, 8, 128, 8, 3).mean((1, 3))
                interior = (ids.view(128, 8, 128, 8) == 1).all((1, 3))
                assert interior.any()
                row = dict(kind=kind, shape=shape, x=x)
                for label, fn in (("point", point), ("naive", naive), ("filtered", ground)):
                    rgb, _, _ = render(field, cam, [obj], 128, fast=True, ground=fn)
                    assert torch.isfinite(rgb).all()
                    row[label] = float((rgb - ref)[interior].abs().mean() * 255)
                rows.append(row)
    print(
        {k: np.mean([r[k] for r in rows]).item() for k in ("point", "naive", "filtered")},
        flush=True,
    )
    return rows


def clips(weights, out, device, resolution):
    folder = out / resolution
    folder.mkdir(parents=True)
    rows = []
    samples = []
    with io.get_writer(folder / "pairs.mp4", fps=16, quality=9, codec="libx264") as writer:
        for kind, prompt, identity, options in SCENES:
            paths = []
            times = []
            for floor in (None, kind):
                dst = folder / f"{kind}-{floor or 'grid'}"
                info = take(
                    prompt,
                    dst,
                    weights=weights,
                    device=device,
                    resolution=resolution,
                    buffers=True,
                    floor=floor,
                    **options,
                )
                assert info.get("floor") == floor
                times.append(info["load_and_render_seconds"])
                paths.append(dst / "take.mp4")
            a, b = paths
            with np.load(a.with_suffix(".npz")) as x, np.load(b.with_suffix(".npz")) as y:
                assert all(np.array_equal(x[k], y[k]) for k in x.files)
                glass = x["instance_id"] == identity
            changes = []
            with io.get_reader(a) as x, io.get_reader(b) as y:
                for i, (before, after) in enumerate(zip(x, y, strict=True)):
                    panel = np.hstack([before, after])
                    writer.append_data(panel)
                    if i == 14:
                        samples.append(panel)
                    assert glass[i].any()
                    changes.append(float(np.abs(before.astype(float) - after)[glass[i]].mean()))
            assert len(changes) == 32 and min(changes) > 0
            rows.append(
                dict(
                    prompt=prompt,
                    floor=kind,
                    options=options,
                    seconds=times,
                    decoded_glass_mae=np.mean(changes),
                )
            )
            print(resolution, kind, times, rows[-1]["decoded_glass_mae"], flush=True)
    with io.get_reader(folder / "pairs.mp4") as r:
        assert sum(1 for _ in r) == 32 * len(rows)
    io.imwrite(folder / "review.png", np.vstack(samples))
    (folder / "metrics.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--resolution", nargs="*", default=["256x256"])
    args = parser.parse_args()
    torch.set_num_threads(4)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "reference.json").write_text(
        json.dumps(reference(args.weights, args.device), indent=2)
    )
    for res in args.resolution:
        clips(args.weights, args.out, args.device, res)
