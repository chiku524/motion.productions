"""Bounded virtual camera for native Wan video, in output-pixel coordinates."""

import re

import numpy as np


def choreography(text, camera, action, direction, count):
    """Keep the subject's direction independent of a camera instruction."""
    if camera == "pan" and action in ("stand", "parked"):
        move = re.search(
            r"\bpan(?:s|ning)?(?: slowly)?(?:(?: from)? (?:left|right) to| to the| to)? (left|right)\b",
            text,
        )
        side = move[1] if move else "right"
        return "pan_" + side, (
            "wide establishing view, complete subjects spaced across the middle of the shot, "
            "clear space at both edges, stationary subjects against distinct background landmarks"
        )
    if (
        camera == "explicit"
        and action in ("walk", "cross")
        and count == 1
        and re.search(r"\b(?:tracking shot|tracking camera|camera follows)\b", text)
    ):
        facing = f"facing {direction}, " if direction else ""
        view = (
            "full body, natural strides, both feet in view"
            if action == "walk"
            else "entire vehicle in view"
        )
        return "follow", (
            f"{facing}side view, {view}, camera travels alongside at matching speed, "
            "subject stays near centre with space ahead"
        )
    if camera == "static" and action == "cross":
        start, end = ("right", "left") if direction == "left" else ("left", "right")
        return "cross", (
            f"starts in the {start} third, passes the centre and reaches the {end} third, "
            "constant speed, fixed view of the whole crossing, buildings stay in place"
        )
    return "", ""


def source_width(width, motion):
    if motion not in ("pan_right", "pan_left", "follow"):
        return width
    # Whole VACE patches. Cap the extra work on larger renders.
    return width + min(64, max(16, round(width / 208) * 16))


def _smooth(values, radius):
    kernel = np.hanning(2 * radius + 3)[1:-1]
    return np.convolve(np.pad(values, radius, mode="edge"), kernel / kernel.sum(), mode="valid")


def _follow(video, width, plan, detector):
    from .verification import associate, vehicle_boxes

    if detector is None:
        return None
    indices = np.linspace(0, len(video) - 1, min(9, len(video)), dtype=int)
    frames = video[indices]
    boxes = getattr(detector(frames, plan.subject, plan.count), "boxes", None)
    if boxes is None:
        return None
    if plan.vehicle_color:
        boxes = vehicle_boxes(frames, boxes, plan.vehicle_color)
    tracks = [t for t in associate(boxes) if len(t) >= max(3, len(indices) * 0.6)]
    if not tracks:
        return None
    # Fit one continuous path. Never switch to another detection during occlusion.
    subject = max(tracks, key=lambda t: sum(w * h for _, _, _, w, h in t))
    steps, x, *_ = np.array(subject).T
    target = {"right": 0.45, "left": 0.55}.get(plan.direction, 0.5)
    desired = x * video.shape[2] - width * target
    path = np.interp(np.arange(len(video)), indices[steps.astype(int)], desired)
    path = np.clip(path, 0, video.shape[2] - width)
    return _smooth(path, max(2, len(video) // 5))


def frame_video(video, width, plan, detector):
    """Move a fixed-size viewport. Use only source pixels, never synthesize borders."""
    n, h, w, _ = video.shape
    extra = w - width
    info = dict(mode=plan.motion, source_width=w)
    if not extra:
        return video, info
    if all(np.array_equal(frame, video[0]) for frame in video[1:]):
        # A moving crop must never turn a frozen generation into a passing shot.
        info["frozen_source"] = True
        return video[:, :, extra // 2 : extra // 2 + width], info
    if plan.motion == "follow":
        offsets = _follow(video, width, plan, detector)
        info["tracked"] = offsets is not None
        if offsets is None:
            offsets = np.full(n, extra / 2)
    else:
        t = np.linspace(0, 1, n)
        offsets = extra * t * t * (3 - 2 * t)
        if plan.motion == "pan_left":
            offsets = offsets[::-1]
    result = np.empty((n, h, width, 3), np.uint8)
    for i, pos in enumerate(np.clip(offsets, 0, extra)):
        left = int(pos)
        a = video[i, :, left : left + width]
        fraction = pos - left
        if fraction:
            b = video[i, :, left + 1 : left + width + 1]
            result[i] = np.rint(a * np.float32(1 - fraction) + b * np.float32(fraction))
        else:
            result[i] = a
    info["left_pixels"] = np.round(offsets, 3).tolist()
    return result, info


def exposure_residual(video):
    """High-frequency global luma variations in code values, without frame blending."""
    sample = video[:, ::6, ::6].astype(np.float32)
    luma = (sample @ np.array([0.2126, 0.7152, 0.0722], np.float32)).mean((1, 2))
    return _smooth(luma, 2) - luma


def steady_exposure(video, text=""):
    if re.search(
        r"\b(?:flashes|flashing|flash|lightning|strobe|flicker\w*|puls\w*|fade\w*)\b",
        text,
    ):
        return video
    residual = exposure_residual(video)
    if np.max(np.abs(residual)) > 8 or np.max(np.abs(residual)) < 0.5:
        return video
    # One monotone lookup table per frame, shared across channels. Anchor black and white.
    levels = np.arange(256, dtype=np.float32)
    weight = np.minimum(1, np.minimum(levels, 255 - levels) / 40)
    output = np.empty_like(video)
    for i, change in enumerate(np.clip(residual, -3, 3)):
        lut = np.rint(levels + weight * change).astype(np.uint8)
        output[i] = lut[video[i]]
    return output


def parked_similarity(samples, track):
    """Compare early and late interior patches after correcting for box size."""
    from PIL import Image

    height, width = samples.shape[1:3]
    patches = []
    window = min(3, len(track) // 2)
    for i, x, y, w, h in track[:window] + track[-window:]:
        left, top = max(0, int((x - 0.4 * w) * width)), max(0, int((y - 0.4 * h) * height))
        patch = samples[i, top : int((y + 0.4 * h) * height), left : int((x + 0.4 * w) * width)]
        if min(patch.shape[:2]) < 10:
            return None
        gray = Image.fromarray(patch).convert("L").resize((24, 12))
        pixels = np.asarray(gray, dtype=float).ravel()
        if pixels.std() < 2:
            return None
        patches.append((pixels - pixels.mean()) / pixels.std())
    a = np.asarray(patches)
    return float(np.median(a[:window] @ a[window:].T / a.shape[1]))


def check_profile(samples, tracking, checker):
    """A dolly shot from behind can have strong apparent lateral motion."""
    from PIL import Image

    candidates = [t for t, p in zip(tracking["tracks"], tracking["trajectories"]) if p["matches"]]
    track = max(candidates, key=lambda t: sum(w * h for _, _, _, w, h in t))
    height, width = samples.shape[1:3]
    crops = []
    for i, x, y, _, h in track:
        cx, cy, r = x * width, y * height, 0.62 * h * height
        crops.append(Image.fromarray(samples[i]).crop((cx - r, cy - r, cx + r, cy + r)))
    return checker(crops, "side_profile")


def path_evidence(tracking, plan):
    """Check screen composition separately from world-relative action."""
    tracks = tracking["tracks"]
    if not tracks or not plan.motion:
        return None
    paths = tracking["trajectories"]
    candidates = [i for i in range(len(tracks)) if not paths or paths[i]["matches"]]
    if not candidates:
        return None
    index = max(candidates, key=lambda i: sum(w * h for _, _, _, w, h in tracks[i]))
    step, x, y, _, _ = np.array(tracks[index]).T
    travel = float(x[-1] - x[0])
    centered = float(np.mean((x >= 0.25) & (x <= 0.75)))
    velocity = np.diff(np.stack([x, y], axis=1), axis=0) / np.diff(step)[:, None]
    change = float(np.max(np.linalg.norm(np.diff(velocity, axis=0), axis=1)))
    framed = None
    if plan.motion == "cross":
        framed = bool(
            abs(travel) >= 0.30
            and min(x) < 0.45
            and max(x) > 0.55
            and (not paths or paths[index]["dx"] * travel > 0)
            and (not plan.direction or (travel > 0) == (plan.direction == "right"))
        )
    elif plan.motion == "follow":
        framed = centered >= 0.75
    return dict(
        track_index=index,
        screen_dx=travel,
        center_fraction=centered,
        max_velocity_change=change,
        framed=framed,
    )
