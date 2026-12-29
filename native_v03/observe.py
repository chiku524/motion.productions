"""Inspect RGB clips, optionally excluding known non-spherical metal surfaces."""

import argparse
from collections import deque
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from observer import COLORS, SphereObserver, load_observer, rgb
from direct import RESOLUTIONS, progress
from looks import LOOKS, apply_grade
from reflector_guard import load_guard

SHAPES = {(h, w, 3) for w, h in RESOLUTIONS.values()}


@torch.inference_mode()
def compensate(video, preset, device):
    """Estimate pre-grade RGB for analysis, keeping decoded display frames intact."""
    if preset is None or preset == "neutral":
        return video
    if preset not in LOOKS["grades"]:
        raise ValueError("Unknown native grade")
    # Invert the actual blended grade including saturation and clipping. Work
    # on unique RGB triplets to keep CPU replay affordable for studio footage.
    frames = np.asarray(video)
    if frames.dtype != np.uint8 or frames.ndim != 4 or frames.shape[-1] != 3:
        raise ValueError("Expected 8-bit RGB frames")
    block_frames = max(1, 4_194_304 // max(1, frames.shape[1] * frames.shape[2]))
    if len(frames) > block_frames:
        output = np.empty_like(frames)
        for start in range(0, len(frames), block_frames):
            block = slice(start, start + block_frames)
            output[block] = compensate(frames[block], preset, device)
        return output
    packed = frames[..., 0].astype(np.int32)
    packed = packed * 256 + frames[..., 1]
    packed = packed * 256 + frames[..., 2]
    values, index = np.unique(packed, return_inverse=True)
    colours = ((values[:, None] >> [16, 8, 0]) & 255).astype(np.uint8)
    table = np.empty_like(colours)
    for start in range(0, len(values), 262144):
        block = slice(start, start + 262144)
        observed = torch.tensor(colours[block], device=device, dtype=torch.float32) / 255
        x = observed
        for _ in range(16):
            x = (x + 0.7 * (observed - apply_grade(x, preset))).clamp(0, 1)
        table[block] = x.mul(255).round().byte().cpu().numpy()
    return table[index.reshape(packed.shape)]


@torch.inference_mode()
def estimate(model, video, color):
    if color not in COLORS:
        raise ValueError(f"Choose a trained colour from {COLORS}")
    device = next(model.parameters()).device
    frames = torch.tensor(np.asarray(video), device=device, dtype=torch.float32) / 255
    cue = frames.new_tensor(rgb(color))[None].expand(len(frames), -1)
    # Bound activation memory at the largest native resolution.
    batch = max(1, 8 * 256 * 256 // (frames.shape[1] * frames.shape[2]))
    return np.concatenate(
        [
            (model(x, c) > 0).cpu().numpy()
            for x, c in zip(frames.split(batch), cue.split(batch), strict=True)
        ]
    )


def select_colour(counts, frames):
    """Require repeated and unambiguous support for one sphere across a take."""
    winner, runner = sorted(counts, key=counts.get, reverse=True)[:2]
    if counts[winner] >= max(3, frames / 4) and counts[winner] - counts[runner] >= max(
        2, frames / 8
    ):
        return winner
    return None


@torch.inference_mode()
def colour_support(model, video):
    """Resize once across sphere queries and only transfer the final counts."""
    device = next(model.parameters()).device
    frames = torch.tensor(np.asarray(video), device=device, dtype=torch.float32) / 255
    cues = frames.new_tensor([rgb(c) for c in COLORS])
    size = frames.shape[1:3]
    inputs = model.prepare(frames)
    del frames
    batch = min(8, max(1, 4 * 192 * 336 // (inputs.shape[2] * inputs.shape[3])))
    counts = []
    for cue in cues:
        pixels = [
            (model.segment(x, cue.expand(len(x), -1), size) > 0).sum((1, 2))
            for x in inputs.split(batch)
        ]
        counts.append((torch.cat(pixels) >= 12).sum())
    return dict(zip(COLORS, torch.stack(counts).tolist(), strict=True))


@torch.inference_mode()
def sphere_scores(model, video, exclude=None, *, edge_margin=False):
    """Count positive frames and pool sustained evidence for a small sphere."""
    device = next(model.parameters()).device
    frames = torch.tensor(np.asarray(video), dtype=torch.float32, device=device) / 255
    inputs = model.prepare(frames)
    area = max(1, round(24 * (frames.shape[1] / 256) ** 2))
    if exclude is not None:
        exclude = torch.as_tensor(exclude, device=device)
        if edge_margin:
            # Decoding and upsampling can spill bright highlights just beyond
            # the silhouette. Reserve this margin only for the colour vote.
            r = max(1, round(frames.shape[1] / 128))
            exclude = torch.nn.functional.max_pool2d(
                exclude.float(), 2 * r + 1, stride=1, padding=r
            ).bool()
        exclude = exclude.flatten(1)
    scores = []
    for cue in COLORS:
        colour = frames.new_tensor(rgb(cue))
        logits = torch.cat(
            [
                model.segment(b, colour.expand(len(b), -1), frames.shape[1:3])
                for b in inputs.split(4)
            ]
        ).flatten(1)
        if exclude is not None:
            logits = logits.masked_fill(exclude, -1e4)
        top = logits.topk(max(24, area), dim=1).values
        scores.append(
            torch.stack(
                [
                    ((logits > 0).sum(1) >= 12).sum(),
                    top[:, :24].mean(1).median(),
                    top[:, :area].mean(1).median(),
                ]
            )
        )
    counts, fixed, scaled = torch.stack(scores).T.tolist()
    return tuple(dict(zip(COLORS, v, strict=True)) for v in (list(map(int, counts)), fixed, scaled))


def strongest(scores):
    winner, second = sorted(scores, key=scores.get, reverse=True)[:2]
    return winner if scores[winner] > max(0, scores[second]) else None


def require_presence(colour, presence_vote):
    """A second observer can veto a detection but cannot change its colour."""
    return colour if presence_vote is not None else None


def moving_pixels(video):
    """Static camera only. The subject must leave each pixel for most frames."""
    if video.ndim != 4 or not 3 <= len(video) <= 64 or video.shape[1:] not in SHAPES:
        raise ValueError("Expected 3 to 64 native frames")
    if video.dtype != np.uint8:
        raise ValueError("Expected 8-bit RGB")
    background = np.median(video, axis=0).astype(np.int16)
    result = np.empty(video.shape[:3], dtype=bool)
    for i in range(0, len(video), 4):
        delta = np.abs(video[i : i + 4].astype(np.int16) - background).max(axis=-1)
        changed = torch.from_numpy(delta >= 17).float()
        dense = torch.nn.functional.avg_pool2d(changed, 3, stride=1, padding=1)
        result[i : i + 4] = (dense >= 0.5).numpy()
    return result


def trajectory(masks, *, tracking=False, infer_easing=False):
    """Offline fit for one horizontal crossing. Never fill a missing mask."""
    area = masks.sum((1, 2))
    keep = np.flatnonzero(area >= max(12, 0.75 * np.percentile(area, 90)))
    n = len(area)
    if len(keep) < 4 or np.ptp(keep) < 0.6 * (n - 1):
        return None
    points = np.array([np.argwhere(masks[i]).mean(0)[::-1] + 0.5 for i in keep])
    a, b = np.where((keep[None, :] - keep[:, None]) >= 0.4 * (n - 1))
    scale = masks.shape[1] / 256
    candidates = ("linear", "start", "stop", "start and stop") if infer_easing else ("linear",)
    best = np.inf
    for curve in candidates:
        ticks = (
            np.arange(n) if curve == "linear" else progress(np.linspace(0, 1, n), curve) * (n - 1)
        )
        t = ticks[keep]
        slope = np.median((points[b] - points[a]) / (t[b] - t[a])[:, None], axis=0)
        origin = np.median(points - t[:, None] * slope, axis=0)
        residual = np.linalg.norm(points - (origin + t[:, None] * slope), axis=1)
        error = np.minimum(residual, 4 * scale).mean()
        if error < best:
            best = error
            selected = curve
            times = ticks
            support = residual < 4 * scale
    good = keep[support]
    if len(good) < max(4, 0.6 * len(keep)) or np.ptp(good) < 0.6 * (n - 1):
        return None
    slope, origin = np.polyfit(times[good], points[support], 1)
    if (not tracking and abs(slope[0]) * (n - 1) < 40 * scale) or abs(slope[1]) * (
        n - 1
    ) > 8 * scale:
        return None
    result = dict(support=good.tolist(), fit_xy=(origin + times[:, None] * slope).tolist())
    if infer_easing:
        result["easing"] = selected
    return result


def mark_center(frame, point):
    x, y = map(int, point)
    if 5 <= x < frame.shape[1] - 5 and 5 <= y < frame.shape[0] - 5:
        frame[y - 5 : y + 6, x] = frame[y, x - 5 : x + 6] = [255, 170, 0]


def inspect(
    weights,
    clip,
    color,
    out,
    device,
    fixed_pass=False,
    tracking_pass=False,
    infer_easing=False,
    verifier=None,
    grade=None,
    median_evidence=False,
    reflector_guard=False,
    presence_verifier=None,
):
    if presence_verifier and not median_evidence:
        raise ValueError("Use --presence-verifier with --median-evidence and --verifier")
    if reflector_guard and not tracking_pass:
        raise ValueError("Use --reflector-guard with --tracking-pass")
    if median_evidence and not verifier:
        raise ValueError("Use --median-evidence with --verifier")
    if verifier and not tracking_pass:
        raise ValueError("The sphere colour verifier requires --tracking-pass")
    if infer_easing and not (fixed_pass or tracking_pass):
        raise ValueError("Use --infer-easing with --fixed-pass or --tracking-pass")
    model = load_observer(weights, device)
    if tracking_pass and (fixed_pass or not isinstance(model, SphereObserver)):
        raise ValueError("Use a sphere checkpoint alone for a tracking pass")
    if tracking_pass and infer_easing:
        # A stationary target behind the blocker can be only a few pixels wide.
        model.inference_height = 192
    pass_masks = None
    if fixed_pass or tracking_pass:
        with io.get_reader(clip) as source:
            sample = []
            for image in source:
                if len(sample) >= 64 or image.shape not in SHAPES:
                    raise ValueError("Use short native passes")
                sample.append(image)
        if len(sample) < 3:
            raise ValueError("A pass requires at least three frames")
        analysis = compensate(np.asarray(sample), grade, device)
        exclude = load_guard(clip, analysis.shape[:3]) if reflector_guard else None
        pass_masks = (
            moving_pixels(analysis)
            if fixed_pass
            else np.ones((len(sample), *sample[0].shape[:2]), dtype=bool)
        )
        for i in range(0, len(sample), 8):
            pass_masks[i : i + 8] &= estimate(model, analysis[i : i + 8], color)
        if exclude is not None:
            pass_masks &= ~exclude
        if verifier:
            judge = load_observer(verifier, device)
            if not isinstance(judge, SphereObserver):
                raise ValueError("Expected a sphere observer for colour verification")
            judge.inference_height = model.inference_height
            if median_evidence or reflector_guard:
                counts, _, scores = sphere_scores(
                    judge, analysis, exclude, edge_margin=reflector_guard
                )
                selected = (
                    strongest(scores) if median_evidence else select_colour(counts, len(sample))
                )
            else:
                counts = colour_support(judge, analysis)
                selected = select_colour(counts, len(sample))
            if presence_verifier:
                presence = load_observer(presence_verifier, device)
                if not isinstance(presence, SphereObserver):
                    raise ValueError("Expected a sphere observer for presence verification")
                presence.inference_height = judge.inference_height
                _, _, support = sphere_scores(
                    presence, analysis, exclude, edge_margin=reflector_guard
                )
                presence_vote = strongest(support)
                selected = require_presence(selected, presence_vote)
            if selected != color:
                pass_masks.fill(False)
        track = trajectory(pass_masks, tracking=tracking_pass, infer_easing=infer_easing)
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        with io.get_writer(
            out / "masks.mp4", fps=fps, codec="libx264", quality=9, macro_block_size=1
        ) as writer:
            frames = deque()

            def flush():
                masks = (
                    estimate(model, compensate(list(frames), grade, device), color)
                    if pass_masks is None
                    else pass_masks[len(rows) : len(rows) + len(frames)]
                )
                for mask in masks:
                    frame = frames.popleft()
                    count = int(mask.sum())
                    visible = count >= 12
                    centroid = (np.argwhere(mask).mean(0)[::-1] + 0.5).tolist() if visible else None
                    rows.append(
                        dict(index=len(rows), pixels=count, visible=visible, center_xy=centroid)
                    )
                    marked = frame.copy()
                    marked[mask] = [255, 255, 255]
                    if pass_masks is not None and track is not None:
                        mark_center(marked, track["fit_xy"][len(rows) - 1])
                    writer.append_data(np.concatenate([frame, marked], axis=1))

            for frame in reader if pass_masks is None else sample:
                if frame.shape not in SHAPES:
                    raise ValueError("Expected native RGB clips")
                frames.append(frame)
                if len(frames) == 8:
                    flush()
            if frames:
                flush()
    report = dict(color=color, fps=fps, frames=rows, fixed_pass=fixed_pass)
    if reflector_guard:
        report["excluded_surface"] = "non_spherical_metal"
    if grade:
        report["analysis_grade"] = grade
    if tracking_pass:
        report["tracking_pass"] = True
        if verifier:
            report["verification"] = dict(
                selected=selected,
                frame_counts=counts,
                accepted=selected == color,
                **({"median_logits": scores} if median_evidence else {}),
                **({"presence_vote": presence_vote} if presence_verifier else {}),
            )
        if infer_easing:
            report["inference_height"] = model.inference_height
    if fixed_pass or tracking_pass:
        report["motion_track" if infer_easing else "linear_track"] = track
    (out / "visibility.json").write_text(json.dumps(report, indent=2))
    print(color, "visible", sum(row["visible"] for row in rows), "of", len(rows), "frames")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("clip", type=Path)
    parser.add_argument("color", choices=COLORS)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument(
        "--reflector-guard",
        action="store_true",
        help="Exclude non-spherical metal using the native .reflectors.npz sidecar",
    )
    parser.add_argument(
        "--grade",
        choices=LOOKS["grades"],
        help="Known native grade to compensate during analysis only",
    )
    parser.add_argument(
        "--verifier",
        type=Path,
        help="Optional hard-negative checkpoint for a single sphere of constant colour",
    )
    parser.add_argument(
        "--presence-verifier",
        type=Path,
        help="Veto median colour decisions when this second sphere observer abstains",
    )
    parser.add_argument(
        "--median-evidence",
        action="store_true",
        help="Experimental sustained logit ranking with a mixed-finish sphere verifier",
    )
    parser.add_argument(
        "--infer-easing", action="store_true", help="Fit linear or eased horizontal screen motion"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--tracking-pass",
        action="store_true",
        help="Follow one small sphere in a moving view, including a sideways camera move",
    )
    mode.add_argument(
        "--fixed-pass", action="store_true", help="One moving subject crossing a fixed shot"
    )
    torch.set_num_threads(4)
    inspect(**vars(parser.parse_args()))
