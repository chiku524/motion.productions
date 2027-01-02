"""Measure rooflines and mountain silhouettes independently of the renderer."""
import numpy as np


def pan_offset(first, frame, first_boxes=(), boxes=()):
    """Estimate horizontal camera travel from two independent strips of scenery."""
    offset = _strip_offset(first, frame, first_boxes, boxes)
    if offset is None and first_boxes and boxes:
        # Masking a subject leaves fewer landmarks. Retry with darker
        # facade profiles to reduce the influence of flickering windows.
        offset = _strip_offset(first, frame, first_boxes, boxes, dark=True)
    return offset


def _strip_offset(first, frame, first_boxes, boxes, *, dark=False):
    width = frame.shape[1]
    if width < 120:
        return None
    margin = width // 5
    offsets = []
    # The scenery moves opposite the camera. Locate each original strip
    # in the new frame, allowing for exposure changes between frames.
    def profiles(image, bounds):
        rows = np.array_split(image, 8, axis=0)
        profile = np.stack([np.percentile(row.mean(axis=2), 35, axis=0) if dark
                            else row.mean(axis=(0, 2)) for row in rows])
        # Average over adjacent columns so a window light shifting by a
        # fraction of a pixel cannot dominate its whole facade.
        padded = np.pad(profile, ((0, 0), (1, 1)), mode="edge")
        result = (padded[:, :-2] + profile + padded[:, 2:]) / 3
        for x, y, w, h in bounds:
            top = 0
            for i, row in enumerate(rows):
                if top < y+h+2 and top+len(row) > y-2:
                    result[i, max(0, x-3):x+w+3] = np.nan
                top += len(row)
        return result

    original = profiles(first, first_boxes)
    current = profiles(frame, boxes)
    for left, right in ((margin, width//2), (width//2, width-margin)):
        ref = original[:, left:right]
        windows = np.lib.stride_tricks.sliding_window_view(current[:, left-margin:right+margin], right-left, axis=1)
        if first_boxes or boxes:
            scores = _masked_scores(ref, windows)
        else:
            ref = ref - ref.mean(axis=1, keepdims=True)
            if ref.std() < 5:
                return None
            windows = windows - windows.mean(axis=2, keepdims=True)
            norm = np.linalg.norm(windows, axis=(0, 2)) * np.linalg.norm(ref)
            scores = (windows * ref[:, None]).sum(axis=(0, 2)) / np.maximum(norm, 1.)
        best = int(scores.argmax())
        far = np.abs(np.arange(len(scores)) - best) > .04*width
        if scores[best] < .7 or scores[best] - scores[far].max() < .05:
            return None
        offsets.append(margin-best)
    if abs(offsets[0] - offsets[1]) > max(2, .015*width):
        return None
    return sum(offsets) / (2*width)


def _masked_scores(ref, windows):
    """At each candidate shift compare only scenery visible in both frames."""
    shared = np.isfinite(ref[:, None]) & np.isfinite(windows)
    count = np.maximum(1, shared.sum(axis=2, keepdims=True))

    def centered(values):
        valid = np.where(shared, values, 0.)
        return np.where(shared, valid - valid.sum(axis=2, keepdims=True)/count, 0.)

    a, b = centered(ref[:, None]), centered(windows)
    support = shared.sum(axis=(0, 2))
    energy = np.sum(a*a, axis=(0, 2))
    norm = np.sqrt(energy * np.sum(b*b, axis=(0, 2)))
    scores = (a*b).sum(axis=(0, 2)) / np.maximum(norm, 1.)
    return np.where((support >= ref.size/2) & (energy >= 25*support), scores, -1.)


def check_pan(offsets, direction, check):
    if len(offsets) < 5 or None in offsets:
        check("camera_pan", None)
        return
    dimension = "height" if direction in ("up", "down") else "width"
    distances = np.r_[0., offsets] * (1 if direction in ("right", "down") else -1)
    thirds = distances[np.rint(np.linspace(0, len(offsets), 4)).astype(int)]
    backwards = np.max(np.maximum.accumulate(distances) - distances)
    step = np.max(np.diff(distances))
    ok = (distances[-1] >= .08 and np.min(np.diff(thirds)) >= .015 and backwards <= .02
          and step <= max(.025, 3 * distances[-1] / len(offsets)))
    check("camera_pan", ok, {"progress": np.round(thirds, 3).tolist(), "backtrack": round(float(backwards), 3),
                             "largestStep": round(float(step), 3)},
          f"pan {direction} at least 8% of frame {dimension} with progress in every third")


def mountain_range(frame):
    return len(ridge_peaks(frame)) >= 3


def ridge_peaks(frame, *, flanks=None, samples=None, boxes=()):
    """Look for several distinct peaks with extended slopes on both sides."""
    step = max(1, (max(frame.shape[:2]) + 639) // 640)
    luma = frame[::step, ::step].mean(axis=2, dtype=np.float32)
    h, w = luma.shape
    gap = max(2, h//55)
    # Estimate the local sky level above the ridge. A vignette can
    # darken both edges of a shot while leaving the skyline contrast.
    sky = luma[h//10:h//5].mean(axis=0)
    threshold = np.full(w, 135., dtype=np.float32)
    if np.median(sky[w//4:3*w//4]) >= 135:
        threshold[:w//4] = np.clip(sky[:w//4], 110, 135)
        threshold[3*w//4:] = np.clip(sky[3*w//4:], 110, 135)
    edges = (luma[:-gap] >= threshold) & (luma[:-gap] - luma[gap:] > 45)
    edges[:h//10] = False
    edges[3*h//4:] = False
    valid = edges.any(axis=0)
    if valid.mean() < .7 or np.mean(luma[4*h//5:] < 120) < .75:
        return []
    ridge = edges.argmax(axis=0) + gap
    # Broad spans can cross several stepped roofs. Check for sustained
    # local slopes before counting peaks at different scales.
    rise = np.abs(np.diff(ridge))
    sloping = valid[1:] & valid[:-1] & (rise > 0) & (rise <= np.ceil(6*h/w))
    if sloping.mean() < .4:
        return []
    # Sample five steps down each flank. A single vertical wall or an
    # isolated bright line cannot stand in for either slope.
    # A foreground subject or the image boundary can obscure one flank
    # sooner than the other. Test several spans independently per side.
    center = np.arange(w)
    unobstructed = valid.copy()
    # The silhouette of a foreground ball can resemble a peak. Do not
    # count a tracked object as direct evidence for the landscape.
    for left, top, bw, bh in boxes:
        unobstructed &= ~((center/w >= left) & (center/w <= left+bw)
                          & (ridge/h >= top) & (ridge/h <= top+bh))
    peaks = unobstructed.copy()
    sides = {}
    for sign in (-1, 1):
        flank = np.zeros(w, dtype=bool)
        for stride in {max(1, round(w/d)) for d in (110, 80, 64, 50)}:
            columns = center[5*stride:] if sign < 0 else center[:-5*stride]
            indices = columns[:, None] + sign*stride*np.arange(6)
            profile = ridge[indices]
            slope = valid[indices].all(axis=1)
            slope &= profile[:, -1] - profile[:, 0] >= .09*h
            slope &= (np.diff(profile, axis=1) >= .01*h).sum(axis=1) >= 3
            slope &= profile.min(axis=1) >= profile[:, 0] - .015*h
            flank[columns] |= slope
        peaks &= flank
        sides[sign] = flank
    last, found = -w, []
    for x in center[peaks]:
        if x - last >= .1*w:
            found.append((x/w, ridge[x]/h))
            last = x
    if flanks is not None:
        # Keep the actual skyline near complete peaks and the locations
        # of independently visible slopes for partial occlusion checks.
        for sign, flank in sides.items():
            columns = center[flank & unobstructed]
            flanks[sign] = list(zip(columns/w, ridge[columns]/h))
    if samples is not None:
        for x, y in found:
            for sign in sides:
                distance = sign*(center/w-x)
                columns = center[unobstructed & (distance > 0) & (distance <= .06) & (ridge/h > y)]
                samples[x, sign] = list(zip(columns/w, ridge[columns]/h))
    return found


def covered_peak(reference, current, shift, boxes, previous=None, visible=None):
    """Require a covered summit or one covered slope with its opposite still visible."""
    if len(current) != 2 or len(reference) < 3:
        return False
    projected = [(x-shift, y) for x, y in reference]
    if not all(any(abs(x-u) < .025 and abs(y-v) < .04 for x, y in projected) for u, v in current):
        return False
    for origin, y in reference:
        x = origin-shift
        if 0 <= x < 1 and all(abs(x-u) >= .1 for u, _ in current):
            if any(left <= x <= left+w and top <= y <= top+h for left, top, w, h in boxes):
                return True
            if previous and visible:
                for sign in (-1, 1):
                    if not any(abs(x-u) < .025 and abs(y-v) < .04 for u, v in visible[-sign]):
                        continue
                    slope = previous[origin, sign]
                    for left, top, w, h in boxes:
                        blocked = sum(left <= u-shift <= left+w and top <= v <= top+h for u, v in slope)
                        if blocked >= max(3, len(slope)/4):
                            return True
    return False


def lit_skyline(frame):
    step = max(1, (max(frame.shape[:2]) + 639) // 640)
    luma = frame[::step, ::step].mean(axis=2, dtype=np.float32)
    h, w = luma.shape
    # Find the first sustained drop from bright sky to a darker wall.
    gap = max(2, h//60)
    edges = (luma[:-gap] > 72) & (luma[gap:] < 90) & (luma[:-gap] - luma[gap:] > 34)
    edges[:h//8] = False
    edges[4*h//5:] = False
    roof = edges.argmax(axis=0) + gap
    valid = edges.any(axis=0)
    if valid.mean() < .55:
        return False
    # Require several extended, nearly horizontal edges at distinct heights.
    flat = valid[1:] & valid[:-1] & (np.abs(np.diff(roof)) <= 1)
    spans = np.flatnonzero(np.diff(np.r_[False, flat, False])).reshape(-1, 2)
    spans = spans[np.diff(spans, axis=1).ravel() >= max(3, w//70)]
    if len(spans) < 4 or (spans[:, 1]-spans[:, 0]).sum() < .24*w:
        return False
    heights = roof[spans.mean(axis=1).astype(int)]
    if np.ptp(heights) < .12*h or len(np.unique(heights*20//h)) < 3:
        return False
    # Small bright panes have a dark surround in both dimensions.
    dy, dx = max(2, h//50), max(2, w//90)
    below = valid & (np.arange(h)[:, None] > roof + dy)
    if np.mean(luma[below] < 100) < .6:
        return False
    lamps = below & (luma > 135)
    for axis, offset in ((0, dy), (1, dx)):
        lamps &= (np.roll(luma, offset, axis) < 110) & (np.roll(luma, -offset, axis) < 110)
    lamps[:dy] = lamps[-dy:] = False
    lamps[:, :dx] = lamps[:, -dx:] = False
    y, x = np.nonzero(lamps)
    return len(np.unique(x*6//w)) >= 4 and len(np.unique(y*10//h)) >= 3 and len(x) >= 16
