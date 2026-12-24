"""CPU checks for the experimental Wan renderer. All scores are heuristics."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np


@lru_cache(maxsize=1)
def load_detector(required=False):
    """Auto mode only uses cached weights. Explicit opt-in permits download."""
    try:
        import torch
        from torchvision.models.detection import (
            SSDLite320_MobileNet_V3_Large_Weights,
            ssdlite320_mobilenet_v3_large,
        )

        weights = SSDLite320_MobileNet_V3_Large_Weights.DEFAULT
        path = Path(torch.hub.get_dir()) / "checkpoints" / weights.url.split("/")[-1]
        if not required and not path.is_file():
            return None
        model = ssdlite320_mobilenet_v3_large(weights=weights).cpu().eval()

        def detect(frames, subject, count):
            def classify(batch):
                images = torch.from_numpy(batch).permute(0, 3, 1, 2).float() / 255
                with torch.inference_mode():
                    boxes = model(list(images))
                return [int(((b["labels"] == label) & (b["scores"] >= 0.30)).sum()) for b in boxes]

            label = weights.meta["categories"].index(subject)
            return check_crops(frames, count, classify)

        return detect
    except (ImportError, RuntimeError, OSError):
        if required:
            raise
        return None


def check_crops(frames, count, classify):
    """Retry a missed detection without squeezing the wide frame into a square."""
    found = classify(frames)
    height, width = frames.shape[1:3]
    if width > height:
        for left in ((width - height) // 2, 0, width - height):
            if max(found) >= count:
                break
            crop = classify(frames[:, :, left : left + height])
            # Never count a subject twice across overlapping crops.
            found = [max(a, b) for a, b in zip(found, crop)]
    return found


def periodicity(profile):
    """Detect persistent repeated edges at a common spatial frequency."""
    edges = np.diff(profile, axis=1)
    if edges.shape[1] < 32 or np.abs(edges).mean() < 0.3:
        return 0.0
    spectrum = np.abs(np.fft.rfft(edges, axis=1)) / (np.abs(edges).sum(1, keepdims=True) + 1)
    return float(spectrum.mean(0)[8 : profile.shape[1] // 4 + 1].max())


def assess(video, plan, detector=None):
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
    if dark > 0.80 and plan.exposure != "low-key":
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
    counts = None
    if detector is not None and plan.subject:
        counts = detector(frames, plan.subject, plan.count)
        if max(counts) < plan.count:
            reasons["subject_unconfirmed"] = 18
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
    )


def retry_prompt(plan, flags):
    cues = []
    negatives = [plan.exclusions]
    if "underexposed" in flags:
        cues.append("visible subject and surroundings, soft reflected fill light, open shadows")
        negatives.append("featureless black shadows")
    if "overexposed" in flags:
        cues.append("soft light, detailed highlights")
        negatives.append("blown highlights")
    if "subject_unconfirmed" in flags:
        noun = "people" if plan.subject == "person" else "cars"
        cues.append(
            ("two clearly visible " + noun)
            if plan.count == 2
            else ("clearly visible " + plan.subject + " in focus")
        )
    if {"banding", "repetition"} & set(flags):
        cues.append("natural irregular spacing and uninterrupted textures")
        negatives.extend(["scan lines", "repeating grid", "horizontal bands", "duplicated objects"])
    if {"brightness_jump", "blank_frames", "frozen"} & set(flags):
        cues.append("continuous live action with stable lighting")
    return ", ".join([plan.prompt, *cues]), ", ".join(filter(None, negatives))
