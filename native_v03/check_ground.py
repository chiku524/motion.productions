"""Reference and decoded comparisons for world-space studio floors."""

import argparse
from pathlib import Path
import json
import torch
import imageio.v2 as io
import numpy as np

from camera import Camera, render
from direct import parse, timeline
from ground import Ground, surface
from learn import load_field
from lens import Lens
from take import take

SCENES = {
    "oak": "A green ball rolls behind a large white metal cylinder with a tracking camera",
    "stone": "A red wooden cylinder stands still with an orbit camera",
    "slate": "A large orange wooden cube moves left under light moving from left to right",
    "fixed": "A medium red wooden sphere rolls clockwise around a large yellow cone",
}


def plane(cam, size, device):
    eye, d = cam.rays(size, device)
    depth = -eye[..., 1] / d[..., 1].clamp_max(-1e-5)
    return eye + d * depth.clamp_max(22)[..., None], depth


@torch.inference_mode()
def reference(weights, device):
    field = load_field(weights / "edges2/geometry.pt", device)
    results = {}
    for kind in ("oak", "stone", "slate"):
        ground = Ground(kind, device)
        plan = parse(SCENES[kind])
        cam, objs = list(timeline(plan))[12][:2]
        rgb, ids, depth = render(field, cam, objs, 128, fast=True)
        changed, i, z = render(field, cam, objs, 128, fast=True, ground=ground)
        assert torch.equal(ids, i) and torch.equal(z, depth)
        assert ids.any() and torch.equal(rgb[ids != 0], changed[ids != 0])
        assert (rgb - changed).abs().mean() > 0.005
        lens = Lens(aperture_offset=((0.1, 0), (-0.1, 0), (0, 0.1), (0, -0.1)))
        xyz, _ = plane(lens, 64, device)
        tiled = ground(xyz, tiled=True)
        torch.testing.assert_close(
            tiled, ground(xyz + xyz.new_tensor([6, 0, -6]), tiled=True), atol=0.0005, rtol=0
        )
        assert torch.isfinite(tiled).all()
        errors = []
        for t in range(4):
            camera = Camera(eye=(0.035 * t, 1.5, 6), target=(0.024 * t, 0.65, 0))
            p, d = plane(camera, 256, device)
            dense, _ = plane(camera, 2048, device)
            ref = surface(dense[..., 0], dense[..., 2], kind).view(256, 8, 256, 8, 3).mean((1, 3))
            errors.append(torch.stack([surface(p[..., 0], p[..., 2], kind), ground(p)]) - ref)
        delta = torch.stack(errors) * 255
        metrics = {}
        for name, err in (("rgb", delta), ("temporal", delta.diff(dim=0))):
            raw, smooth = err[:, :, d < 16].abs().mean((0, 2, 3)).tolist()
            assert smooth < raw
            metrics[name] = dict(point=raw, filtered=smooth)
        results[kind] = metrics
        print(kind, metrics, flush=True)
    return results


def clips(weights, out, device, resolution):
    folder = out / resolution
    folder.mkdir(parents=True)
    rows = []
    samples = []
    with io.get_writer(folder / "pairs.mp4", fps=16, quality=9, codec="libx264") as writer:
        for key, prompt in SCENES.items():
            kind = "oak" if key == "fixed" else key
            times = []
            paths = []
            peaks = []
            for option in (None, kind):
                dst = folder / f"{key}-{option or 'grid'}"
                if torch.device(device).type == "cuda":
                    torch.cuda.reset_peak_memory_stats(device)
                info = take(
                    prompt,
                    dst,
                    weights=weights,
                    device=device,
                    resolution=resolution,
                    buffers=True,
                    ambient=True,
                    object_reflections=key == "oak",
                    floor=option,
                )
                assert (
                    info.get("floor")
                    == json.loads((dst / "take.json").read_text()).get("floor")
                    == option
                )
                if torch.device(device).type == "cuda":
                    peaks.append(torch.cuda.max_memory_allocated(device))
                times.append(info["load_and_render_seconds"])
                paths.append(dst / "take.mp4")
            a, b = paths
            with np.load(a.with_suffix(".npz")) as x, np.load(b.with_suffix(".npz")) as y:
                assert all(np.array_equal(x[k], y[k]) for k in x.files)
            with io.get_reader(a) as x, io.get_reader(b) as y:
                for i, (base, variant) in enumerate(zip(x, y, strict=True)):
                    panel = np.hstack([base, variant])
                    writer.append_data(panel)
                    if i == 9:
                        samples.append(panel)
            rows.append(dict(prompt=prompt, kind=kind, seconds=times, peak_allocated_bytes=peaks))
            print(resolution, key, times, flush=True)
    with io.get_reader(folder / "pairs.mp4") as r:
        assert sum(1 for frame in r) == 32 * len(rows)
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
