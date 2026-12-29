"""Offline shape memory for one moving subject behind stationary foreground."""

import numpy as np


def stationary_memory(labels, cuts=()):
    """Use detached views of the moving silhouette to label partial returns."""
    result = labels.copy()
    boundaries = [0] + sorted(set(i - 1 for i in cuts)) + [len(labels)]
    for start, stop in zip(boundaries, boundaries[1:]):
        shot = labels[start:stop]
        if len(shot) < 8:
            continue
        foreground = shot != 0
        persistent = foreground.mean(0) >= 0.85
        area = persistent.sum()
        if area < 0.5 * np.median(foreground.sum((1, 2))):
            continue
        moving = foreground & ~persistent
        size = moving.sum((1, 2))
        peak = size.max()
        if peak < max(12, area * 0.025) or size.min() > peak * 0.18:
            continue
        # Require strong agreement on shape while most of the subject is visible.
        visible = size >= peak * 0.75
        votes = np.bincount(shot[visible][moving[visible]])
        winner = votes.argmax()
        if visible.sum() < 3 or votes[winner] < votes.sum() * 0.75:
            continue
        # Restrict corrections to partial returns in the first few frames
        # after a sustained absence. Do not rewrite the rest of the shot.
        absent = size <= peak * 0.12
        active = np.zeros(len(shot), dtype=bool)
        for i in range(2, len(shot)):
            if absent[i - 2] and absent[i - 1] and not absent[i]:
                active[i : i + 3] = True
        active &= (size > peak * 0.12) & (size < peak * 0.85)
        result[start:stop][moving & active[:, None, None]] = winner
    return result
