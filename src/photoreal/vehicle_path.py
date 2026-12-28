"""Fixed roadside camera and lateral sedan path for Wan VACE."""

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def vehicle_path(width, height, frames, direction):
    """Depth increases towards the camera. The tyre contact plane stays fixed."""
    # The road rises from the bottom edge to the far kerb, with a set-back
    # row of facades and street lights behind it. Draw at 2x for smooth travel.
    w, h = 2 * width, 2 * height
    y = np.linspace(0, 1, h)
    road = np.interp(y, [0, 0.49, 0.53, 0.57, 0.58, 0.76, 1], [10, 10, 58, 68, 65, 150, 251])
    background = Image.fromarray(np.broadcast_to(road[:, None], (h, w)).astype(np.uint8))
    draw = ImageDraw.Draw(background)
    for left, right, top, depth in [
        (0, 0.22, 0.05, 44),
        (0.22, 0.31, 0.29, 27),
        (0.31, 0.62, -0.1, 49),
        (0.62, 0.79, 0.13, 37),
        (0.79, 1, 0.01, 51),
    ]:
        draw.rectangle((left * w, top * h, right * w, 0.53 * h), depth)
    for x in (0.16, 0.74):
        draw.rectangle((x * w, 0.1 * h, x * w + 0.007 * w, 0.565 * h), 64)
        draw.rounded_rectangle((x * w - 0.02 * w, 0.092 * h, x * w + 0.01 * w, 0.11 * h), 3, 63)

    length = min(0.32 * w, 0.64 * h)
    base = 0.76 * h
    video = np.empty((frames, height, width, 3), np.uint8)
    sign = -1 if direction == "left" else 1
    for i, t in enumerate(np.linspace(-0.29, 0.29, frames)):
        cx = w * (0.5 + sign * t)
        image = background.copy()
        draw = ImageDraw.Draw(image)

        def point(x, y):
            return round(cx + sign * x * length), round(base - y * length)

        def circle(x, y, r, v):
            a, b = point(x, y)
            radius = round(r * length)
            draw.ellipse((a - radius, b - radius, a + radius, b + radius), v)

        # Side profile with a recessed windscreen, raised cabin and wheel arches.
        for x in (-0.31, 0.32):
            circle(x, 0.075, 0.075, 155)
        draw.polygon(
            [
                point(x, y)
                for x, y in [
                    (-0.49, 0.075),
                    (-0.49, 0.176),
                    (-0.46, 0.202),
                    (-0.34, 0.219),
                    (-0.2, 0.316),
                    (-0.13, 0.333),
                    (0.09, 0.33),
                    (0.135, 0.319),
                    (0.286, 0.219),
                    (0.444, 0.193),
                    (0.495, 0.158),
                    (0.496, 0.068),
                    (0.46, 0.052),
                    (-0.44, 0.052),
                ]
            ],
            162,
        )
        draw.polygon(
            [
                point(x, y)
                for x, y in [
                    (-0.32, 0.218),
                    (-0.18, 0.302),
                    (-0.13, 0.312),
                    (0.1, 0.307),
                    (0.25, 0.218),
                ]
            ],
            147,
        )
        draw.line((point(-0.045, 0.318), point(-0.054, 0.213)), 160, max(1, round(length * 0.012)))
        for x in (-0.31, 0.32):
            circle(x, 0.075, 0.075, 172)
            circle(x, 0.075, 0.05, 165)
        gray = image.resize((width, height), Image.Resampling.LANCZOS).filter(
            ImageFilter.GaussianBlur(max(0.5, height / 420))
        )
        video[i] = np.asarray(gray)[..., None]
    return video
