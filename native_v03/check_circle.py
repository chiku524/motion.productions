"""Evaluate studio circular rolls and independent rolling contact integration."""

import argparse
import json
import math
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from check_tracking import metrics
from direct import parse, timeline
from observe import estimate
from observer import load_observer
from reflector_guard import load_guard
from take import take


def advance(matrix, start, end, radius):
    # Rotate by length/r about vertical cross displacement for each short chord.
    dx, _, dz = end - start
    length = math.hypot(dx, dz)
    if not length:
        return matrix
    skew = np.array([[0, dx, 0], [-dx, 0, -dz], [0, dz, 0]]) / length
    phase = length / radius
    return (np.eye(3) + math.sin(phase) * skew + (1 - math.cos(phase)) * (skew @ skew)) @ matrix


def errors(prompt):
    plan = parse(prompt)
    balls = [cast[0] for _, cast in timeline(plan)]
    centers = np.array([o.center for o in balls])
    phases = np.unwrap(np.arctan2(centers[:, 0], centers[:, 2]))
    assert abs(abs(phases[-1]) - math.tau) < 1e-10
    radius = balls[0].radius
    distance = centers[0, 2]
    prev = centers[0]
    q = np.eye(3)
    differences = []
    for j, ball in enumerate(balls):
        if j:
            for a in np.linspace(phases[j - 1], phases[j], 129)[1:]:
                center = np.array([distance * math.sin(a), radius, distance * math.cos(a)])
                q = advance(q, prev, center, radius)
                prev = center
        angle = -ball.center[0] / radius
        c, s = math.cos(angle), math.sin(angle)
        straight = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        differences.append([np.linalg.norm(q - m) for m in (ball.orientation, straight, np.eye(3))])
    delta = np.array(differences)
    assert delta[:, 0].max() < 0.001
    return delta.mean(0).tolist()


@torch.inference_mode()
def run(weights, out, resolution, device):
    folder = out / resolution
    folder.mkdir(parents=True)
    observers = {
        name: load_observer(weights / name / "observer.pt", device)
        for name in ("observer-finishes", "observer-combined")
    }
    rows = []
    for shape in ("cube", "cylinder", "cone", "sphere"):
        for mode, direction, cue in (
            ("fixed", "clockwise", "orange"),
            ("tracking", "counterclockwise", "green"),
        ):
            prompt = f"A medium {cue} wooden sphere rolls {direction} around a large white metal {shape} with a {mode} camera"
            dst = folder / f"{shape}-{mode}"
            record = dict(prompt=prompt, orientation=errors(prompt))
            take(
                prompt,
                dst,
                weights=weights,
                device=device,
                resolution=resolution,
                buffers=True,
                object_reflections=True,
            )
            path = dst / "take.mp4"
            video = np.stack(io.mimread(path, memtest=False))
            with np.load(path.with_suffix(".npz")) as buffers:
                ids = buffers["instance_id"]
                depth = buffers["range_world"]
                assert np.array_equal(ids[0], ids[-1]) and np.array_equal(depth[0], depth[-1])
                assert not ids[:, [0, -1], :].any() and not ids[:, :, [0, -1]].any()
            truth = ids == 1
            assert truth[0].any() and truth[-1].any()
            guard = load_guard(path, truth.shape)
            for name, model in observers.items():
                raw = estimate(model, video, cue)
                record[name] = dict(rgb=metrics(raw, truth), assisted=metrics(raw & ~guard, truth))
            rows.append(record)
            if shape == "cylinder":
                io.imwrite(
                    dst / "review.png",
                    np.vstack(
                        [
                            np.hstack([video[j] for j in indices])
                            for indices in [(0, 6, 10), (15, 21, 26)]
                        ]
                    ),
                )
        (folder / "metrics.json").write_text(json.dumps(rows, indent=2))
        print(resolution, shape, len(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", required=True)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    run(**vars(p.parse_args()))
