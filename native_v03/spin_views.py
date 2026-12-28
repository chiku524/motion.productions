"""Held-out encoded tracking shots and controls for the angle measurement."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
from direct import export, RESOLUTIONS
from grain import load_texture
from learn import load_field
from spin import measure

CASES = [
    ("small blue wooden ball quickly rolls right with a smooth start", 0.25, "clockwise"),
    (
        "medium orange wooden ball slowly rolls left under light from the centre",
        0.42,
        "counterclockwise",
    ),
    ("large teal wooden ball rolls from centre to right with a smooth stop", 0.66, "clockwise"),
    (
        "small magenta wooden ball rolls left under light moving from right to left",
        0.25,
        "counterclockwise",
    ),
    (
        "medium yellow wooden ball moves left under light moving from left to right",
        0.42,
        "stationary texture",
    ),
    ("large green wooden ball moves right", 0.66, "stationary texture"),
    ("large purple rubber sphere rolls right", 0.66, "unknown"),
    ("small cyan glass ball moves left", 0.25, "unknown"),
    ("medium orange wooden cube moves right", 0.42, "unknown"),
]


def evaluate(path, model, texture, device):
    path.mkdir(parents=True)
    report = []
    for resolution in RESOLUTIONS:
        for j, (case, r, expected) in enumerate(CASES):
            clip = path / f"{resolution}-{j}.mp4"
            export(
                model,
                case + " with a tracking camera",
                clip,
                resolution=resolution,
                quality="studio",
                texture=texture if "wooden" in case else None,
            )
            video = np.stack(io.mimread(clip, memtest=False))
            result = measure(video, r, device)
            wrong = measure(video, 0.42 if r != 0.42 else 0.66, device)
            row = dict(
                file=clip.name,
                expected=expected,
                motion=result["motion"],
                confidence=result["min_correlation"],
                wrong_size=wrong["motion"],
            )
            if expected != "unknown" and result["motion"] != "unknown":
                frames = json.loads(clip.with_suffix(".json").read_text())["frames"]
                angles = np.array([f["objects"][0].get("roll", 0) for f in frames])
                error = np.rad2deg(np.unwrap(angles) - np.unwrap(result["radians"]))
                # Allow either representation of the initial zero angle.
                error = np.abs(error - 360 * np.round(error[0] / 360))
                row.update(
                    mean=error.mean(),
                    maximum=error.max(),
                    travel_error=abs(result["implied_travel"] + r * angles[-1]),
                )
            report.append(row)
            print(row, flush=True)
        (path / "results.json").write_text(json.dumps(report, indent=2))
    for row in report:
        if row["motion"] != row["expected"] or row["wrong_size"] != "unknown":
            raise AssertionError(row)
        if row.get("maximum", 0) > 2 or row.get("travel_error", 0) > 0.01:
            raise AssertionError(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("texture", type=Path)
    parser.add_argument("path", type=Path)
    parser.add_argument("--device", default="cuda")
    args = parser.parse_args()
    evaluate(
        args.path,
        load_field(args.geometry, args.device),
        load_texture(args.texture, args.device),
        args.device,
    )
