"""Find a neutral reflective disk independently of scene layers and planned positions."""
import numpy as np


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
