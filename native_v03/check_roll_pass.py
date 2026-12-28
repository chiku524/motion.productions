"""Check grain phase on either side of an occluder from decoded tracking shots."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import export, parse, timeline, RESOLUTIONS
from grain import load_texture
from learn import load_field
from spin import orientations


DEVELOPMENT = (
    "a small orange wooden ball rolls behind a large blue cube",
    "a medium yellow wooden ball rolls behind a large teal cylinder from right to left with a smooth start and stop",
    "a large red wooden ball rolls in front of a green cube under light moving from left to right",
    "a medium magenta wooden ball rolls behind a large magenta cube with a smooth stop",
)

CASES = (
    "a small yellow wooden ball rolls behind a large purple cylinder from right to left",
    "a medium red wooden sphere rolls behind a large red wooden cube with a smooth start",
    "a medium blue wooden ball rolls in front of a large orange cone from right to left with a smooth stop",
    "a large orange wooden sphere rolls behind a large green cube under light moving from right to left",
)


def read_angles(video, camera, ball, device, exposure=()):
    # A pair tracking camera translates with the sphere. Its optical axis
    # aims at z=0, so the sphere can be off centre even when following it.
    _, h, w, _ = video.shape
    eye, ray = camera.rays((2 * w, 2 * h), device)
    delta = eye.new_tensor(ball.center) - eye
    along = (delta * ray).sum(-1)
    disc = ball.radius**2 - (delta - along[..., None] * ray).square().sum(-1)
    y, x = torch.where(disc > 0)
    if not y.numel():
        raise ValueError("Sphere is outside the view")
    left, right = int(x.min()) // 2, int(x.max()) // 2 + 1
    top, bottom = int(y.min()) // 2, int(y.max()) // 2 + 1
    k = int(0.3 * min(bottom - top, right - left))
    cy = (top + bottom) // 2
    cx = (left + right) // 2
    crop = (slice(2 * (cy - k), 2 * (cy + k)), slice(2 * (cx - k), 2 * (cx + k)))
    distance = along[crop] - disc[crop].sqrt()
    xyz = (distance[..., None] * ray[crop] - delta) / ball.radius
    if not torch.isfinite(xyz).all():
        raise ValueError("Expected a calibrated sphere crop")
    if exposure:
        samples = [xyz]
        for view, center in exposure:
            origin, d = view.rays((2 * w, 2 * h), device)
            d = d[crop]
            shift = origin.new_tensor(center) - origin
            projection = (shift * d).sum(-1)
            discriminant = ball.radius**2 - (shift - projection[..., None] * d).square().sum(-1)
            t = projection - discriminant.clamp_min(0).sqrt()
            samples.append((t[..., None] * d - shift) / ball.radius)
        xyz = torch.stack(samples)
    return orientations(video[:, cy - k : cy + k, cx - k : cx + k], *xyz.unbind(-1))


def evaluate(path, prompt, device):
    frames = list(timeline(parse(prompt)))
    camera, (ball, _) = frames[0]
    video = np.stack(io.mimread(path))
    assert len(video) == len(frames) == 32
    angles, confidence = read_angles(video, camera, ball, device)
    # The observer gets only a static calibration. Use ground truth below for scoring.
    counts = np.array(
        [
            f["visible_pixels"][0]
            for f in json.loads(path.with_suffix(".json").read_text())["frames"]
        ]
    )
    truth = np.array([-(cast[0].center[0] - ball.center[0]) / ball.radius for _, cast in frames])
    if "passes" in prompt:
        truth[:] = 0
    residual = np.exp(1j * (angles - truth))
    err = np.rad2deg(np.abs(np.angle(residual)))
    good = confidence >= 0.65
    hidden = counts == 0
    full = counts >= 0.98 * counts.max()
    gap = None
    assert hidden.any() == ("behind" in prompt), path
    if hidden.any():
        missing = np.flatnonzero(hidden)
        measured = np.flatnonzero(good)
        assert measured[0] < missing[0] and measured[-1] > missing[-1], path
        before = measured[measured < missing[0]][-1]
        after = measured[measured > missing[-1]][0]
        gap = float(np.rad2deg(abs(np.angle(residual[after] / residual[before]))))
    return dict(
        name=path.name,
        detected=int(good.sum()),
        hidden=int(hidden.sum()),
        false=int((good & hidden).sum()),
        missed_full=int((~good & full).sum()),
        mean=float(err[good].mean()),
        worst=float(err[good].max()),
        gap=gap,
    ), counts


def run(path, model, texture, device, render, cases):
    path.mkdir(parents=True, exist_ok=not render)
    rows = []
    for resolution in RESOLUTIONS:
        for i, case in enumerate(cases):
            counts = None
            for action in ("rolls", "passes"):
                prompt = case.replace("rolls", action) + " with a tracking camera"
                file = path / f"{resolution}-{i}-{action}.mp4"
                if render:
                    export(
                        model,
                        prompt,
                        file,
                        quality="studio",
                        resolution=resolution,
                        texture=texture,
                    )
                row, visible = evaluate(file, prompt, device)
                if counts is not None:
                    np.testing.assert_array_equal(visible, counts)
                counts = visible
                rows.append(row)
                print(row, flush=True)
        if render:
            (path / "results.json").write_text(json.dumps(rows, indent=2))
    for row in rows:
        assert row["false"] == 0 and row["mean"] < 1 and row["worst"] < 6, row
        assert row["missed_full"] <= 2 and (row["gap"] or 0) < 6, row


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("geometry", type=Path)
    p.add_argument("texture", type=Path)
    p.add_argument("path", type=Path)
    p.add_argument("--device", default="cuda")
    p.add_argument("--replay", action="store_true")
    p.add_argument("--development", action="store_true")
    args = p.parse_args()
    torch.set_num_threads(4)
    run(
        args.path,
        load_field(args.geometry, args.device),
        load_texture(args.texture, args.device),
        args.device,
        not args.replay,
        DEVELOPMENT if args.development else CASES,
    )
