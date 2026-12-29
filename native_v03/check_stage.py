"""Check prompt and command-line parity for studio surfaces and reflection lighting."""

from pathlib import Path
import argparse
import json

import imageio.v2 as io
import numpy as np
import torch

from take import take
from direct import RESOLUTIONS

SHOTS = (
    (
        "A large polished orange metal cube moves left with a smooth stop",
        " on an oak floor with filled sunset reflections",
        " under light moving from front to back with a three-quarter right camera",
        "oak",
        "sunset-fill",
    ),
    (
        "A small green plastic ball rolls behind a large white glass cylinder",
        " on a slate floor with softbox reflections",
        " with a tracking camera then cut to a fixed camera at frame 20 in a dreamy mood",
        "slate",
        "softbox",
    ),
    (
        "A medium white satin metal sphere collides with a blue metal ball",
        " with overcast reflections",
        " with a smooth tracking camera",
        None,
        "overcast",
    ),
    (
        "A red wooden sphere rolls clockwise around a yellow cone",
        " on the stone floor",
        " with a fixed camera",
        "stone",
        "studio",
    ),
)


def compare(weights, out, resolution, device):
    folder = out / resolution
    folder.mkdir(parents=True)
    rows = []
    images = []
    with io.get_writer(folder / "shots.mp4", fps=16, quality=9, codec="libx264") as writer:
        for i, (base, words, end, floor, env) in enumerate(SHOTS):
            a, b = folder / f"{i}-flags", folder / f"{i}-prompt"
            opts = dict(weights=weights, resolution=resolution, device=device, buffers=True)
            left = take(base + end, a, floor=floor, environment=env, **opts)
            right = take(base + words + end, b, **opts)
            assert left["models"] == right["models"]
            assert right.get("floor") == floor and right["environment"] == env
            for name in ("take.mp4", "take.npz"):
                assert (a / name).read_bytes() == (b / name).read_bytes(), name
            meta = json.loads((b / "take.json").read_text())
            assert meta["prompt"] == base + words + end
            meta["prompt"] = base + end
            assert meta == json.loads((a / "take.json").read_text())
            with io.get_reader(b / "take.mp4") as reader:
                for j, rgb in enumerate(reader):
                    if j == 7:
                        images.append(rgb)
                    writer.append_data(rgb)
                assert j == 31
            rows.append(
                dict(
                    prompt=right["prompt"],
                    floor=floor,
                    environment=env,
                    seconds=[v["load_and_render_seconds"] for v in (left, right)],
                    models=right["models"],
                )
            )
            print(resolution, i, "identical", flush=True)
    with io.get_reader(folder / "shots.mp4") as reader:
        assert sum(1 for _ in reader) == 32 * len(rows)
    io.imwrite(folder / "samples.png", np.vstack([np.hstack(images[:2]), np.hstack(images[2:])]))
    (folder / "metrics.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        compare(args.weights, args.out, res, args.device)
