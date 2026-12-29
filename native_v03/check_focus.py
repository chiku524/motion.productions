"""Paired thin-lens checks on decoded RGB, centre visibility and depth."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from take import take

CASES = {
    "pull": (
        "a medium orange wooden ball stands in front of a large green wooden cube",
        "first-to-second",
        False,
    ),
    "track": (
        "a medium red wooden ball rolls behind a large white metal cylinder with a tracking camera",
        "first",
        False,
    ),
    "joint": (
        "a medium orange wooden ball rolls clockwise around a large white metal cylinder",
        "first-to-second",
        True,
    ),
}


def run(weights, out, resolution, device, cases):
    folder = out / resolution
    folder.mkdir(parents=True)
    rows = []
    for name in cases:
        prompt, focus, motion = CASES[name]
        shots = []
        times = []
        for mode in (None, focus):
            dest = folder / (name + ("-lens" if mode else "-base"))
            info = take(
                prompt,
                dest,
                weights=weights,
                resolution=resolution,
                device=device,
                buffers=True,
                focus=mode,
                motion_blur=motion,
                object_reflections=name != "pull",
            )
            times.append(info["load_and_render_seconds"])
            shots.append(dest)
        a, b = shots
        with np.load(a / "take.npz") as p, np.load(b / "take.npz") as q:
            assert all(np.array_equal(p[k], q[k]) for k in ("instance_id", "range_world"))
            ids = p["instance_id"]
        meta = json.loads((b / "take.json").read_text())
        distances = np.array([row["focus_distance"] for row in meta["frames"]])
        assert len(distances) == 32 and np.all(distances > 0)
        if name == "pull":
            assert (np.diff(distances) > 0).all()
        errors = []
        samples = []
        with io.get_reader(a / "take.mp4") as x, io.get_reader(b / "take.mp4") as y:
            for i, (p, q) in enumerate(zip(x, y, strict=True)):
                diff = np.abs(p.astype(float) - q)
                errors.append(
                    [
                        float(diff[ids[i] == n].mean()) if (ids[i] == n).any() else None
                        for n in (1, 2)
                    ]
                )
                if i in (0, 15, 31):
                    samples.append(np.hstack([p, q]))
        assert len(errors) == 32
        if name == "pull":
            assert errors[0][0] < errors[-1][0] and errors[-1][1] < errors[0][1]
        io.imwrite(folder / f"{name}.png", np.vstack(samples))
        rows.append(dict(name=name, times=times, errors=errors, depths=distances.tolist()))
        (folder / "metrics.json").write_text(json.dumps(rows, indent=2))
        print(resolution, name, times, errors[0], errors[-1], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", required=True)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    run(**vars(p.parse_args()))
