"""Compare unrestricted and continuous-only timing fits on single-subject shots."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS, parse
from inspect_timing import fit, read
from shape_net import classify, load_shapes
from take import take


SCENES = (
    ("A small yellow rubber ball rolls left", 7, 12, ""),
    ("A violet wooden cylinder moves right with a smooth start", 12, 19, " on a stone floor"),
    ("A green plastic cube moves left with a smooth stop", 18, 24, ""),
    ("A cyan cone moves right with a smooth start and stop", 9, 17, " on a slate floor"),
    ("A red wooden ball rolls from right to centre", 15, 18, ""),
    ("A blue metal cylinder moves from centre to right", 8, 13, " with softbox reflections"),
    ("A white glass ball moves left", 12, 21, ""),
    (
        "A large orange ball rolls right with a smooth start and stop",
        16,
        21,
        " under light moving from left to right",
    ),
)


BOUNDARIES = (
    ("A small pink wooden cube quickly moves right", 10, 11, " on an oak floor"),
    ("A green ball quickly rolls left with a smooth start", 2, 3, ""),
    ("A violet cone slowly moves left with a smooth stop", 62, 63, ""),
    ("A blue rubber cylinder slowly moves right", 17, 48, ""),
)


def run(root, out, res, device, boundaries=False):
    dst = out / res
    dst.mkdir(parents=True)
    model = load_shapes(root / "semantic-mixed/shapes.pt", device)
    rows = []
    samples = []
    stride = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        cases = BOUNDARIES if boundaries else SCENES
        for i, (travel, a, b, stage) in enumerate(cases):
            pair = []
            for j, hold in enumerate(("", f" pausing from frame {a} to {b}")):
                folder = dst / f"{i}-{j}"
                prompt = travel + hold + stage
                take(prompt, folder, weights=root, device=device, resolution=res)
                frames = read(folder / "take.mp4")
                masks = classify(model, frames) > 0
                prediction = fit(masks)
                plan = parse(prompt)
                direction = (
                    "left"
                    if "moves left" in travel or "rolls left" in travel or "from right" in travel
                    else "right"
                )
                exact = bool(
                    prediction
                    and prediction["direction"] == direction
                    and prediction["pause_frames"] == plan.pause
                    and prediction["easing"] == plan.easing
                )
                rows.append(
                    dict(
                        prompt=prompt,
                        direction=direction,
                        easing=plan.easing,
                        pause=plan.pause,
                        estimate=prediction,
                        exact=exact,
                    )
                )
                if prediction:
                    for k, x in enumerate(prediction["fitted_x"]):
                        frames[k, 4:12, int(x) - 2 : int(x) + 2] = [255, 170, 0]
                        active = prediction["pause_frames"]
                        if active and active[0] <= k + 1 <= active[1]:
                            frames[k, -6:, :] = [60, 215, 192]
                pair.append(frames)
            panels = np.concatenate(pair, axis=2)
            for panel in panels:
                writer.append_data(panel)
            samples.append(panels[b - 1, ::stride, ::stride])
    with io.get_reader(dst / "compare.mp4") as reader:
        assert reader.count_frames() == sum(
            parse(travel + stage).frames for travel, _, _, stage in cases
        )
    io.imwrite(
        dst / "samples.png",
        np.vstack([np.hstack(samples[i : i + 2]) for i in range(0, len(samples), 2)]),
    )
    (dst / "metrics.json").write_text(json.dumps(rows, indent=2))
    print(
        res,
        sum(r["exact"] for r in rows),
        [
            (i, r["estimate"] and (r["estimate"]["pause_frames"], r["estimate"]["easing"]))
            for i, r in enumerate(rows)
            if not r["exact"]
        ],
        flush=True,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--boundaries", action="store_true")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        run(args.root, args.out, res, args.device, args.boundaries)
