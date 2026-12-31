"""Conservative RGB transition measurements for discovery windows."""
import numpy as np


def _wipe_errors(progress, changed):
    """Minimum fraction of changed pixels on the wrong side of each possible sweep."""
    after = progress > .5
    errors = {}
    for axis, forward, reverse in ((0, "right", "left"), (1, "down", "up")):
        new = np.cumsum((after & changed).sum(axis=axis))
        old = np.cumsum((~after & changed).sum(axis=axis))
        # An incoming field on the left (top) moves right (down).
        errors[forward] = (old + new[-1] - new).min()
        errors[reverse] = (new + old[-1] - old).min()
    total = changed.sum()
    return {side: count / total for side, count in errors.items()}


def measure_transition(frames, boundary, fps):
    """Require a sustained change across a substantial part of the image.

    Return an empty mapping for an absent, ambiguous or incomplete event.
    """
    if fps <= 0 or not 0 < boundary < len(frames):
        return {}
    span = max(3, round(fps * .5))
    lo, hi = max(1, boundary-span), min(len(frames)-1, boundary+span)
    shape = frames[boundary].shape
    if len(shape) != 3 or shape[2] < 3:
        return {}
    # Sample all three channels so equal-brightness color changes survive.
    sy, sx = max(1, shape[0]//96), max(1, shape[1]//160)

    def small(i):
        return frames[i][::sy, ::sx, :3].astype(np.float32)

    if frames[lo-1].shape != shape:
        return {}
    prev = small(lo-1)
    changes = {}
    for i in range(lo, hi+1):
        if frames[i].shape != shape:
            return {}
        cur = small(i)
        changes[i] = float(np.abs(cur-prev).mean())
        prev = cur
    outside = [v for i, v in changes.items() if abs(i-boundary) > span*.65]
    if not outside:
        return {}
    base = float(np.median(outside))
    center = max(range(max(lo, boundary-1), min(hi, boundary+1)+1), key=changes.get)
    peak = changes[center]
    # Higher sampling rates divide the same visible change among more frames.
    if peak <= 1.5*base + .75*min(1., 24/fps):
        return {}
    threshold = base + .23*(peak-base)
    start = end = center
    while start > lo and changes[start-1] >= threshold:
        start -= 1
    while end < hi and changes[end+1] >= threshold:
        end += 1
    if start == lo or end == hi:
        return {}
    first, last = small(start-1), small(end)
    delta = last-first
    changed = np.max(abs(delta), axis=2) >= 16
    # Local motion covers too little area. Flashes reverse before settling.
    distance = float(abs(delta).mean())
    path = sum(changes[i] for i in range(start, end+1))
    if changed.mean() < .4 or distance < .75*path:
        return {}
    steps = end-start+1
    if steps == 1:
        return {"type": "cut", "duration_seconds": 0.0, "measured": True}

    # A midpoint alone can disguise a striped reveal or independently fading regions.
    # Fit one direction across the entire event, allowing a nonlinear speed curve.
    scale = np.maximum(1, (delta*delta).sum(axis=2))
    sides = {"left", "right", "up", "down"}
    blend = True
    previous = 0.
    for i in range(start, end):
        frame = small(i)
        progress = ((frame-first)*delta).sum(axis=2) / scale
        values = progress[changed]
        fraction = float(values.mean())
        if i == (start+end-1)//2 and not .15 <= fraction <= .85:
            return {}
        if fraction < previous-.02 or fraction > 1.02:
            return {}
        previous = max(previous, fraction)
        if blend:
            blend = values.std() <= .12 and abs(frame-(first+fraction*delta)).mean() <= .12*distance
        if sides:
            reconstructed = np.where((progress > .5)[..., None], last, first)
            if (np.minimum(abs(values), abs(1-values)).mean() > .1
                    or abs(frame-reconstructed).mean() > .12*distance):
                sides.clear()
            else:
                errors = _wipe_errors(progress, changed)
                sides = {side for side in sides if errors[side] <= .08}
        if not sides and not blend:
            return {}

    result = {"duration_seconds": round(steps/fps, 3), "measured": True}
    if len(sides) == 1:
        return {**result, "type": "wipe", "direction": sides.pop()}
    if blend:
        neutral = any(min(frame.mean(), 255-frame.mean()) <= 8 for frame in (first, last))
        return {**result, "type": "fade" if neutral else "dissolve"}
    return {}
