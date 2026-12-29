"""Verify a trusted, extracted native kit and optionally replay its CPU tests."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = ROOT / "output" / "native-v03"


def verify(root, *, quiet=False):
    manifest = root / "SHA256SUMS"
    if not manifest.is_file():
        raise ValueError("Run the verifier from an extracted research kit")
    entries = set()
    for line in manifest.read_text(encoding="utf8").splitlines():
        expected, name = line.split("  ", 1)
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()) or name in entries:
            raise ValueError(f"Invalid manifest entry {name}")
        entries.add(name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {name}")
    if (
        not {
            "REVISION.txt",
            "native_v03/direct.py",
            "native_v03/controls.json",
            "output/native-v03/edges2/geometry.pt",
        }
        <= entries
    ):
        raise ValueError("Missing required entries")
    if not quiet:
        print(
            len(entries),
            "verified files for",
            (root / "REVISION.txt").read_text().strip(),
            flush=True,
        )
    return entries


def cpu_checks():
    geometry = WEIGHTS / "edges2/geometry.pt"
    cases = [
        ("native_v01/check.py", "native_v01/native-v01.pt"),
        ("native_v02/check.py", "native_v02/native-v02.pt"),
        ("native_v03/check_geometry.py",),
        ("native_v03/check_motion.py",),
        ("native_v03/check_camera.py", geometry),
        ("native_v03/check_surface.py", geometry),
        ("native_v03/check_studio.py", geometry),
        ("native_v03/check_response.py", geometry, WEIGHTS / "appearance/response.pt"),
        ("native_v03/check_response.py", geometry, WEIGHTS / "relight-632-components/response.pt"),
        ("native_v03/check_response.py", geometry, WEIGHTS / "compact-634/response.pt"),
        ("native_v03/check_response.py", geometry, WEIGHTS / "compact-635/response.pt"),
        ("native_v03/check_direct.py",),
        ("native_v03/check_review.py",),
        ("native_v03/check_composition.py",),
        ("native_v03/check_grain.py", WEIGHTS / "wood-uniform/texture.pt"),
        (
            "native_v03/check_reflection.py",
            WEIGHTS / "frost-informed/reflection.pt",
            WEIGHTS / "maps-sky-long/reflection.pt",
        ),
        ("native_v03/check_rebound.py", "--controller", WEIGHTS / "rebound-timing/controller.pt"),
        ("native_v03/test_visibility.py",),
        ("native_v03/test_shapes.py",),
        ("native_v03/test_returns.py",),
        ("native_v03/test_pause.py",),
        ("native_v03/test_camera_timing.py",),
        ("native_v03/check_examples.py",),
        ("native_v03/test_motion_vectors.py",),
    ]
    for case in cases:
        print(case[0], flush=True)
        result = subprocess.run(
            [sys.executable, *case],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        print(result.stdout, flush=True)
        result.check_returncode()


def replay(out):
    import imageio.v2 as io
    import numpy as np
    import torch
    from take import take
    from storyboard import draft, recorded, save
    from observe import inspect

    torch.set_num_threads(4)
    clip = out / "take.mp4"
    prompt = (
        "A red ball bounces right with a low rebound under light moving from left to right "
        "then cut to a tracking camera at frame 12 then cut to a fixed camera at frame 24 in a dreamy mood."
    )
    report = take(prompt, out, device="cpu", buffers=True)
    if set(report["models"]) != {"geometry", "response", "controller"}:
        raise ValueError("Unexpected model selection for rebound")
    metadata = json.loads(clip.with_suffix(".json").read_text())
    preview = draft(prompt, "256x256")
    replayed = recorded(clip)
    for a, b in zip(preview["frames"], replayed["frames"], strict=True):
        if (
            json.loads(json.dumps(a["camera"])) != b["camera"]
            or list(a["objects"][0]["center"]) != b["objects"][0]["center"]
        ):
            raise ValueError("Draft does not match the recorded camera or subject")
    save(replayed, out / "timeline.html")
    cases = json.loads((WEIGHTS / "showcase-final/256x256/metrics.json").read_text())
    crossing = next(row for row in cases if row["name"] == "Crossing")
    frames = draft(crossing["prompt"], "256x256")["frames"]
    if frames[24]["visible_pixels"][0] or not frames[25]["visible_pixels"][0]:
        raise ValueError("Lost the subject returning from behind the cube on frame 26")
    if metadata["look"]["preset"] != "golden_hour" or metadata["camera_schedule"] != [
        {"first_frame": 1, "camera": "fixed"},
        {"first_frame": 12, "camera": "tracking"},
        {"first_frame": 24, "camera": "fixed"},
    ]:
        raise ValueError("Incorrect grade or camera schedule")
    frames = np.asarray(io.mimread(clip))
    if frames.shape != (32, 256, 256, 3) or np.array_equal(frames[0], frames[-1]):
        raise ValueError("Expected 32 animated RGB frames")
    with np.load(clip.with_suffix(".npz"), allow_pickle=False) as data:
        ids = data["instance_id"]
        depth = data["range_world"]
        if (
            ids.shape != frames.shape[:3]
            or depth.shape != ids.shape
            or not (ids == 1).any((1, 2)).all()
            or not np.isfinite(depth[ids == 1]).all()
        ):
            raise ValueError("Invalid subject or depth buffers")
    inspect(WEIGHTS / "observer-chroma/observer.pt", clip, "red", out / "review", "cpu")
    rows = json.loads((out / "review/visibility.json").read_text())["frames"]
    if len(rows) != 32 or not all(row["visible"] for row in rows):
        raise ValueError("The red sphere was lost during a camera change")
    for cue in ("cyan", "teal"):
        destination = out / cue
        inspect(
            WEIGHTS / "observer-sphere-plus/observer.pt",
            WEIGHTS / "palette-final/256x256-1.mp4",
            cue,
            destination,
            "cpu",
            tracking_pass=True,
            verifier=WEIGHTS / "observer-hard-pilot/observer.pt",
        )
        report = json.loads((destination / "visibility.json").read_text())
        if report["verification"]["selected"] != "cyan" or any(
            row["visible"] for row in report["frames"]
        ) != (cue == "cyan"):
            raise ValueError("Failed to distinguish a cyan sphere from a teal cylinder")
    print("CPU replay passed", clip, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--replay", type=Path, help="New directory for an end-to-end CPU render")
    p.add_argument("--tests", action="store_true", help="Run the packaged CPU regression suites")
    args = p.parse_args()
    verify(ROOT)
    if args.tests:
        cpu_checks()
    if args.replay:
        replay(args.replay)
