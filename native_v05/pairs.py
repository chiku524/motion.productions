"""Native two-mover scenes. The front and rear travel in separate depth lanes."""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_v04"))
from role import CLASSES, COLORS, MODELS, WoodResponse, render_sequence  # noqa: E402
from camera import Object, Camera  # noqa: E402
from observer import rgb  # noqa: E402


def scene(seed, kind, cut):
    r = random.Random(seed)
    a, b = r.sample(CLASSES[1:], 2)
    c, d = r.sample(COLORS, 2)
    m, n = r.choices(("wood", "plastic", "rubber", "metal"), k=2)
    if kind in ("shape", "twins"):
        b = a
    if kind in ("colour", "twins"):
        d = c
        n = m
    if kind == "glass":
        n = "glass"
    if kind == "twins":
        a = b = "sphere"
    radius = r.uniform(0.27, 0.355)
    return dict(
        seed=seed,
        kind=kind,
        cut=cut,
        shapes=[a, b],
        colours=[c, d],
        materials=[m, n],
        radii=[radius, radius if kind == "twins" else radius * r.uniform(0.92, 1.08)],
        side=r.choice([-1, 1]),
        view=r.uniform(-0.95, 0.95),
        height=r.uniform(0.75, 1.55),
        light=[r.uniform(-1, 1), r.uniform(0.65, 1), r.uniform(0.1, 1)],
    )


def poses(spec, j):
    t = j / 31
    u = spec["view"] + 0.65 * (t - 0.5)
    if spec["cut"] and j + 1 >= spec["cut"]:
        # Hold the cut direction fixed on the final test path even if
        # the camera subsequently crosses the centre of the studio.
        direction = spec.get("cut_side", 1 if u < 0 else -1)
        u = -u + 0.75 * direction
    camera = Camera((u, spec["height"], 6.6), (0, 0.48, 0), 43)
    if spec.get("reverse"):
        # Low, head-on overlap, then a reverse angle from the other side.
        y = spec.get("low", 0.31)
        camera = Camera(
            (spec.get("lateral", 0), y, 6.6 if j + 1 < spec["cut"] else -6.6), (0, 0.31, 0), 43
        )
        t = min(j / 30, 1)
    cast = []
    for k, sign in enumerate((1, -1)):
        radius = spec["radii"][k]
        phase = t + sign * spec.get("pace", 0) * t * (1 - t)
        x = spec["side"] * sign * (2 * phase - 1) * 1.5
        cast.append(
            Object(
                k + 1,
                spec["shapes"][k],
                (x, radius, -0.55 * sign),
                radius,
                rgb(spec["colours"][k]),
                spec["materials"][k],
            )
        )
    return camera, cast


def renderer(root, device):
    def load(name):
        file, fn = MODELS[name]
        return fn(root / file, device)

    field = load("geometry")
    response = WoodResponse(load("texture"), load("response"))

    def run(spec, times, size):
        return render_sequence(
            field,
            [poses(spec, j) for j in times],
            size,
            spec["light"],
            response=response,
            fast=True,
            shadows=True,
            object_shadows=True,
        )

    return run
