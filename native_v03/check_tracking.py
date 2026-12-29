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
from observer import COLORS, SphereObserver, load_observer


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
                        framing=args.framing,
                    )
                meta = json.loads(path.with_suffix(".json").read_text())
                assert meta["prompt"] == prompt and meta.get("framing", "square") == args.framing
                video = np.asarray(io.mimread(path))
                assert video.shape == (32, h, w, 3)
                with np.load(path.with_suffix(".npz"), allow_pickle=False) as data:
                    labels = data["instance_id"] == 1
                panels = [video]
                row = dict(prompt=prompt)
                expected = np.array(
                    [
                        projected_center(c, objects[0], w, h)
                        for c, objects in timeline(
                            parse(prompt), aspect=w / h if args.framing == "fit" else 1
                        )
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


def palette_shots(seed):
    """Eleven colours, their near neighbours as blockers, and two absent targets."""
    rng = random.Random(seed)
    shades = list(COLORS)
    rng.shuffle(shades)
    neighbours = dict(
        magenta="purple",
        purple="magenta",
        teal="cyan",
        cyan="teal",
        orange="yellow",
        yellow="orange",
        pink="white",
        white="pink",
    )
    for i, colour in enumerate(shades):
        other = neighbours.get(colour, colour)
        shape = rng.choice(["cube", "cylinder"])
        finish = rng.choice(["plastic", "rubber"])
        light = rng.choice(["from the right", "from the left", "moving from left to right"])
        side = rng.choice(["right", "left"])
        if i % 2:
            motion = f"passes behind a large {other} {shape} from left to right"
            camera = "tracking"
        else:
            motion = f"stands directly behind a medium {other} {shape}"
            camera = "truck " + side
        yield (
            colour,
            f"a small {finish} {colour} sphere {motion} under light {light} with a {camera} camera",
        )
    yield (
        None,
        "a small purple cube stands directly behind a medium teal cylinder with a truck right camera",
    )
    yield None, "a small yellow cylinder passes behind a large orange cube with a tracking camera"


def audit_palette(args):
    from observe import colour_support, select_colour

    models = [load_observer(p, args.device) for p in (args.prior, args.candidate)]
    if not all(isinstance(m, SphereObserver) for m in models):
        raise ValueError("Use the original and hard-negative sphere observers")
    if not args.existing:
        field = load_field(args.geometry, args.device)
        response = load_response(args.response, args.device)
    args.out.mkdir(parents=True, exist_ok=False)
    report = {}
    for label in args.resolutions:
        width, height = RESOLUTIONS[label]
        rows = []
        with io.get_writer(args.out / f"{label}.mp4", fps=16, codec="libx264", quality=9) as writer:
            for i, (cue, prompt) in enumerate(palette_shots(args.seed)):
                path = (args.existing or args.out) / f"{label}-{i}.mp4"
                if not args.existing:
                    export(
                        field,
                        prompt,
                        path,
                        response=response,
                        quality="studio",
                        buffers=True,
                        resolution=label,
                        framing=args.framing,
                        object_shadows=True,
                    )
                meta = json.loads(path.with_suffix(".json").read_text())
                assert meta["prompt"] == prompt and meta.get("framing", "square") == args.framing
                video = np.asarray(io.mimread(path))
                assert video.shape == (32, height, width, 3)
                with np.load(path.with_suffix(".npz"), allow_pickle=False) as data:
                    truth = (data["instance_id"] == 1) & (cue is not None)
                for model in models:
                    model.inference_height = 192 if "truck" in prompt else 144
                counts = [colour_support(m, video) for m in models]
                pick = select_colour(counts[1], len(video))
                wrong = max((c for c in COLORS if c != cue), key=counts[0].get)
                row = dict(
                    prompt=prompt,
                    expected=cue,
                    selected=pick,
                    prior=counts[0],
                    candidate=counts[1],
                    foil=wrong,
                )
                for key, model in zip(("prior", "candidate"), models, strict=True):
                    if cue:
                        mask = estimate(model, video, cue)
                        row[key + "_metrics"] = metrics(mask, truth)
                panels = [video]
                for model, name in [(models[0], wrong), (models[1], wrong), (models[0], pick)]:
                    marked = video.copy()
                    if name:
                        marked[estimate(model, video, name)] = 255
                    panels.append(marked)
                for frames in zip(*panels, strict=True):
                    writer.append_data(np.hstack(frames))
                rows.append(row)
                print(label, cue, pick, wrong, counts[0][wrong], counts[1][wrong], flush=True)
        report[label] = rows
        (args.out / "palette.json").write_text(json.dumps(report, indent=2))


def audit_grades(args):
    """Compare decoded frames of the same action with and without a known grade."""
    from looks import LOOKS
    from observe import colour_support, select_colour, compensate

    field = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    detector = load_observer(args.prior, args.device)
    judge = load_observer(args.candidate, args.device)
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    for label in args.resolutions:
        presets = ["neutral", "noir"]
        if label == "256x256":
            presets.extend(g for g in LOOKS["grades"] if g not in presets)
        with io.get_writer(args.out / f"{label}.mp4", fps=16, codec="libx264", quality=9) as writer:
            for i, (cue, prompt) in enumerate(palette_shots(args.seed)):
                judge.inference_height = detector.inference_height = (
                    192 if "truck" in prompt else 144
                )
                for preset in presets:
                    text = prompt + " with " + preset.replace("_", " ") + " grading"
                    clip = (args.existing or args.out) / f"{label}-{i}-{preset}.mp4"
                    if not args.existing:
                        export(
                            field,
                            text,
                            clip,
                            response=response,
                            quality="studio",
                            object_shadows=True,
                            buffers=preset == "neutral",
                            resolution=label,
                            framing=args.framing,
                        )
                    meta = json.loads(clip.with_suffix(".json").read_text())
                    assert meta.get("framing", "square") == args.framing
                    assert meta["prompt"] == text and meta["look"]["preset"] == preset
                    video = np.asarray(io.mimread(clip))
                    assert video.shape == (32, *reversed(RESOLUTIONS[label]), 3)
                    if preset == "neutral":
                        with np.load(clip.with_suffix(".npz"), allow_pickle=False) as data:
                            ids = data["instance_id"]
                        truth = (ids == 1) & (cue is not None)
                        base = video
                        states = meta["frames"]
                    assert states == meta["frames"]
                    row = dict(resolution=label, case=i, prompt=text, grade=preset, expected=cue)
                    corrected = compensate(video, preset, args.device)
                    samples = dict(raw=video, corrected=corrected)
                    if preset == "noir":
                        samples["wrong"] = compensate(video, "neon", args.device)
                    for key, frames in samples.items():
                        counts = colour_support(judge, frames)
                        pick = select_colour(counts, len(video))
                        score = dict(
                            selected=pick,
                            mae=float(
                                np.abs(frames[ids > 0].astype(np.int16) - base[ids > 0]).mean()
                            ),
                        )
                        if cue:
                            score.update(metrics(estimate(detector, frames, cue), truth))
                        row[key] = score
                    if preset == "noir":
                        for panels in zip(base, video, corrected, strict=True):
                            writer.append_data(np.hstack(panels))
                    rows.append(row)
                print(label, i, cue, flush=True)
                (args.out / "grades.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "prior", "candidate", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--seed", type=int, default=67020)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolutions", nargs="+", choices=RESOLUTIONS, default=list(RESOLUTIONS))
    p.add_argument("--existing", type=Path)
    p.add_argument("--framing", choices=("square", "fit"), default="square")
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--grades",
        action="store_true",
        help="Measure grade compensation with matched native renders",
    )
    group.add_argument(
        "--palette", action="store_true", help="Audit all sphere cues and two no-sphere controls"
    )
    group.add_argument(
        "--truck", action="store_true", help="Evaluate a camera moving past a stationary pair"
    )
    p.add_argument("--intermediate", type=Path)
    p.add_argument("--sphere-height", type=int, choices=(96, 144, 176, 192, 224, 256), default=144)
    torch.set_num_threads(4)
    args = p.parse_args()
    if args.grades:
        audit_grades(args)
    elif args.palette:
        audit_palette(args)
    else:
        run(args)
