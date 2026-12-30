"""Locate neutral mirror surfaces independently of scene layers and planned positions."""
import numpy as np


def neutral_face(frame, subject):
    """Find a neutral planar face between two upright edges on the ball's path."""
    if not subject:
        return None
    sx, sy, (_, _, bw, bh) = subject
    h, w = frame.shape[:2]
    r = round((bw+bh)/4)
    y = round(sy*h)
    if r < 7 or y < r or y+r >= h:
        return None
    gray = frame.mean(axis=2)
    band = gray[y-r//2:y+r//2]
    edges = np.count_nonzero(abs(np.diff(band, axis=1)) >= 9, axis=0)
    columns = np.flatnonzero(edges >= .6*r) + 1
    columns = columns[abs(columns - sx*w) > 1.5*r]
    if len(columns) > 32:
        return None
    candidates = []
    for left in columns:
        for right in columns:
            if not 1.6*r <= right-left <= 2.4*r:
                continue
            face = frame[y-r//3:y+r//3, left+1:right-1]
            if np.median(np.ptp(face, axis=2)) > 24 or face.mean(axis=2).std() > 10:
                continue
            # A second, brighter plane must meet the front at a roof edge.
            top = gray[y-r:y, left+1:right-1].max(axis=0)
            if np.median(top) < face.mean()+18:
                continue
            candidates.append((edges[left-1]+edges[right-1], int(left), int(right), y, r))
    return max(candidates)[1:] if candidates else None


def face_sample(pixels, face):
    """Separate the passing disk from color visible on the upper mirror face."""
    if face is None:
        return None, None
    left, right, y0, r = face
    x, y = pixels
    # The lower arc stays clear of the reflected image on the tilted plane.
    lower = x[(y >= y0+.35*r) & (y < y0+.8*r)]
    if len(lower) < .35*r*r:
        return None, None
    cx = float(np.median(lower))
    distance = np.hypot(x-cx, y-y0)
    if np.count_nonzero(distance <= r) < .72*np.pi*r*r:
        return None, None
    reflected = (distance > 1.15*r) & (x >= left) & (x < right) & (y >= y0-r) & (y < y0+.35*r)
    center = float(x[reflected].mean()) if reflected.sum() >= .06*r*r else None
    return cx, center


def check_face_pass(samples, face, end_face, check):
    if len(samples) < 20:
        check("mirror_face", None)
        return
    stable = face and end_face and np.max(np.abs(np.subtract(face, end_face))) <= .3*face[3]
    check("mirror_face", bool(stable))
    if not stable:
        return
    left, right, _, r = face
    centers = [x for x, _ in samples if x is not None]
    full = len(centers) == len(samples)
    crossing = (full and centers[0] < left-r and centers[-1] > right+r
                and np.min(np.diff(centers)) >= -.15*r and np.max(np.diff(centers)) < r
                and min(abs(x-(left+right)/2) for x in centers) < .5*r)
    check("foreground_pass", crossing, len(centers), "continuous left-to-right disk across the mirror")
    reflected = [u for x, u in samples if u is not None and .45*r < x-u < 3*r]
    advance = (reflected[-1]-reflected[0])/r if reflected else 0.
    check("moving_reflection", len(reflected) >= max(3, .08*len(samples)) and advance > .55,
          {"frames": len(reflected), "travelRadii": round(advance, 3)},
          "trailing color moves > 0.55 radii across the mirror in >= 8% of frames")


def neutral_disk(frame, subject, last, *, box=False):
    """Search for a second, similarly sized disk using radial edge contrast."""
    sx, sy, (_, _, bw, bh) = subject
    # Projected side faces make a box wider than a disk of the same
    # nominal size. Compare several candidate rims, then reuse the winner.
    if box:
        radii = [last[2][2] // 2] if last else [round(s * min(bw, bh)) for s in (.4, .45, .5)]
    else:
        radii = [round((bw + bh) / 4)]
    luma = frame.mean(axis=2)
    best, disk = 0., None
    for radius in radii:
        candidate = _disk_at_radius(frame, luma, sx, sy, radius, last)
        if candidate and candidate[0] > best:
            best, disk = candidate
    return disk


def _disk_at_radius(frame, luma, sx, sy, radius, last):
    h, w = luma.shape
    margin = radius + 3
    if radius < 7 or 2 * margin >= min(h, w):
        return None
    if last is None:
        y, x = np.mgrid[margin:h-margin:2, margin:w-margin:2]
    else:
        cx, cy = round(last[0] * w), round(last[1] * h)
        y, x = np.mgrid[max(margin, cy-3):min(h-margin, cy+4), max(margin, cx-3):min(w-margin, cx+4)]
    valid = (x - sx*w)**2 + (y - sy*h)**2 > (2 * radius)**2
    x, y = x[valid], y[valid]
    if not x.size:
        return None
    # A partial edge on a wall or floor should not outvote a full silhouette.
    angles = np.arange(32) * (np.pi / 16)
    dx, dy = np.cos(angles), np.sin(angles)

    def ring(r):
        return luma[y[:, None] + np.rint(r*dy).astype(int), x[:, None] + np.rint(r*dx).astype(int)]

    contrast = np.abs(ring(radius - 2) - ring(radius + 2))
    score = np.minimum(contrast, 35).mean(axis=1)
    winner = int(score.argmax())
    if score[winner] < 12:
        return None
    cx, cy = int(x[winner]), int(y[winner])
    patch = frame[cy-radius:cy+radius, cx-radius:cx+radius]
    yy, xx = np.ogrid[-radius:radius, -radius:radius]
    inside = patch[xx*xx + yy*yy < (.9*radius)**2]
    if np.median(np.ptp(inside, axis=1)) > 24 or np.percentile(inside.mean(axis=1), 95) < 150:
        return None
    return score[winner], (cx / w, cy / h, (cx-radius, cy-radius, 2*radius, 2*radius))


def aligned_reflection(raw, step, subject, disk, hue):
    """Measure native-resolution reflected color relative to the outer subject."""
    left, top, size, _ = disk[2]
    r = size * step // 2
    cx, cy = left * step + r, top * step + r
    patch = raw[cy-r:cy+r, cx-r:cx+r].astype(np.int16)
    y, x = np.ogrid[-r:r, -r:r]
    chroma = patch - patch.min(axis=2, keepdims=True)
    strength = chroma.max(axis=2)
    match = (strength >= 35) & (x*x + y*y < (.94*r)**2)
    error = np.abs(chroma - strength[..., None] * hue).max(axis=2)
    ys, xs = np.nonzero(match & (error <= .35 * strength))
    if not 3 <= xs.size <= .18 * np.pi * r*r:
        return False
    reflected = np.array([xs.mean()-r, ys.mean()-r])
    source = (np.array(subject[:2]) - disk[:2]) * raw.shape[1::-1]
    length = np.linalg.norm(reflected)
    return .42*r < length < .94*r and reflected @ source > .90 * length * np.linalg.norm(source)
