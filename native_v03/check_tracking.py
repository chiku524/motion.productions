"""Compare decoded frame masks with independent centre-ray labels on tracking shots."""

import argparse
import json
from pathlib import Path
import random

import imageio.v2 as io
import numpy as np
import torch

from appearance import load_response
from direct import RESOLUTIONS, export, parse, timeline
from compare_visibility import projected_center
from learn import load_field
from observe import estimate, trajectory, mark_center
from observer import SphereObserver, load_observer


def shots(seed, truck=False):
    rng = random.Random(seed)
    colours = ["cyan", "green", "red", "magenta", "blue", "yellow"]
    rng.shuffle(colours)
    for i, cue in enumerate(colours):
        shape, other = rng.sample(["cube", "cylinder"], 2)
        finish = rng.choice(["plastic", "rubber"])
        light = rng.choice(["from the left", "from the right", "moving from right to left"])
        if truck:
            blocker = cue if i < 3 else "orange"
            side = "left" if i % 2 else "right"
            yield (
                cue,
                (
                    f"a small {finish} {cue} sphere stands directly behind a medium {blocker} {shape} "
                    f"under light {light} with a truck {side} camera"
                ),
            )
            continue
        direction = "left to right" if i % 2 == 0 else "right to left"
        relation = "in front of" if i in (2, 5) else "behind"
        second = f" and behind a large {cue} {other}" if i >= 3 else ""
        yield (
            cue,
            (
                f"a small {finish} {cue} sphere passes {relation} a large {cue} {shape}{second} "
                f"from {direction} under light {light} with a tracking camera"
            ),
        )


def metrics(mask, labels):
    counts = labels.sum((1, 2))
    seen = mask.sum((1, 2)) >= 12
    scored = counts >= 24
    hidden = counts == 0
    iou = (labels & mask).sum((1, 2)) / (labels | mask).sum((1, 2)).clip(1)
    # Reappearance means a correct overlap within the first three scorable frames.
    gaps = np.split(np.flatnonzero(hidden), np.where(np.diff(np.flatnonzero(hidden)) > 1)[0] + 1)
    returns = []
    for gap in gaps:
        if len(gap):
            after = np.flatnonzero(scored & (np.arange(len(mask)) > gap[-1]))[:3]
            if len(after):
                returns.append(bool((iou[after] >= 0.5).any()))
    return dict(
        visible=int(scored.sum()),
        detected=int((scored & seen).sum()),
        hidden=int(hidden.sum()),
        false_positive=int((hidden & seen).sum()),
        overlap_sum=float(iou[scored].sum()),
        returns=len(returns),
        matched=sum(returns),
    )


def run(args):
    paths = {"prior": args.prior}
    if args.intermediate:
        paths["intermediate"] = args.intermediate
    paths["candidate"] = args.candidate
    models = {k: load_observer(path, args.device) for k, path in paths.items()}
    for detector in models.values():
        if isinstance(detector, SphereObserver):
            detector.inference_height = args.sphere_height
    args.out.mkdir(parents=True, exist_ok=False)
    if not args.existing:
        model = load_field(args.geometry, args.device)
        response = load_response(args.response, args.device)
    report = {}
    for label in args.resolutions:
        w, h = RESOLUTIONS[label]
        rows = []
        with io.get_writer(args.out / f"{label}.mp4", fps=16, codec="libx264", quality=9) as writer:
            for i, (cue, prompt) in enumerate(shots(args.seed, args.truck)):
                path = (args.existing or args.out) / f"{label}-{i}.mp4"
                if not args.existing:
                    export(
                        model,
                        prompt,
                        path,
                        response=response,
                        quality="studio",
                        buffers=True,
                        resolution=label,
                    )
                assert json.loads(path.with_suffix(".json").read_text())["prompt"] == prompt
                video = np.asarray(io.mimread(path))
                assert video.shape == (32, h, w, 3)
                with np.load(path.with_suffix(".npz"), allow_pickle=False) as data:
                    labels = data["instance_id"] == 1
                panels = [video]
                row = dict(prompt=prompt)
                expected = np.array(
                    [
                        projected_center(c, objects[0], w, h)
                        for c, objects in timeline(parse(prompt))
                    ]
                )
                for key, observer in models.items():
                    mask = estimate(observer, video, cue)
                    wrong = estimate(
                        observer, video, "green" if cue in ("red", "magenta", "blue") else "red"
                    )
                    row[key] = metrics(mask, labels)
                    row[key]["wrong_query"] = int((wrong.sum((1, 2)) >= 12).sum())
                    marked = video.copy()
                    marked[mask] = 255
                    if key == "candidate":
                        track = trajectory(mask, tracking=True)
                        if args.truck:
                            row["linear_fit"] = track is not None
                            track = trajectory(mask, tracking=True, infer_easing=True)
                            row["curve"] = track["easing"] if track else None
                        row["hidden_errors"] = []
                        row["fitted"] = track is not None
                        if track:
                            hidden = ~labels.any((1, 2))
                            errors = np.linalg.norm(expected - track["fit_xy"], axis=1)
                            row["hidden_errors"] = errors[hidden].tolist()
                            for frame, point in zip(marked, track["fit_xy"], strict=True):
                                mark_center(frame, point)
                    panels.append(marked)
                rows.append(row)
                for frame in np.concatenate(panels, axis=2):
                    writer.append_data(frame)
        report[label] = dict(shots=rows)
        errors = [d for row in rows for d in row["hidden_errors"]]
        report[label]["fit"] = dict(
            tracks=sum(row["fitted"] for row in rows),
            count=len(errors),
            mean_px=float(np.mean(errors)) if errors else None,
            max_px=max(errors, default=None),
        )
        print(label, report[label]["fit"], flush=True)
        for key in models:
            summary = {k: sum(r[key][k] for r in rows) for k in rows[0][key]}
            summary["iou"] = summary.pop("overlap_sum") / summary["visible"]
            report[label][key] = summary
            print(label, key, summary, flush=True)
        (args.out / "metrics.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "prior", "candidate", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--seed", type=int, default=67020)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolutions", nargs="+", choices=RESOLUTIONS, default=list(RESOLUTIONS))
    p.add_argument("--existing", type=Path)
    p.add_argument(
        "--truck", action="store_true", help="Evaluate a camera moving past a stationary pair"
    )
    p.add_argument("--intermediate", type=Path)
    p.add_argument("--sphere-height", type=int, choices=(96, 144, 176, 192, 224, 256), default=144)
    torch.set_num_threads(4)
    run(p.parse_args())
