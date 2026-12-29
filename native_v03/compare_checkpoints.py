"""Matched native lighting comparison with a separate analytic reference."""

import argparse
import hashlib
import json
from pathlib import Path
import time

import imageio.v2 as io
import numpy as np
import torch

from appearance import load_response
from direct import export, parse, RESOLUTIONS
from learn import load_field
from take import check

BRIEFS = (
    "A large teal rubber sphere bounces left under light moving from front to back",
    "A medium orange metal cylinder stands still with an orbit camera",
    "A large violet plastic cube moves right under light moving from right to left",
    "A medium yellow rubber sphere collides with a blue metal sphere with a tracking camera",
    "A small red plastic ball passes behind a large green metal cylinder under light moving from back to front",
    "A large white metal cone stands still with a dolly in camera",
)
DEFAULT_PAIR = ("appearance", "relight-632-components")


def run(weights, out, device, resolution, pair=DEFAULT_PAIR):
    if len(set(pair)) != 2 or any(Path(k).name != k or k in ("analytic", "..", "") for k in pair):
        raise ValueError("Use two distinct response folder names")
    out.mkdir(parents=True)
    field = load_field(weights / "edges2/geometry.pt", device)
    models = {k: load_response(weights / k / "response.pt", device) for k in pair}
    versions = {
        k: hashlib.sha256((weights / k / "response.pt").read_bytes()).hexdigest() for k in pair
    }
    rows = []
    for i, prompt in enumerate(BRIEFS):
        plan = parse(prompt)
        paths = {}
        order = pair if i % 2 == 0 else pair[::-1]
        # Analytic first to warm up fixed geometry. Alternate candidate order.
        for name in ("analytic", *order):
            path = out / f"{i}-{name}.mp4"
            if torch.device(device).type == "cuda":
                torch.cuda.synchronize(device)
                torch.cuda.reset_peak_memory_stats(device)
            start = time.perf_counter()
            export(
                field,
                prompt,
                path,
                response=models.get(name),
                quality="studio",
                buffers=True,
                resolution=resolution,
                framing="fit",
                object_shadows=len(plan.objects) > 1,
            )
            if torch.device(device).type == "cuda":
                torch.cuda.synchronize(device)
            elapsed = time.perf_counter() - start
            peak = (
                torch.cuda.max_memory_allocated(device)
                if torch.device(device).type == "cuda"
                else None
            )
            check(path, plan, resolution, True, prompt=prompt, framing="fit")
            with np.load(path.with_suffix(".npz")) as data:
                if name == "analytic":
                    labels = data["instance_id"]
                    depth = data["range_world"]
                    ref = np.stack(io.mimread(path, memtest=False))
                    continue
                if not np.array_equal(labels, data["instance_id"]) or not np.array_equal(
                    depth, data["range_world"]
                ):
                    raise ValueError("Geometry differs across candidates")
            rgb = np.stack(io.mimread(path, memtest=False))
            delta = rgb.astype(np.int16) - ref
            paths[name] = dict(
                file=path.name,
                attempt_seconds=[elapsed],
                peak_bytes=peak,
                foreground_mae=float(np.abs(delta[labels != 0]).mean()),
                temporal_mae=float(
                    np.abs(
                        np.diff(delta, axis=0)[(labels[1:] != 0) & (labels[1:] == labels[:-1])]
                    ).mean()
                ),
            )
        rows.append(dict(prompt=prompt, candidates={k: paths[k] for k in pair}))
        print(i, [(k, round(paths[k]["foreground_mae"], 3)) for k in pair], flush=True)
    (out / "comparison.json").write_text(
        json.dumps(dict(resolution=resolution, versions=versions, rows=rows), indent=2)
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", choices=RESOLUTIONS, default="512x288")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--pair", nargs=2, default=DEFAULT_PAIR)
    args = p.parse_args()
    torch.set_num_threads(4)
    run(**vars(args))
