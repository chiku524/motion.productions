"""Controlled retakes, including independent centre measurements on decoded frames."""

import argparse
from dataclasses import replace
import json
import math
from pathlib import Path
import unittest

import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from direct import export, parse, timeline
from learn import load_field
from rebound import load_controller


class Rebounds(unittest.TestCase):
    controller = None

    def test_all_heights(self):
        for size in ("small", "medium", "large", ""):
            for direction in ("right", "left"):
                template = None
                previous = 0
                for pc in range(12, 91):
                    plan = parse(
                        f"a {size} red sphere bounces {direction} with a {pc} percent rebound"
                    )
                    seq = list(timeline(plan))
                    cameras = [cam for cam, _ in seq]
                    balls = [objects[0] for _, objects in seq]
                    if template is None:
                        template = (cameras, balls[0])
                    self.assertEqual(template, (cameras, balls[0]))
                    self.assertTrue(
                        all(replace(o, center=balls[0].center) == balls[0] for o in balls)
                    )
                    r = balls[0].radius
                    drop = 2.8 - r
                    first = math.ceil(16 * math.sqrt(2 * drop / 9.81))
                    peak = max(o.center[1] - r for o in balls[first:])
                    self.assertAlmostEqual(peak / drop, pc / 100)
                    self.assertAlmostEqual(balls[-1].center[0], -balls[0].center[0])
                    self.assertGreaterEqual(min(o.center[1] for o in balls), r)
                    if self.controller is not None:
                        estimated = list(timeline(plan, self.controller))
                        self.assertEqual(seq[0], estimated[0])
                        height = max(objects[0].center[1] - r for _, objects in estimated[first:])
                        self.assertGreater(height, previous)
                        previous = height
                        self.assertLess(abs(height - peak), 0.001)
                        for (_, objects), ball in zip(estimated, balls, strict=True):
                            self.assertLess(math.dist(objects[0].center, ball.center), 0.005)
                        spinning = parse(
                            f"a {size} red wooden sphere bounces {direction} with a {pc} percent rebound",
                            spin=True,
                        )
                        for (_, (s,)), (_, (base,)) in zip(
                            timeline(spinning, self.controller), estimated, strict=True
                        ):
                            self.assertLess(math.dist(s.center, base.center), 1e-12)

    def test_bad_request(self):
        for action in (
            "moves right with a low rebound",
            "stands still with a high rebound",
            "bounces left with a 91 percent rebound",
            "bounces left with a 0 percent rebound",
            "collides with a blue sphere with a high rebound",
        ):
            with self.assertRaises(ValueError):
                parse("red sphere " + action)
        with self.assertRaises(ValueError):
            list(timeline(parse("red ball bounces left"), object()))

    def test_moving_lens(self):
        for camera in ("truck left", "pan right", "dolly in", "dolly out"):
            shots = [
                list(
                    timeline(
                        parse(
                            f"large red ball bounces left with a {level} rebound with a {camera} camera"
                        )
                    )
                )
                for level in ("low", "high")
            ]
            self.assertEqual([cam for cam, _ in shots[0]], [cam for cam, _ in shots[1]])


def decoded(path, channel):
    video = np.asarray(io.mimread(path))
    meta = json.loads(path.with_suffix(".json").read_text())
    assert len(video) == 32
    h, w = video.shape[1:3]
    points = []
    for frame, row in zip(video, meta["frames"], strict=True):
        rgb = frame.astype(np.int16)
        selected = rgb[..., channel] - np.delete(rgb, channel, axis=-1).max(-1) > 40
        yy, xx = np.where(selected)
        assert len(xx) > 75 and min(xx) > 0 and min(yy) > 0 and max(xx) < w - 1 and max(yy) < h - 1
        # Reverse the camera projection on the fixed z=0 plane. This estimates
        # the centre from a silhouette centroid, with a small perspective bias.
        cam = row["camera"]
        eye = np.array(cam["eye"])
        forward = np.array(cam["target"]) - eye
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, [0, 1, 0])
        right /= np.linalg.norm(right)
        up = np.cross(right, forward)
        scale = 2 * np.tan(np.deg2rad(cam["fov"]) / 2) / h
        direction = forward + scale * (
            (xx.mean() + 0.5 - w / 2) * right + (h / 2 - yy.mean() - 0.5) * up
        )
        points.append(eye - eye[2] / direction[2] * direction)
    points = np.asarray(points)
    fraction = meta["rebound"]["peak_fraction"]
    r = meta["frames"][0]["objects"][0]["radius"]
    drop = 2.8 - r
    first = math.ceil(16 * math.sqrt(2 * drop / 9.81))
    observed = (points[first:, 1].max() - r) / drop
    start = meta["frames"][0]["objects"][0]["center"][0]
    assert abs(points[0, 0] - start) < 0.04
    result = dict(
        target=fraction, observed=float(observed), endpoint_error=float(abs(points[-1, 0] + start))
    )
    assert abs(observed - fraction) < 0.025 and result["endpoint_error"] < 0.04, result
    return video, meta, result


def compare(args):
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    controller = load_controller(args.controller)
    args.out.mkdir(parents=True, exist_ok=False)
    stats = []
    with io.get_writer(args.out / "retakes.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (subject, side, extras, levels) in enumerate(
            [
                ("medium red rubber sphere", "right", "", ["low", "medium", "high"]),
                (
                    "small green ball",
                    "left",
                    " under light moving from right to left",
                    ["12 percent", "43 percent", "90 percent"],
                ),
                (
                    "large blue plastic ball",
                    "right",
                    " with a dolly in camera",
                    ["19 percent", "57 percent", "86 percent"],
                ),
            ]
        ):
            panels = []
            initial = None
            for j, level in enumerate(levels):
                prompt = f"a {subject} bounces {side} with a {level} rebound{extras}"
                versions = []
                for name, net in (("reference", None), ("learned", controller)):
                    path = args.out / f"{i}-{j}-{name}.mp4"
                    export(
                        model,
                        prompt,
                        path,
                        controller=net,
                        quality="studio",
                        response=response,
                        resolution=args.resolution,
                    )
                    frames, meta, row = decoded(path, i)
                    unchanged = (
                        [r["camera"] for r in meta["frames"]],
                        meta["frames"][0]["objects"],
                    )
                    if initial is None:
                        initial = unchanged
                    assert unchanged == initial
                    versions.append(frames)
                    stats.append(dict(prompt=prompt, method=name, **row))
                    print(i, j, name, row, flush=True)
                panels.append(np.concatenate(versions, axis=1))
            for frame in np.concatenate(panels, axis=2):
                writer.append_data(frame)
    (args.out / "metrics.json").write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--compare", action="store_true")
    for name in ("geometry", "response", "controller", "out"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--resolution", default="256x256")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    if args.compare:
        compare(args)
    else:
        if args.controller:
            Rebounds.controller = load_controller(args.controller)
        unittest.main(argv=[__file__])
