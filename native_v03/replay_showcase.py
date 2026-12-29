"""Measure time, GPU allocation and repeatability of the eight native briefs."""

import argparse
import hashlib
import json
from pathlib import Path
import time

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS
from showcase import SCENES
from take import take


def fingerprint(folder):
    """Hash decoded pixels independently of the container and NPZ compression."""
    rgb = hashlib.sha256()
    with io.get_reader(folder / "take.mp4") as reader:
        for frame in reader:
            rgb.update(frame.tobytes())
    with np.load(folder / "take.npz") as data:
        return dict(
            rgb=rgb.hexdigest(),
            **{
                k: hashlib.sha256(data[k].tobytes()).hexdigest()
                for k in ("instance_id", "range_world")
            },
        )


def compare_profile(out, baseline):
    """Check all replay files against the distributed per-scene fingerprints."""
    sizes = json.loads(baseline.read_text(encoding="utf8"))["sizes"]
    differences = []
    for size in RESOLUTIONS:
        saved = {r["name"]: r for r in sizes[size]}
        for i, (name, prompt, _) in enumerate(SCENES):
            folder = out / size / str(i)
            verified = json.loads((folder / "verified.json").read_text(encoding="utf8"))
            if verified["prompt"] != prompt or verified["models"] != saved[name]["models"]:
                raise ValueError(f"Different prompt or weights for {size} {name}")
            for k, v in fingerprint(folder).items():
                if v != saved[name]["hashes"][k]:
                    differences.append((size, name, k))
    if differences:
        raise ValueError(f"Replay differs at {differences}")
    print(
        "Matched decoded RGB, instance IDs and ranges for", len(SCENES) * len(RESOLUTIONS), "takes"
    )


def measure(root, out, reference, device):
    gpu = torch.device(device).type == "cuda"
    result = dict(
        device=torch.cuda.get_device_name(device) if gpu else device,
        torch=str(torch.__version__),
        cuda=torch.version.cuda if gpu else None,
        sizes={},
    )
    out.mkdir(parents=True)
    for size in RESOLUTIONS:
        rows = []
        # Rotate the first brief so the same scene does not always run first.
        for k in range(len(SCENES)):
            i = (k + 2 * len(result["sizes"])) % len(SCENES)
            name, prompt, options = SCENES[i]
            dest = out / size / str(i)
            if gpu:
                torch.cuda.synchronize(device)
                torch.cuda.reset_peak_memory_stats(device)
            start = time.perf_counter()
            report = take(
                prompt, dest, weights=root, device=device, buffers=True, resolution=size, **options
            )
            if gpu:
                torch.cuda.synchronize(device)
            seconds = time.perf_counter() - start
            row = dict(
                name=name,
                seconds=seconds,
                peak_bytes=torch.cuda.max_memory_allocated(device) if gpu else None,
                hashes=fingerprint(dest),
                models=report["models"],
            )
            if reference:
                original = reference / size / str(i)
                old = json.loads((original / "verified.json").read_text(encoding="utf8"))
                if old["prompt"] != prompt or old["models"] != report["models"]:
                    raise ValueError("Use matched prompts and checkpoint hashes")
                previous = fingerprint(original)
                row["matched"] = {k: previous[k] == v for k, v in row["hashes"].items()}
            rows.append(row)
            print(
                size,
                name,
                round(seconds, 2),
                round((row["peak_bytes"] or 0) / 2**20, 1),
                [k for k, v in row.get("matched", {}).items() if not v],
                flush=True,
            )
        result["sizes"][size] = rows
        (out / size / "profile.json").write_text(json.dumps(rows, indent=2))
    (out / "summary.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--reference", type=Path, help="Complete previous showcase run, including raw takes"
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Compare existing takes with the bundled profile without rendering",
    )
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    if args.check:
        compare_profile(args.out, args.root / "replay-profile/summary.json")
    else:
        measure(args.root, args.out, args.reference, args.device)
