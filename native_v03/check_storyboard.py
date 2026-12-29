"""Compare draft planning and decoded take timelines at matching aspect ratios."""

import argparse
import json
from pathlib import Path

import torch
from storyboard import draft, recorded


def compare(weights, clip, device):
    captured = recorded(clip)
    planned = draft(
        captured["prompt"],
        captured["resolution"],
        weights,
        device,
        spin=captured.get("spin", False),
    )
    planned = json.loads(json.dumps(planned, allow_nan=False))
    assert planned["schedule"] == captured["schedule"]
    masks = agree = 0
    for x, y in zip(planned["frames"], captured["frames"], strict=True):
        if "studio_samples" in x:
            assert [round(n / 4) for n in x["studio_samples"]] == y["visible_pixels"]
        for key in ("camera", "light", "focus_distance"):
            assert x.get(key) == y.get(key)
        for a, b in zip(x["objects"], y["objects"], strict=True):
            assert {k: v for k, v in a.items() if v is not None} == b
        for a, b in zip(x["visible_pixels"], y["visible_pixels"], strict=True):
            masks += 1
            agree += bool(a) == bool(b)
    return dict(
        prompt=captured["prompt"],
        resolution=captured["resolution"],
        frames=len(planned["frames"]),
        refined_frames=[i for i, row in enumerate(planned["frames"], 1) if "studio_samples" in row],
        subject_frames=masks,
        visibility_matches=agree,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    rows = []
    for res in ("256x256", "512x288", "832x480"):
        for group, i in (
            ("camera-clock", 0),
            ("camera-clock", 3),
            ("camera-clock", 4),
            ("light-clock", 3),
            ("focus-clock", 2),
        ):
            row = compare(args.root, args.root / group / res / f"{i}-1/take.mp4", args.device)
            print(res, group, i, row["visibility_matches"], row["subject_frames"], flush=True)
            rows.append(row)
    with args.out.open("x") as f:
        json.dump(rows, f, indent=2)
