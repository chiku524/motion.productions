"""Prepare an offline matched-shot review or decode a completed score sheet."""

import argparse
import base64
from io import BytesIO
import json
import math
from pathlib import Path
import random
import secrets
from statistics import mean

import imageio.v2 as io
import numpy as np
from PIL import Image

RUBRIC = ("Prompt fidelity", "Physical motion", "Appearance")


def arrange(rows, rng):
    if not rows or len(rows[0]["candidates"]) != 2:
        raise ValueError("Expected two candidates per brief")
    names = sorted(rows[0]["candidates"])
    swaps = [i % 2 for i in range(len(rows))]
    rows = list(rows)
    rng.shuffle(rows)
    rng.shuffle(swaps)
    for row, swap in zip(rows, swaps, strict=True):
        if sorted(row["candidates"]) != names:
            raise ValueError("Candidates must match across briefs")
        for item in row["candidates"].values():
            costs = item["attempt_seconds"]
            if not costs or any(
                type(t) not in (int, float) or not math.isfinite(t) or t <= 0 for t in costs
            ):
                raise ValueError("Supply measured seconds for every attempt")
        yield dict(row, order=names[::-1] if swap else names)


def encode(frame):
    # Preserve every decoded RGB sample, even when candidates differ by one level.
    stream = BytesIO()
    Image.fromarray(frame).save(stream, "WEBP", lossless=True, method=1)
    if not np.array_equal(frame, np.asarray(Image.open(stream))):
        raise ValueError("Review frame changed")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def build(source, out):
    data = json.loads(source.read_text(encoding="utf8"))
    key = secrets.token_hex(12)
    rows = list(arrange(data["rows"], random.SystemRandom()))
    public = []
    for row in rows:
        a, b = [source.parent / row["candidates"][k]["file"] for k in row["order"]]
        frames = []
        with io.get_reader(a) as left, io.get_reader(b) as right:
            if any(reader.get_meta_data()["fps"] != 16 for reader in (left, right)):
                raise ValueError("Expected 16 fps")
            for x, y in zip(left, right, strict=True):
                if x.shape != y.shape or f"{x.shape[1]}x{x.shape[0]}" != data["resolution"]:
                    raise ValueError("Mismatched picture dimensions")
                frames.append(encode(np.hstack([x, y])))
        if len(frames) != 32:
            raise ValueError("Expected 32 frames")
        public.append(dict(prompt=row["prompt"], frames=frames))
    out.mkdir(parents=True)
    data.update(id=key, rows=rows)
    (out / "private.json").write_text(json.dumps(data, indent=2))
    payload = json.dumps(dict(id=key, shots=public, rubric=RUBRIC)).replace("<", "\\u003c")
    template = Path(__file__).with_name("review.html").read_text(encoding="utf8")
    (out / "review.html").write_text(template.replace("/*DATA*/null", payload), encoding="utf8")


def score(key, sheet):
    if sheet["id"] != key["id"] or len(sheet["scores"]) != len(key["rows"]):
        raise ValueError("Score sheet does not match this review")
    results = {}
    for row, scores in zip(key["rows"], sheet["scores"], strict=True):
        for name, values in zip(row["order"], scores, strict=True):
            if len(values) != len(RUBRIC) or any(
                type(v) is not int or not 1 <= v <= 5 for v in values
            ):
                raise ValueError("Rate each dimension from 1 to 5")
            times = row["candidates"][name]["attempt_seconds"]
            results.setdefault(name, []).append(
                dict(
                    prompt=row["prompt"],
                    scores=dict(zip(RUBRIC, values, strict=True)),
                    seconds=sum(times),
                    retries=len(times) - 1,
                )
            )
    return {
        k: dict(
            means={label: mean(r["scores"][label] for r in rows) for label in RUBRIC},
            seconds_per_clip=mean(r["seconds"] for r in rows),
            retries=sum(r["retries"] for r in rows),
            shots=rows,
        )
        for k, rows in results.items()
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("build")
    prep.add_argument("source", type=Path)
    prep.add_argument("out", type=Path)
    summary = commands.add_parser("score")
    summary.add_argument("key", type=Path)
    summary.add_argument("sheet", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        build(args.source, args.out)
    else:
        print(
            json.dumps(
                score(json.loads(args.key.read_text()), json.loads(args.sheet.read_text())),
                indent=2,
            )
        )
