"""CPU checks for the experimental Wan renderer. All scores are heuristics."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

from .motion import check_profile, exposure_residual, path_evidence
from .verification import SETTINGS, track_evidence, vehicle_boxes


class Detections(list):
    """Counts with per-sample boxes normalized to frame coordinates."""

    def __init__(self, frames, boxes):
        h, w = frames.shape[1:3]
        self.boxes = [[(x / w, y / h, r / w, b / h) for x, y, r, b in items] for items in boxes]
        super().__init__(len(items) for items in boxes)


@lru_cache(maxsize=2)
def load_detector(required=False, detailed=False):
    """Auto mode only uses cached weights. Explicit opt-in permits download."""
    try:
        import torch
        from torchvision.models.detection import (
            FasterRCNN_ResNet50_FPN_V2_Weights,
            fasterrcnn_resnet50_fpn_v2,
            SSDLite320_MobileNet_V3_Large_Weights,
            ssdlite320_mobilenet_v3_large,
        )

        cache = Path(torch.hub.get_dir()) / "checkpoints"
        weights = FasterRCNN_ResNet50_FPN_V2_Weights.DEFAULT
        if detailed and (required or (cache / weights.url.split("/")[-1]).is_file()):
            # Use full-frame detections for counts and night scenes, avoiding duplicate
            # detections from crops. Bound CPU memory to three images at a time.
            net = (
                fasterrcnn_resnet50_fpn_v2(weights=weights, min_size=640, max_size=1152)
                .cpu()
                .eval()
            )

            def full_frame(frames, subject, count):
                label = weights.meta["categories"].index(subject)
                threshold = 0.90 if subject == "person" else 0.65
                if np.median(frames[:, ::8, ::8]) < 40:
                    frames = (255 * (frames.astype(np.float32) / 255) ** 0.65).astype(np.uint8)
                images = torch.from_numpy(frames).permute(0, 3, 1, 2).float() / 255
                boxes = []
                with torch.inference_mode():
                    for batch in images.split(3):
                        for result in net(list(batch)):
                            mask = (result["labels"] == label) & (result["scores"] >= threshold)
                            boxes.append(result["boxes"][mask].tolist())
                return Detections(frames, boxes)

            full_frame.backend = "fasterrcnn_resnet50_fpn_v2"
            return full_frame

        weights = SSDLite320_MobileNet_V3_Large_Weights.DEFAULT
        path = cache / weights.url.split("/")[-1]
        if not required and not path.is_file():
            return None
        model = ssdlite320_mobilenet_v3_large(weights=weights).cpu().eval()

        def detect(frames, subject, count):
            label = weights.meta["categories"].index(subject)

            def classify(batch):
                images = torch.from_numpy(batch).permute(0, 3, 1, 2).float() / 255
                with torch.inference_mode():
                    boxes = model(list(images))
                results = []
                for b in boxes:
                    mask = (b["labels"] == label) & (b["scores"] >= 0.30)
                    results.append(
                        [
                            (float(score), *box)
                            for score, box in zip(b["scores"][mask], b["boxes"][mask].tolist())
                        ]
                    )
                return results

            return count_views(frames, classify)

        detect.backend = "ssdlite320_mobilenet_v3_large"
        return detect
    except (ImportError, RuntimeError, OSError):
        if required:
            raise
        return None


def distinct_boxes(boxes):
    """Suppress duplicates across overlapping views, including partial boxes."""
    kept = []
    for _, left, top, right, bottom in sorted(boxes, reverse=True):
        area = (right - left) * (bottom - top)
        if area <= 0:
            continue
        for x, y, r, b, size in kept:
            intersection = max(0, min(right, r) - max(left, x)) * max(
                0, min(bottom, b) - max(top, y)
            )
            if intersection > 0.45 * (area + size - intersection) or intersection > 0.78 * min(
                area, size
            ):
                break
        else:
            kept.append((left, top, right, bottom, area))
    return [box[:4] for box in kept]


def count_views(frames, classify):
    """Keep detections in full-frame coordinates. Only combine within a frame."""
    _, height, width, _ = frames.shape
    views = [(0, width)]
    if width > height:
        views.extend((x, height) for x in sorted({0, (width - height) // 2, width - height}))
    boxes = [[] for _ in frames]
    for left, span in views:
        batch = frames[:, :, left : left + span]
        # Only the detector sees this extra shadow lift. Avoid amplifying black frames.
        if 2 < np.median(batch[:, ::8, ::8]) < 40:
            batch = (255 * (batch.astype(np.float32) / 255) ** 0.65).astype(np.uint8)
        for found, items in zip(boxes, classify(batch), strict=True):
            for score, x, y, r, b in items:
                # Discard boxes cut by an internal crop boundary.
                if (left and x < 2) or (left + span < width and r > span - 2):
                    continue
                found.append((score, x + left, y, r + left, b))
    return Detections(frames, [distinct_boxes(items) for items in boxes])


def count_evidence(counts, expected, exact):
    """Require sustained evidence for an exact count. Allow ordinary entrances/exits."""
    if not counts:
        raise ValueError("No subject samples")
    matched = sum(n == expected if exact else n >= expected for n in counts)
    excess = sum(n > expected for n in counts)
    fraction = matched / len(counts)
    verified = (fraction >= 2 / 3 and excess / len(counts) <= 0.2) if exact else fraction >= 1 / 3
    return dict(matched=matched, samples=len(counts), excess=excess, verified=verified)


def periodicity(profile):
    """Detect persistent repeated edges at a common spatial frequency."""
    edges = np.diff(profile, axis=1)
    if edges.shape[1] < 32 or np.abs(edges).mean() < 0.3:
        return 0.0
    spectrum = np.abs(np.fft.rfft(edges, axis=1)) / (np.abs(edges).sum(1, keepdims=True) + 1)
    return float(spectrum.mean(0)[8 : profile.shape[1] // 4 + 1].max())


def assess(video, plan, detector=None, scene_checker=None):
    if video.ndim != 4 or video.shape[-1] != 3 or len(video) < 2 or video.dtype != np.uint8:
        raise ValueError("Expected RGB uint8 video")
    sample = video[:, ::4, ::4].astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    dark = float((sample < 16).mean())
    white = float((sample >= 250).mean())
    idx = np.linspace(0, len(video) - 1, min(5, len(video)), dtype=int)
    frames = video[idx]
    bands = periodicity(frames[:, :, ::4].mean((2, 3)))
    repeats = periodicity(frames[:, ::4].mean((1, 3)))
    jump = float(np.abs(np.diff(sample.mean((1, 2)))).max())
    flat = float((sample.std((1, 2)) < 1).mean())
    reasons = {}
    if dark > (0.72 if plan.exposure == "night" else 0.80) and plan.exposure != "low-key":
        reasons["underexposed"] = 30 + 50 * (dark - 0.8)
    if white > 0.35:
        reasons["overexposed"] = 30 + 20 * white
    if bands > 0.36:
        reasons["banding"] = 30 + 20 * bands
    if repeats > 0.42:
        reasons["repetition"] = 20 + 15 * repeats
    if jump > 55:
        reasons["brightness_jump"] = 25
    if flat > 0.05:
        reasons["blank_frames"] = 70
    if not np.any(np.diff(sample, axis=0)):
        reasons["frozen"] = 55
    counts = evidence = tracking = environment = path = None
    if plan.environment:
        if scene_checker is None:
            reasons["environment_unchecked"] = 0
        else:
            environment = scene_checker(frames, plan.environment)
            if not environment["verified"]:
                reasons["environment_unconfirmed"] = 18
    if detector is not None and plan.subject:
        indices = np.linspace(0, len(video) - 1, min(9, len(video)), dtype=int)
        samples = video[indices]
        counts = detector(samples, plan.subject, plan.count)
        exclusions = getattr(counts, "boxes", None)
        if plan.vehicle_color and hasattr(counts, "boxes"):
            boxes = vehicle_boxes(samples, counts.boxes, plan.vehicle_color)
            counts.boxes = boxes
            counts[:] = [len(group) for group in boxes]
        evidence = count_evidence(counts, plan.count, plan.exact_count)
        if not evidence["verified"]:
            reasons["subject_unconfirmed"] = 12 + 12 * (1 - evidence["matched"] / len(counts))
        if hasattr(counts, "boxes"):
            tracking = track_evidence(counts.boxes, plan, samples, exclusions, video)
            if tracking["camera"].get("consistent") is False:
                # A weak camera cue warrants review without discarding a good action.
                reasons["camera_motion_unconfirmed"] = 0
            path = path_evidence(tracking, plan)
            if (
                plan.motion == "follow"
                and plan.action == "walk"
                and plan.direction
                and tracking["action_verified"]
            ):
                if scene_checker is None:
                    reasons["side_view_unchecked"] = 0
                else:
                    profile = check_profile(samples, tracking, scene_checker)
                    tracking["profile"] = profile
                    if not profile["verified"]:
                        tracking["action_verified"] = False
                        reasons["side_view_unconfirmed"] = 0
            if path:
                if path["framed"] is False:
                    reasons["path_unconfirmed"] = 10
                if path["max_velocity_change"] > 0.19:
                    reasons["trajectory_jump"] = 12
            if not tracking["verified"] and evidence["verified"]:
                reasons["track_interrupted"] = 12
            if tracking["action_verified"] is False:
                reasons["action_unconfirmed"] = 14
    elif plan.action and not (plan.exact_count or plan.count > 1):
        reasons["tracking_unchecked"] = 0
    elif plan.subject and (plan.exact_count or plan.count > 1):
        # Re-rendering cannot install a detector. Flag unverified counts for
        # review without charging for a needless extra generation.
        reasons["count_unchecked"] = 0
    if plan.action and (tracking is None or tracking["action_verified"] is None):
        reasons["action_unchecked"] = 0
    return dict(
        penalty=round(sum(reasons.values()), 3),
        flags=list(reasons),
        dark_fraction=dark,
        white_fraction=white,
        banding=bands,
        repetition=repeats,
        max_jump=jump,
        subject=plan.subject,
        expected=plan.count if plan.subject else None,
        detections=counts,
        exact_count=plan.exact_count,
        count_evidence=evidence,
        tracking=tracking,
        path=path,
        luma_residual=float(np.mean(np.abs(exposure_residual(video)))),
        vehicle_color=plan.vehicle_color,
        environment=environment,
        detector=getattr(detector, "backend", None) if counts is not None else None,
    )


def selection_key(quality):
    """Prefer playable footage, then preserve confirmed action, then minimize defects."""
    broken = bool({"blank_frames", "frozen", "brightness_jump"} & set(quality["flags"]))
    tracking = quality.get("tracking") or {}
    confirmed = tracking.get("action_verified") is True
    return broken, not confirmed, quality["penalty"]


def retry_prompt(plan, flags):
    cues = []
    negatives = [plan.exclusions]
    if "environment_unconfirmed" in flags:
        cues.append(SETTINGS[plan.environment][2])
    if "track_interrupted" in flags:
        cues.append("uninterrupted view of the same subjects throughout the shot")
    if plan.action:
        cues.append(
            {
                "parked": "stationary cars with wheels fixed in place",
                "stand": "subjects standing in place",
                "walk": "visible alternating steps and forward travel",
                "walk_away": "steady steps away from the viewpoint into the distance",
                "cross": "continuous sideways travel past successive roadside landmarks",
            }[plan.action]
        )
        if plan.direction:
            cues.append(f"moving steadily toward the {plan.direction}")
    if "path_unconfirmed" in flags:
        cues.append(
            "full view of the route, subject travels between opposite edges of the frame"
            if plan.motion == "cross"
            else "subject stays in the middle third of the image"
        )
    if "trajectory_jump" in flags:
        cues.append("continuous motion at a steady pace without sudden changes of position")
    if "side_view_unconfirmed" in flags:
        cues.append(
            "strict side profile, parallel to the picture plane, pavement and storefronts passing behind"
        )
        negatives.extend(["rear view", "front view"])
    if "action_unconfirmed" in flags and plan.motion.startswith("pan_") and plan.action == "parked":
        cues.append("locked wheels and unchanged orientation, only the camera moves")
        negatives.extend(["turning vehicles", "driving away"])
    if "underexposed" in flags:
        cues.append("visible subject and surroundings, soft reflected fill light, open shadows")
        negatives.append("featureless black shadows")
    if "overexposed" in flags:
        cues.append("soft light, detailed highlights")
        negatives.append("blown highlights")
    if "subject_unconfirmed" in flags:
        noun = (
            plan.subject if plan.count == 1 else ("people" if plan.subject == "person" else "cars")
        )
        quantifier = "exactly" if plan.exact_count else "at least"
        cues.append(
            f"{quantifier} {plan.count} {noun} in clear focus, unobstructed and easy to distinguish"
        )
        if plan.exposure == "night":
            cues.append("soft reflected light reveals foreground detail at night")
    if {"banding", "repetition"} & set(flags):
        cues.append("natural irregular spacing and uninterrupted textures")
        negatives.extend(["scan lines", "repeating grid", "horizontal bands", "duplicated objects"])
    if {"brightness_jump", "blank_frames", "frozen"} & set(flags):
        cues.append("continuous live action with stable lighting")
    return ", ".join([plan.prompt, *cues]), ", ".join(filter(None, negatives))
