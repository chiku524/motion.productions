"""Verify exact RGB, depth and instance equality before timing sequence reuse."""

import argparse
import json
from pathlib import Path
import statistics
import time
import torch
from appearance import load_response
from camera import render, render_sequence
from direct import parse, timeline
from learn import load_field

CASES = {
    "single": "a red sphere moves right",
    "opaque": "a red sphere passes behind a cyan cube",
    "double": "a small purple sphere passes behind a large magenta cube and a large yellow cone",
    "glass": "a red sphere passes behind a cyan glass cube",
    "moving": "a red ball passes behind a blue cylinder with a tracking camera",
}


@torch.inference_mode()
def benchmark(model, response, prompt, device):
    plan = parse(prompt)
    frames = list(timeline(plan))
    opts = dict(size=512, light=plan.light, response=response, fast=True, shadows=True)

    def uncached():
        for cam, objects in frames:
            yield render(model, cam, objects, **opts)

    def cached():
        return render_sequence(model, frames, **opts)

    for i, (ref, test) in enumerate(zip(uncached(), cached(), strict=True)):
        for a, b in zip(ref, test, strict=True):
            if not torch.equal(a, b):
                raise AssertionError((prompt, i, a.shape))

    def sync():
        if torch.device(device).type == "cuda":
            torch.cuda.synchronize(device)

    times = {"independent": [], "sequence": []}
    order = [("independent", uncached), ("sequence", cached)]
    for _ in range(4):
        for name, method in order:
            sync()
            start = time.perf_counter()
            for _frame in method():
                pass
            sync()
            times[name].append(1000 * (time.perf_counter() - start) / len(frames))
        order.reverse()
    return {k: statistics.median(v) for k, v in times.items()}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    report = {}
    for label, prompt in CASES.items():
        report[label] = benchmark(model, response, prompt, args.device)
        print(label, report[label], flush=True)
    args.out.write_text(json.dumps(report, indent=2))
