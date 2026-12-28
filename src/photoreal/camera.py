"""Estimate background similarity transforms between detector samples."""

import math

import numpy as np


def _mask(shape, boxes):
    h, w = shape
    mask = np.full(shape, 255, np.uint8)
    for left, t, r, b in boxes:
        mask[
            max(0, int(t * h) - 10) : int(b * h) + 10, max(0, int(left * w) - 10) : int(r * w) + 10
        ] = 0
    return mask


def _pair(cv, before, after, first, second, tolerance=0.004):
    h, w = before.shape
    points = cv.goodFeaturesToTrack(before, 400, 0.008, 8, mask=first)
    if points is None or len(points) < 12:
        return None
    # Reject occlusions, tracks ending on a subject and inconsistent round trips.
    end, ok, _ = cv.calcOpticalFlowPyrLK(before, after, points, None)
    back, rev, _ = cv.calcOpticalFlowPyrLK(after, before, end, None)
    x, y = np.rint(end[:, 0]).astype(int).T
    valid = (ok & rev).ravel().astype(bool) & (np.linalg.norm(back - points, axis=2).ravel() < 1.5)
    valid &= (x >= 0) & (x < w) & (y >= 0) & (y < h)
    valid[valid] = second[y[valid], x[valid]] != 0
    src, dst = points[valid, 0], end[valid, 0]
    if len(src) < 12:
        return None
    fit, mask = cv.estimateAffinePartial2D(src, dst, ransacReprojThreshold=max(2, w * tolerance))
    if fit is None:
        return None
    support = src[mask.ravel().astype(bool)]
    # A single moving patch is not a reliable reference for the whole frame.
    if (
        len(support) < max(12, 0.55 * len(src))
        or np.any(np.ptp(support, axis=0) < [w * 0.3, h * 0.2])
        or not 0.80 < math.hypot(*fit[0, :2]) < 1.25
        or abs(fit[1, 0]) > 0.2
    ):
        return None
    return np.vstack((fit, [0, 0, 1])), len(support)


def _bridge(cv, video, start, stop, first, second):
    """Fast pans can move too far between samples. Require every short link to fit."""
    h, w = video.shape[1:3]
    ratio = min(1.0, 416 / w)
    size = round(w * ratio), round(h * ratio)
    resize = np.diag([size[0] / w, size[1] / h, 1])
    mask = _mask(size[::-1], [*first, *second])
    full_mask = _mask((h, w), [*first, *second])
    restore = np.linalg.inv(resize)
    total = np.eye(3)
    support = []
    prev = None
    for i in range(start, stop + 1):
        full = cv.cvtColor(video[i], cv.COLOR_RGB2GRAY)
        gray = cv.resize(full, size, interpolation=cv.INTER_AREA)
        if prev is not None:
            pair = _pair(cv, prev, gray, mask, mask, tolerance=0.012)
            if pair is not None:
                fit, n = pair
                fit = restore @ fit @ resize
            elif ratio < 1:
                # Thin landmarks can disappear when downsampled. Recheck the same
                # pair at native resolution, without interpolating over a cut.
                before = cv.cvtColor(video[i - 1], cv.COLOR_RGB2GRAY)
                pair = _pair(cv, before, full, full_mask, full_mask, tolerance=0.012)
                if pair is None:
                    return None
                fit, n = pair
            else:
                return None
            total = fit @ total
            support.append(n)
        prev = gray
    return total, min(support)


def stabilize(frames, tracks, background_exclusions, video=None):
    """Project centers and sizes into the first frame. Never mix reference frames."""
    try:
        import cv2 as cv
    except (ImportError, OSError):
        return tracks, dict(status="unavailable")
    gray = [cv.cvtColor(frame, cv.COLOR_RGB2GRAY) for frame in frames]
    h, w = gray[0].shape
    masks = [_mask((h, w), group) for group in background_exclusions]
    inverse = np.eye(3)
    matrices = [inverse]
    support = []
    transforms = []
    bridged = []
    if video is not None:
        indices = np.linspace(0, len(video) - 1, len(gray), dtype=int)
    for i in range(1, len(gray)):
        pair = _pair(cv, gray[i - 1], gray[i], masks[i - 1], masks[i])
        if pair is None and video is not None and indices[i] - indices[i - 1] > 1:
            pair = _bridge(
                cv,
                video,
                indices[i - 1],
                indices[i],
                background_exclusions[i - 1],
                background_exclusions[i],
            )
            bridged.append(i)
        if pair is None:
            return tracks, dict(status="uncertain", failed_sample=i, inliers=support)
        fit, n = pair
        inverse = inverse @ np.linalg.inv(fit)
        matrices.append(inverse)
        support.append(n)
        transforms.append(inverse[:2].round(6).tolist())

    aligned = []
    for track in tracks:
        path = []
        for i, x, y, width, height in track:
            inverse = matrices[i]
            scale = math.hypot(*inverse[0, :2])
            cx, cy, _ = inverse @ [x * w, y * h, 1]
            path.append((i, float(cx / w), float(cy / h), width * scale, height * scale))
        aligned.append(path)
    # Relative displacement of the picture centre, measured in frame units.
    centre = np.array([w / 2, h / 2, 1])
    offsets = (np.stack(matrices) @ centre - centre)[:, :2] / [w, h]
    return aligned, dict(
        status="compensated",
        inliers=support,
        bridged=bridged,
        to_first_pixels=transforms,
        horizontal_span=float(np.ptp(offsets[:, 0])),
        horizontal_travel=float(offsets[-1, 0]),
        vertical_span=float(np.ptp(offsets[:, 1])),
        scale_change=max(abs(math.hypot(*m[0, :2]) - 1) for m in matrices),
    )
