#!/usr/bin/env python3
"""
Re-grade finished photoreal clips at several palette-fidelity settings, no GPU needed.

For every <candidate>_raw.mp4 next to a guide.mp4 under the given folder, writes
fidelity_<candidate>.mp4: guide | f=0 (realism) | f=0.5 | f=1 (exact registry colours), side by side.

  python scripts/photoreal_regrade.py output/photoreal_bakeoff_nopal
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from scripts.photoreal_bakeoff import AUTO, read_video, write_video
    from src.photoreal.model_render import color_match, mean_lab_distance
    from src.photoreal.scene_control import grade_scene
    from src.photoreal.motion import steady_exposure

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--levels", default="0,0.5,1")
    ap.add_argument("--fps", type=float, default=16)
    args = ap.parse_args()
    levels = [float(x) for x in args.levels.split(",")]
    for raw_path in sorted(args.folder.rglob("*_raw.mp4")):
        guide_path = raw_path.parent / "guide.mp4"
        if not guide_path.exists():
            continue
        raw = read_video(raw_path)
        guide = read_video(guide_path)
        n = min(len(raw), len(guide))
        panels = [guide[:n]]
        scores = []
        name = raw_path.name[: -len("_raw.mp4")]
        plan = json.loads((raw_path.parent / "plan.json").read_text("utf-8")) if name == AUTO else None
        for f in levels:
            if plan:
                g = grade_scene(raw[:n], guide[:n], plan["exposure"], strength=plan.get("match"), fidelity=f,
                                balance_night=plan.get("balance_night", False))
                if f == 0 and plan.get("framing", {}).get("steady_exposure"):
                    g = steady_exposure(g)
            else:
                g = color_match(raw[:n], guide[:n], fidelity=f)
            panels.append(g)
            scores.append(f"f={f:g}: {mean_lab_distance(g, guide[:n]):.1f}")
        out = raw_path.parent / f"fidelity_{name}.mp4"
        write_video(out, np.concatenate(panels, axis=2), args.fps)
        print(f"{out}  palette drift {', '.join(scores)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
