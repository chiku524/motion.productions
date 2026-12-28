"""Evaluate draft visibility on saved check_returns.py occlusion takes."""

import argparse
import json
from pathlib import Path

import torch
from camera import render
from check_returns import PROMPTS
from direct import RESOLUTIONS, parse, timeline
from storyboard import visibility
from take import MODELS


@torch.inference_mode()
def run(root, source, device):
    file, loader = MODELS["geometry"]
    field = loader(root / file, device)
    results = {}
    for res, (w, h) in RESOLUTIONS.items():
        count = refined = 0
        corrections = []
        misses = []
        size = (round(180 * w / h), 180)
        for i, prompt in enumerate(PROMPTS):
            meta = json.loads((source / res / str(i) / "take.json").read_text())
            assert meta["prompt"] == prompt and meta.get("resolution", "256x256") == res
            plan = parse(prompt)
            shots = timeline(plan, aspect=w / h)
            for j, ((cam, cast), frame) in enumerate(zip(shots, meta["frames"], strict=True), 1):
                _, ids, _ = render(field, cam, cast, size, plan.light_at(j - 1), fast=True)
                pixels, samples = visibility(field, cam, cast, ids, res)
                original = torch.bincount(ids.flatten(), minlength=len(cast) + 1)[1:].tolist()
                if samples is not None:
                    refined += 1
                    assert [round(v / 4) for v in samples] == frame["visible_pixels"]
                for k, (a, b, target) in enumerate(
                    zip(original, pixels, frame["visible_pixels"], strict=True), 1
                ):
                    count += 1
                    event = dict(shot=i, frame=j, subject=k, draft=a, studio=target)
                    if bool(b) != bool(target):
                        misses.append(event)
                    elif bool(a) != bool(target):
                        corrections.append(event)
        results[res] = dict(
            subject_frames=count, refined_frames=refined, corrections=corrections, misses=misses
        )
        print(res, count, refined, len(corrections), len(misses), flush=True)
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    if args.out.exists():
        raise FileExistsError(args.out)
    results = run(args.root, args.source, args.device)
    with args.out.open("x") as f:
        json.dump(results, f, indent=2)
