"""Project visible native surfaces forward one frame using pose and range buffers."""

import argparse
import json
import math
from pathlib import Path

import imageio.v2 as io
import numpy as np
from PIL import Image, ImageDraw

from camera import Camera, Object
from direct import RESOLUTIONS, parse
from geometry import rotation


def basis(camera, height):
    eye = np.array(camera.eye, dtype=float)
    forward = np.asarray(camera.target) - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 1, 0])
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    return (
        eye,
        np.stack([right, down, forward]),
        height / (2 * math.tan(math.radians(camera.fov) / 2)),
    )


def local(obj):
    """Map row-vector offsets to the same material coordinates as shade_surface."""
    if obj.orientation is not None:
        return np.asarray(obj.orientation)
    turn = rotation(obj.yaw, obj.pitch, "cpu").numpy().astype(float)
    if obj.roll is not None:
        c, s = math.cos(obj.roll), math.sin(obj.roll)
        turn = turn @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    return turn


def project(points, camera, shape):
    h, w = shape
    eye, axes, focal = basis(camera, h)
    target = (points - eye) @ axes.T
    uv = target[:, :2] * (focal / np.maximum(1e-8, target[:, 2:])) + [(w - 1) / 2, (h - 1) / 2]
    return uv, target[:, 2], np.linalg.norm(target, axis=1)


def sample_pair(a, b, ids, depth, following, next_depth):
    h, w = ids.shape
    y, x = np.nonzero(ids)
    xy = np.stack((x, y), axis=1)
    eye, axes, focal = basis(Camera(**a["camera"]), h)
    rays = np.column_stack([x - (w - 1) / 2, y - (h - 1) / 2, np.full(len(x), focal)]) @ axes
    surface = eye + rays * (depth[y, x] / np.linalg.norm(rays, axis=1))[:, None]
    moved = np.empty_like(surface)
    translated = np.empty_like(surface)
    for start, end in zip(a["objects"], b["objects"], strict=True):
        src, dst = Object(**start), Object(**end)
        if (src.identity, src.shape, src.radius) != (dst.identity, dst.shape, dst.radius):
            raise ValueError("Changing identity or geometry")
        selection = ids[y, x] == src.identity
        offset = surface[selection] - src.center
        translated[selection] = offset + dst.center
        moved[selection] = offset @ local(src) @ local(dst).T + dst.center
    camera = Camera(**b["camera"])
    uv, z, r = project(moved, camera, ids.shape)
    tolerance = 2 * r / basis(camera, h)[2]
    valid = (z > 0) & (uv[:, 0] >= 0) & (uv[:, 1] >= 0) & (uv[:, 0] <= w - 1) & (uv[:, 1] <= h - 1)
    u, v = np.rint(uv).astype(int).T
    u, v = u.clip(0, w - 1), v.clip(0, h - 1)
    valid &= (ids[y, x] == following[v, u]) & (np.abs(next_depth[v, u] - r) <= tolerance)
    linear = project(translated, camera, ids.shape)[0]
    return xy, uv, linear, valid


def sample(image, uv):
    h, w = image.shape[:2]
    x, y = np.clip(uv, [0, 0], [w - 1, h - 1]).T
    j, i = x.astype(int), y.astype(int)
    a, b = (x - j)[:, None], (y - i)[:, None]
    right, down = np.minimum(w - 1, j + 1), np.minimum(h - 1, i + 1)
    return (image[i, j] * (1 - a) + image[i, right] * a) * (1 - b) + (
        image[down, j] * (1 - a) + image[down, right] * a
    ) * b


def overlay(image, xy, uv, valid, cut):
    canvas = (image * 0.55).astype(np.uint8)
    if cut:
        canvas[:5] = [255, 199, 71]
        return canvas
    x, y = xy.T
    canvas[y[valid], x[valid]] = image[y[valid], x[valid]]
    canvas[y[~valid], x[~valid]] = [244, 103, 116]
    im = Image.fromarray(canvas)
    pen = ImageDraw.Draw(im)
    step = max(8, len(image) // 22)
    for p, q in zip(
        xy[valid & (x % step == 0) & (y % step == 0)],
        uv[valid & (x % step == 0) & (y % step == 0)],
        strict=True,
    ):
        pen.line([tuple(p), tuple(q)], fill=(125, 252, 216), width=1)
        pen.point(tuple(q), fill=(255, 226, 113))
    return np.asarray(im)


def analyze(clip, out=None):
    meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf8"))
    rows = meta["frames"]
    with np.load(clip.with_suffix(".npz"), allow_pickle=False) as data:
        ids, depth = data["instance_id"], data["range_world"]
    w, h = RESOLUTIONS[meta.get("resolution", "256x256")]
    if ids.shape != depth.shape or ids.shape != (len(rows), h, w) or not 2 <= len(rows) <= 64:
        raise ValueError("Expected matching native frame and buffer dimensions")
    keys = list(range(1, len(rows[0]["objects"]) + 1))
    if not keys or any([o["identity"] for o in row["objects"]] != keys for row in rows):
        raise ValueError("Inconsistent subject order")
    if (
        ids.dtype != np.uint8
        or ids.max() > len(keys)
        or not np.isfinite(depth[ids > 0]).all()
        or (depth[ids > 0] <= 0).any()
    ):
        raise ValueError("Invalid identity or foreground depth")
    plan = parse(meta["prompt"], spin=meta.get("spin", False))
    if meta.get("camera_schedule") != plan.schedule() or len(rows) != plan.frames:
        raise ValueError("Unexpected camera schedule or frame count")
    cuts = {start for start, _ in plan.cuts}
    if out:
        out.mkdir(parents=True)
        flow = np.zeros((len(rows) - 1, h, w, 2), np.float32)
        mask = np.zeros(flow.shape[:-1], bool)
    stats = []
    writer = None
    try:
        if out:
            writer = io.get_writer(out / "motion.mp4", fps=16, codec="libx264", quality=9)
        with io.get_reader(clip) as reader:
            if reader.get_meta_data()["fps"] != 16 or reader.count_frames() != len(rows):
                raise ValueError("Video does not match the native shot")
            first = reader.get_next_data()
            for k, (a, b) in enumerate(zip(rows, rows[1:])):
                second = reader.get_next_data()
                if first.shape != second.shape or first.shape != (h, w, 3):
                    raise ValueError("Unexpected video dimensions")
                cut = k + 2 in cuts
                if cut:
                    stats.append(dict(source=k + 1, cut=True))
                    if writer:
                        writer.append_data(overlay(first, None, None, None, True))
                else:
                    xy, uv, linear, ok = sample_pair(
                        a, b, ids[k], depth[k], ids[k + 1], depth[k + 1]
                    )
                    x, y = xy[ok].T
                    pixels = first[y, x].astype(float)

                    def error(candidate):
                        return float(np.abs(candidate - pixels).sum()) if len(x) else 0.0

                    stats.append(
                        dict(
                            source=k + 1,
                            cut=False,
                            foreground=len(ok),
                            valid=len(x),
                            fixed=error(second[y, x]),
                            translation=error(sample(second, linear[ok])),
                            rigid=error(sample(second, uv[ok])),
                        )
                    )
                    if writer:
                        flow[k, y, x] = uv[ok] - xy[ok]
                        mask[k, y, x] = True
                        writer.append_data(overlay(first, xy, uv, ok, False))
                first = second
            if writer:
                writer.append_data(first)
    finally:
        if writer:
            writer.close()
    totals = {
        key: sum(row.get(key, 0) for row in stats)
        for key in ("foreground", "valid", "fixed", "translation", "rigid")
    }
    count = totals["valid"]
    summary = dict(
        foreground=totals["foreground"],
        valid=count,
        cuts=sorted(cuts),
        mae={
            key: totals[key] / (3 * count) if count else None
            for key in ("fixed", "translation", "rigid")
        },
    )
    if out:
        with io.get_reader(out / "motion.mp4") as reader:
            if reader.count_frames() != len(rows):
                raise ValueError("Incomplete motion overlay")
        np.savez_compressed(out / "motion.npz", flow=flow, valid=mask)
        (out / "metrics.json").write_text(
            json.dumps(dict(summary=summary, transitions=stats), indent=2)
        )
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("clip", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    print(json.dumps(analyze(args.clip, args.out), indent=2))
