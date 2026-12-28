"""Verify reflection environments on glass, metal and plastic without moving the scene."""

from pathlib import Path
import argparse
import json

import imageio.v2 as io
import numpy as np
import torch

from take import take

SCENES = (
    (
        "softbox",
        "A large orange metal cylinder stands still with an orbit camera",
        dict(compact_response=True),
    ),
    (
        "sunset",
        "A small red wooden sphere passes behind a large white glass cylinder",
        dict(floor="slate"),
    ),
    (
        "overcast",
        "A green plastic ball rolls behind a large white metal cylinder with a tracking camera",
        dict(object_reflections=True, floor="oak", ambient=True),
    ),
    (
        "sunset",
        "A large violet plastic cube moves right under light moving from right to left with a three-quarter left camera",
        {},
    ),
)


FILL = (
    (
        "sunset-fill",
        "A medium polished orange metal cube moves left with a three-quarter right camera",
        {},
    ),
    ("sunset-fill", "A large satin white metal sphere stands still with an orbit camera", {}),
    (
        "sunset-fill",
        "A large rough blue metal cylinder moves right with a three-quarter left camera",
        dict(floor="stone"),
    ),
    (
        "sunset-fill",
        "A large yellow metal cone stands still with an orbit camera",
        dict(compact_response=True),
    ),
)


HOLD = (
    (
        "sunset-fill",
        "A medium satin green metal cone stands still with a dolly in camera",
        dict(floor="slate"),
    ),
    ("sunset-fill", "A large polished cyan metal cylinder stands still with an orbit camera", {}),
    (
        "sunset-fill",
        "A rough red metal ball collides with a blue metal sphere with a smooth tracking camera",
        {},
    ),
)


def compare(weights, out, device, resolution, fill=False, hold=False):
    folder = out / resolution
    folder.mkdir(parents=True)
    samples = []
    rows = []
    with io.get_writer(folder / "pairs.mp4", fps=16, codec="libx264", quality=9) as writer:
        baseline = "sunset" if fill or hold else "studio"
        scenes = HOLD if hold else FILL if fill else SCENES
        for i, (name, prompt, opts) in enumerate(scenes):
            paths = []
            times = []
            for mode in (baseline, name):
                dst = folder / f"{i}-{mode}"
                report = take(
                    prompt,
                    dst,
                    weights=weights,
                    device=device,
                    resolution=resolution,
                    buffers=True,
                    environment=mode,
                    **opts,
                )
                assert report["environment"] == mode
                paths.append(dst)
                times.append(report["load_and_render_seconds"])
            a, b = paths
            left, right = [json.loads((p / "take.json").read_text()) for p in paths]
            assert left.pop("environment", "studio") == baseline
            assert right.pop("environment") == name and left == right
            with np.load(a / "take.npz") as x, np.load(b / "take.npz") as y:
                assert all(np.array_equal(x[k], y[k]) for k in x.files)
                ids = x["instance_id"]
            change = []
            clipped = []
            dark = []
            peak = []
            with io.get_reader(a / "take.mp4") as x, io.get_reader(b / "take.mp4") as y:
                for j, (base, variant) in enumerate(zip(x, y, strict=True)):
                    mask = ids[j] > 0
                    delta = np.abs(base[mask].astype(float) - variant[mask])
                    change.append(float(delta.mean()))
                    dark.append(
                        [
                            float(((f[mask] @ np.array([0.2126, 0.7152, 0.0722])) < 16).mean())
                            for f in (base, variant)
                        ]
                    )
                    peak.append([float((f[mask].max(-1) >= 250).mean()) for f in (base, variant)])
                    clipped.append(
                        [float((f[mask].min(-1) >= 250).mean()) for f in (base, variant)]
                    )
                    panel = np.hstack([base, variant])
                    writer.append_data(panel)
                    if j == 16:
                        samples.append(panel)
            assert len(change) == 32 and np.mean(change) > 0.05
            assert np.mean(clipped, axis=0)[1] < 0.05
            if fill:
                assert np.mean(dark, axis=0)[1] < 0.01
                assert np.mean(peak, axis=0)[1] <= np.mean(peak, axis=0)[0] + 0.005
            row = dict(
                prompt=prompt,
                baseline=baseline,
                environment=name,
                dark=np.mean(dark, axis=0).tolist(),
                bright_channel=np.mean(peak, axis=0).tolist(),
                seconds=times,
                change=np.mean(change),
                white=np.mean(clipped, axis=0).tolist(),
            )
            rows.append(row)
            print(resolution, name, row["change"], row["white"], flush=True)
    with io.get_reader(folder / "pairs.mp4") as reader:
        assert sum(1 for _ in reader) == 32 * len(rows)
    io.imwrite(folder / "samples.png", np.vstack(samples))
    (folder / "metrics.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", nargs="+", default=["256x256"])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--fill", action="store_true")
    mode.add_argument("--hold", action="store_true", help="New shots for the selected sunset fill")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        compare(args.weights, args.out, args.device, res, args.fill, args.hold)
