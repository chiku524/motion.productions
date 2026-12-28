"""Matched renders for semantic direction. Run independently of the live registries."""

import argparse
import json
from pathlib import Path
import random

import imageio.v2 as io
import numpy as np
import torch

from appearance import load_response
from direct import export
from learn import load_field
from looks import LOOKS, apply_grade


def shots(seed):
    rng = random.Random(seed)
    actions = [
        "ball bounces right with a high rebound",
        "sphere passes behind a cyan cube",
        "cylinder stands still with an arc camera",
        "cone moves right with a smooth stop",
        "cube moves left with a tracking camera",
        "ball collides with a green sphere",
    ]
    rng.shuffle(actions)
    for mood, action in zip(LOOKS["defaults"], actions, strict=True):
        colour = rng.choice(["red", "plum", "coral", "orange", "blue", "yellow"])
        material = rng.choice(["plastic", "rubber", "metal"])
        yield f"a {colour} {material} {action}", mood


def load(path):
    return np.asarray(io.mimread(path)), json.loads(path.with_suffix(".json").read_text())


def darkness(video):
    return float((video.max(-1) < 5).mean())


def run(args):
    field = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    rng = shots(args.seed)
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    with io.get_writer(args.out / "grades.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (base, mood) in enumerate(rng):
            grade = LOOKS["defaults"][mood]
            article = "an" if mood[0] in "aeiou" else "a"
            prompt = base + f" in {article} {mood} mood"
            paths = [args.out / f"{i}-{name}.mp4" for name in ("neutral", "mood", "override")]
            for path, text in zip(
                paths, [base, prompt, prompt + " with neutral grading"], strict=True
            ):
                export(
                    field,
                    text,
                    path,
                    quality="studio",
                    response=response,
                    resolution=args.resolution,
                )
            a, neutral = load(paths[0])
            b, styled = load(paths[1])
            assert paths[0].read_bytes() == paths[2].read_bytes()
            assert neutral["frames"] == styled["frames"] and styled["look"]["preset"] == grade
            assert neutral.get("discoveries") == styled.get("discoveries")
            full = (
                apply_grade(torch.tensor(a).float() / 255, grade, strength=1)
                .mul(255)
                .round()
                .byte()
                .numpy()
            )
            delta = float(np.abs(a.astype(float) - b).mean())
            assert len(a) == len(b) == 32 and delta > 0.5 and darkness(b) < 0.02, (
                prompt,
                delta,
                darkness(b),
            )
            row = dict(
                prompt=prompt,
                preset=grade,
                rgb_change=delta,
                black_fraction=darkness(b),
                full_black_fraction=darkness(full),
            )
            for frame in np.concatenate([a, full, b], axis=2):
                writer.append_data(frame)
            rows.append(row)
            print(row, flush=True)
    (args.out / "results.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--seed", type=int, default=69100)
    p.add_argument("--resolution", default="256x256")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    run(p.parse_args())
