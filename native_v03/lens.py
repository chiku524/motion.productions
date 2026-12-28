"""Thin lens samples and continuous focus targets for the native camera."""

from dataclasses import dataclass
import math

import torch
from torch.nn.functional import normalize
from camera import Camera, render

TARGETS = ("first", "second", "third")
FOCUS = TARGETS + tuple(f"{a}-to-{b}" for a in TARGETS for b in TARGETS if a != b)
SAMPLES = 16
DEFAULT_RADIUS = 0.16


@dataclass(frozen=True)
class Lens(Camera):
    focus: float = 6.0
    aperture_offset: tuple = (0.0, 0.0)

    def rays(self, size, device):
        if not math.isfinite(self.focus) or self.focus <= 0:
            raise ValueError("Focus distance must be positive")
        eye, d = super().rays(size, device)
        if self.aperture_offset == (0.0, 0.0):
            return eye, d
        forward = normalize(eye.new_tensor(self.target) - eye, dim=0)
        right = normalize(torch.linalg.cross(forward, eye.new_tensor((0.0, 1.0, 0.0))), dim=0)
        up = torch.linalg.cross(right, forward)
        if len(self.aperture_offset) == 4:
            # The four spatial samples of a studio pixel each see a different
            # aperture point. Each tile is the same to avoid temporal noise.
            h, w = d.shape[:2]
            if h % 2 or w % 2:
                raise ValueError("A tiled aperture requires a 2x2 studio grid")
            tile = eye.new_tensor(self.aperture_offset).view(2, 2, 2)
            offset = (right * tile[..., 0:1] + up * tile[..., 1:2]).repeat(h // 2, w // 2, 1)
        else:
            offset = right * self.aperture_offset[0] + up * self.aperture_offset[1]
        # All aperture samples for one pixel converge on the same point.
        point = d * (self.focus / (d * forward).sum(-1, keepdim=True))
        return eye + offset, normalize(point - offset, dim=-1)


def disk(radius, count=SAMPLES):
    """Concentric equal-area sectors, ordered as diametrically opposed pairs."""
    if count not in (16, 20):
        raise ValueError("Expected 16 stationary or 20 joint lens samples")
    # A moving shutter uses one inner and one perpendicular outer pair per time.
    rings = (6, 10) if count == 16 else (10, 10)
    start = 0
    for n in rings:
        angle0 = 0 if not start else (math.pi / 2 if count == 20 else math.tau * 0.32 / n)
        dist = radius * math.sqrt((start + 0.5 * n) / count)
        for i in range(n // 2):
            a = angle0 + math.tau * i / n
            x, y = dist * math.cos(a), dist * math.sin(a)
            yield x, y
            yield -x, -y
        start += n


def validate_focus(plan, focus, aperture, preview=False):
    if preview and not focus:
        raise ValueError("Lens preview requires a focus target")
    if focus is None:
        if aperture is not None:
            raise ValueError("Specify a focus target with the aperture radius")
        return
    if focus not in FOCUS or any(
        TARGETS.index(k) >= len(plan.objects) for k in focus.split("-to-")
    ):
        raise ValueError("Choose existing subjects in prompt order for focus")
    if aperture is not None and not 0 < aperture <= 0.25:
        raise ValueError("Use an aperture radius above zero and at most 0.25")


def distance(camera, objects, focus, t):
    axis = [a - b for a, b in zip(camera.target, camera.eye)]
    length = math.hypot(*axis)

    def plane(name):
        obj = objects[TARGETS.index(name)]
        # Aim slightly inside a curved surface so more of the face stays sharp.
        depth = sum((a - b) * v for a, b, v in zip(obj.center, camera.eye, axis)) / length
        return depth - obj.radius * (0.7 if obj.shape == "sphere" else 1)

    names = focus.split("-to-")
    a, b = plane(names[0]), plane(names[-1])
    if min(a, b) <= 0:
        raise ValueError("Focus target behind the lens")
    u = t * t * (3 - 2 * t)
    return 1 / ((1 - u) / a + u / b)


def integrate(model, cam, cast, light, options, depth, offsets, preview=False):
    if not offsets:
        raise ValueError("At least one lens sample is required")
    if preview:
        if len(offsets) % 4:
            raise ValueError("Use a multiple of four aperture points for preview")
        offsets = [tuple(offsets[i : i + 4]) for i in range(0, len(offsets), 4)]
    result = None
    for xy in offsets:
        lens = Lens(cam.eye, cam.target, cam.fov, depth, xy)
        sample = render(model, lens, cast, light=light, **options)[0]
        result = sample if result is None else result + sample
    return result / len(offsets)


def arguments(parser):
    parser.add_argument(
        "--lens-preview", action="store_true", help="Share aperture points across studio subpixels"
    )
    parser.add_argument(
        "--focus",
        choices=FOCUS,
        help="Subject in prompt order or a focus pull such as first-to-second",
    )
    parser.add_argument(
        "--aperture", type=float, help="Lens radius in scene units (default 0.16 with focus)"
    )
