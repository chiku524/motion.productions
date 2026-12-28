#!/usr/bin/env python3
"""
Photoreal route A bake-off: procedural guide -> open-weight video model -> registry colour match.

For each prompt it renders a procedural guide clip (CPU), then each candidate model (GPU), and writes
  <out>/<NN>_<slug>/guide.mp4, <candidate>.mp4, compare_<candidate>.mp4 (guide | model side by side)
  <out>/results.json, <out>/results.md (timing, peak VRAM, palette drift per clip)
Runs resume: finished clips are skipped, so it can be stopped and restarted.

Examples:
  python scripts/photoreal_bakeoff.py --limit 2  # automatic base model with selective depth
  python scripts/photoreal_bakeoff.py --check
  python scripts/photoreal_bakeoff.py --candidates vace13_t2v,vace13_layout,wan13_v2v --limit 20
  python scripts/photoreal_bakeoff.py --candidates vace14_layout --limit 4
See docs/PHOTOREAL_BAKEOFF.md.
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROMPTS = ROOT / "config" / "photoreal_bakeoff_prompts.txt"
AUTO = "vace13_auto"


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:40]


def load_prompts(path: Path) -> list[str]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def read_video(path: Path) -> np.ndarray:
    import imageio.v3 as iio

    return np.asarray(iio.imread(path, index=None))


def write_video(path: Path, frames: np.ndarray, fps: float) -> None:
    import imageio.v2 as imageio

    w = imageio.get_writer(str(path), fps=fps, codec="libx264", quality=8, macro_block_size=1, pixelformat="yuv420p",
                           ffmpeg_params=["-movflags", "+faststart"])
    for f in frames:
        w.append_data(f)
    w.close()


def render_guide(prompt: str, path: Path, *, width: int, height: int, fps: int, seconds: float, seed: int):
    from src.config import load_config
    from src.procedural import ProceduralVideoGenerator

    cfg = load_config()
    cfg.setdefault("output", {}).update({"width": width, "height": height, "fps": fps, "quality": None})
    cfg["render"] = {"engine": "enhanced", "upgrade_resolution": False}
    gen = ProceduralVideoGenerator(width=width, height=height, fps=fps, config=cfg)
    gen.generate_clip(prompt, path, seconds, seed=seed, config=cfg)
    return gen._last_spec


def check_env(args) -> int:
    print(f"python {platform.python_version()} on {platform.system()}")
    free_gb = shutil.disk_usage(args.cache_dir or Path.home()).free / 1e9
    print(f"free disk at model cache: {free_gb:.0f} GB")
    try:
        import torch

        print(f"torch {torch.__version__}, cuda build {torch.version.cuda}")
        if not torch.cuda.is_available():
            print("CUDA NOT AVAILABLE: install the cu128 torch build (see docs/PHOTOREAL_BAKEOFF.md)")
            return 1
        p = torch.cuda.get_device_properties(0)
        print(f"gpu {p.name}, {p.total_memory / 1e9:.1f} GB, sm_{p.major}{p.minor}")
        x = torch.randn(256, 256, device="cuda", dtype=torch.bfloat16)
        torch.cuda.synchronize()
        print("cuda matmul ok:", float((x @ x).float().abs().mean()) > 0)
    except Exception as e:  # noqa: BLE001
        print("torch check failed:", e)
        return 1
    try:
        import diffusers

        print(f"diffusers {diffusers.__version__}")
        from diffusers import WanVACEPipeline, WanVideoToVideoPipeline  # noqa: F401
    except Exception as e:  # noqa: BLE001
        print("diffusers check failed:", e)
        return 1
    return 0


def write_report(out: Path, results: list[dict]) -> None:
    (out / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    by: dict[str, list[dict]] = {}
    for r in results:
        if r.get("status") == "ok":
            by.setdefault(r["candidate"], []).append(r)
    lines = [
        "# Photoreal bake-off results", "",
        "| Candidate | Clips | Avg render (s) | Render s per video s | Peak VRAM (GB) | Palette drift before / after match |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, rs in sorted(by.items()):
        avg = sum(r["render_seconds"] for r in rs) / len(rs)
        per = sum(r["render_seconds"] / r["video_seconds"] for r in rs) / len(rs)
        vram = max(r["peak_vram_gb"] for r in rs)
        d0 = sum(r["palette_drift_raw"] for r in rs) / len(rs)
        d1 = sum(r["palette_drift_matched"] for r in rs) / len(rs)
        lines.append(
            f"| {name} | {len(rs)} | {avg:.0f} | {per:.0f} | {vram:.1f} | {d0:.1f} / {d1:.1f} |"
        )
    review = [r for r in results if r.get("quality_status") == "review"]
    if review:
        lines += ["", "## Needs review", ""] + [
            f"- {r['clip']} - {', '.join(r['flags'])}" for r in review
        ]
    failed = [r for r in results if r.get("status") != "ok"]
    if failed:
        lines += ["", "## Failures", ""] + [
            f"- {r['candidate']} / {r['clip']}: {r.get('error')}" for r in failed
        ]
    lines += [
        "",
        "Palette drift = distance between clip-average Lab colours of guide and output (lower keeps the registry palette).",
    ]
    (out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_auto(runner, candidate, plan, decision, guide, control, directory, args, progress):
    """Compare bounded attempts, preserving the earlier clip on a tie."""
    from src.photoreal.quality import assess, load_detector, retry_prompt, selection_key
    from src.photoreal.verification import load_scene_checker
    from src.photoreal.scene_control import grade_scene
    from src.photoreal.motion import frame_video, source_width, steady_exposure

    detector = None
    checker = None
    mode = getattr(args, "scene_check", "auto")
    check_profile = plan.motion == "follow" and plan.action == "walk" and plan.direction
    if (plan.environment or check_profile) and mode != "off":
        checker = load_scene_checker(mode == "required")
    decision.update(
        balance_night=plan.balance_night, environment=plan.environment, action=plan.action, direction=plan.direction
    )
    if plan.subject and args.subject_check != "off":
        detector = load_detector(
            args.subject_check == "required", detailed=plan.exact_count or plan.exposure == "night"
        )
    attempts = []
    total, peak = 0.0, 0.0
    best = None
    initial = runner.cand

    def generate(seed, prompt, exclusions, depth, frames, steps, preview):
        nonlocal total, peak
        runner.cand = initial if depth else candidate
        width = source_width(args.width, plan.motion)
        raw, stats = runner.render(
            prompt,
            control if depth else guide,
            width=width,
            height=args.height,
            num_frames=frames,
            steps=steps,
            seed=seed,
            exclusions=exclusions,
            progress=progress,
        )
        if raw.shape != (frames, args.height, width, 3):
            raise ValueError(f"Unexpected render dimensions {raw.shape}")
        raw, framing = frame_video(raw, args.width, plan, detector)
        total += stats["render_seconds"]
        peak = max(peak, stats["peak_vram_gb"])
        matched = grade_scene(
            raw,
            guide[:frames],
            plan.exposure,
            strength=args.match,
            fidelity=args.fidelity,
            balance_night=plan.balance_night,
        )
        if plan.motion and args.fidelity == 0 and (args.match is None or args.match > 0):
            adjusted = steady_exposure(matched, plan.structure_prompt)
            framing["steady_exposure"] = adjusted is not matched
            matched = adjusted
        quality = assess(matched, plan, detector, checker)
        record = dict(
            decision,
            seed=seed,
            prompt=prompt,
            exclusions=exclusions,
            frames=frames,
            steps=steps,
            mode=runner.cand.mode,
            depth_scale=depth,
            preview=preview,
            framing=framing,
            quality=quality,
            **stats,
        )
        if not depth and decision["depth_scale"]:
            record["reason"] = "text-only retry"
        attempts.append(record)
        print(f" seed {seed}, flags {quality['flags']}", flush=True)
        return quality["penalty"], record, raw, matched

    seed = args.seed
    if args.preview_seeds > 1:
        scores = []
        for offset in range(args.preview_seeds):
            trial = generate(
                args.seed + offset,
                plan.prompt,
                plan.exclusions,
                decision["depth_scale"],
                min(17, decision["frames"]),
                min(12, args.steps),
                True,
            )
            scores.append((selection_key(trial[1]["quality"]), args.seed + offset))
        seed = min(scores)[1]
    for index in range(args.retries + 1):
        if not index:
            prompt, exclusions = plan.prompt, plan.exclusions
            depth = decision["depth_scale"]
        else:
            prompt, exclusions = retry_prompt(plan, best[1]["quality"]["flags"])
            depth = 0.0
            seed = args.seed + args.preview_seeds + index - 1
        try:
            trial = generate(seed, prompt, exclusions, depth, decision["frames"], args.steps, False)
        except Exception as exc:
            if best is None:
                raise
            attempts.append(dict(seed=seed, error=str(exc)[:500]))
            print(f"Retry failed, retaining previous render: {exc}")
            break
        if args.retries and (index or trial[0]):
            write_video(directory / f"attempt_{index}.mp4", trial[3], args.fps)
        if best is None or selection_key(trial[1]["quality"]) < selection_key(best[1]["quality"]):
            best = trial
        if best[0] == 0:
            break
    penalty, selected, raw, matched = best
    runner.cand = initial if selected["depth_scale"] else candidate
    report = dict(
        selected,
        requested_seed=args.seed,
        selection_policy="playability, confirmed action, penalty, earliest",
        attempts=attempts,
        quality_status="review" if penalty or selected["quality"]["flags"] else "passed",
    )
    (directory / "plan.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return (
        raw,
        matched,
        dict(
            render_seconds=round(total, 2),
            peak_vram_gb=peak,
            quality_status=report["quality_status"],
            flags=selected["quality"]["flags"],
            selected_seed=selected["seed"],
            attempts=len(attempts),
        ),
    )


def main() -> int:
    from src.photoreal.scene_control import plan_scene
    from src.photoreal.structure_guide import render_structure_guide
    from src.photoreal.model_render import (
        CANDIDATES, build_model_prompt, color_match, guide_to_layout, mean_lab_distance,
        palette_words_for_fidelity, snap_num_frames,
    )

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--candidates", default=AUTO,
                    help="comma list from: " + ", ".join([AUTO, *CANDIDATES]))
    ap.add_argument("--prompts", type=Path, default=DEFAULT_PROMPTS)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--out", type=Path, help="fresh folder per experiment, reusable to resume")
    ap.add_argument("--width", type=int, default=832)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--fps", type=int, default=16)
    ap.add_argument("--frames", type=int, default=81, help="model frames (4k+1); 81 at 16 fps = 5 s")
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--cond-scale", type=float, default=None,
                    help="override VACE conditioning scale for layout/depth candidates")
    ap.add_argument("--no-motion-control", action="store_true",
                    help="disable automatic shot staging, overscan, framing and temporal correction")
    ap.add_argument("--vehicle-path", action=argparse.BooleanOptionalAction, default=True,
                    help="use dedicated depth conditioning for a single crossing taxi")
    ap.add_argument("--no-subject", action="store_true",
                    help="structure guide controls environment + camera only; subject comes from the prompt")
    ap.add_argument("--no-palette-words", action="store_true",
                    help="(default now) leave registry colour words out of the model prompt")
    ap.add_argument("--palette-words", action="store_true",
                    help="put registry colour words in the model prompt (stage 1-2 behaviour)")
    ap.add_argument("--lora", default=None, help="LoRA .safetensors (DiffSynth or diffusers format) to load")
    ap.add_argument("--lora-scale", type=float, default=1.0)
    ap.add_argument("--fidelity", type=float, default=0.0,
                    help="palette fidelity 0 (realism) .. 1 (exact registry colours)")
    ap.add_argument("--match", type=float, default=None, help="legacy colour-match strength override")
    ap.add_argument("--cache-dir", default=None, help="Hugging Face cache dir (default: HF_HOME)")
    ap.add_argument("--guides-only", action="store_true", help="render procedural guides and prompts, no GPU")
    ap.add_argument("--check", action="store_true", help="check torch/CUDA/diffusers and exit")
    ap.add_argument(
        "--retries", type=int, choices=range(4), default=1, help="automatic full rerenders per clip"
    )
    ap.add_argument(
        "--preview-seeds",
        type=int,
        choices=range(1, 5),
        default=1,
        help="2-4 short seed previews, 1 skips previews",
    )
    ap.add_argument("--subject-check", choices=["auto", "off", "required"], default="auto")
    ap.add_argument(
        "--scene-check",
        choices=["auto", "off", "required"],
        default="auto",
        help="CPU SigLIP setting check, cached only unless required",
    )
    args = ap.parse_args()

    if args.check:
        return check_env(args)

    names = [n.strip() for n in args.candidates.split(",") if n.strip()]
    unknown = [n for n in names if n not in CANDIDATES and n != AUTO]
    if AUTO in names and args.lora:
        ap.error("vace13_auto uses the original base. Select an explicit candidate to test adapters.")
    if unknown:
        print("unknown candidates:", unknown)
        return 2
    num_frames = snap_num_frames(args.frames)
    if AUTO in names and num_frames < 5:
        ap.error("automatic video checks require at least 5 frames")
    seconds = (num_frames - 1) / args.fps
    prompts = load_prompts(args.prompts)[: args.limit]
    out = args.out or ROOT / "output" / ("photoreal_quality" if AUTO in names else "photoreal_bakeoff")
    out.mkdir(parents=True, exist_ok=True)
    results_path = out / "results.json"
    results: list[dict] = json.loads(results_path.read_text("utf-8")) if results_path.exists() else []
    done = {(r["candidate"], r["clip"]) for r in results if r.get("status") == "ok"}

    # 1) Guides (CPU) + model prompts
    clips = []
    for i, p in enumerate(prompts, 1):
        d = out / f"{i:02d}_{_slug(p)}"
        d.mkdir(exist_ok=True)
        gpath = d / "guide.mp4"
        meta_path = d / "prompt.json"
        if not (gpath.exists() and meta_path.exists()):
            t0 = time.time()
            spec = render_guide(p, gpath, width=args.width, height=args.height, fps=args.fps,
                                seconds=seconds + 0.25, seed=args.seed + i)
            meta = {"user_prompt": p, "model_prompt": build_model_prompt(p, spec),
                    "palette": spec.palette_colors, "lighting": spec.lighting_preset,
                    "setting": spec.setting, "shot": spec.shot_type, "camera": spec.camera_motion,
                    "guide_seconds": round(time.time() - t0, 1)}
            meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            print(f"[guide] {d.name} ({meta['guide_seconds']} s)")
        clips.append((d, json.loads(meta_path.read_text("utf-8"))))
    if args.guides_only:
        print("guides written to", out)
        return 0

    # 2) Models, one candidate loaded at a time
    for name in names:
        auto = name == AUTO
        cand = CANDIDATES["vace13_t2v" if auto else name]
        if args.cond_scale is not None and cand.mode in ("layout", "depth"):
            cand.kwargs["conditioning_scale"] = args.cond_scale
        todo = [(d, m) for d, m in clips if (name, d.name) not in done]
        if not todo:
            continue
        description = "Original VACE base, automatic scene planning" if auto else cand.description
        print(f"\n=== {name}: {description} ({len(todo)} clips) ===")
        try:
            from src.photoreal.model_render import ModelRunner

            runner = ModelRunner(cand, cache_dir=args.cache_dir, lora_path=args.lora, lora_scale=args.lora_scale)
            results = [x for x in results if not (x["candidate"] == name and x["clip"] == "*")]
        except Exception as e:  # noqa: BLE001
            print(f"[{name}] load failed: {e}")
            results.append({"candidate": name, "clip": "*", "status": "load_failed", "error": str(e)[:500]})
            write_report(out, results)
            continue
        for d, meta in todo:
            spec = SimpleNamespace(
                shot_type=meta.get("shot"), camera_motion=meta.get("camera"),
                lighting_preset=meta.get("lighting"), palette_colors=meta.get("palette"),
                setting=meta.get("setting"))
            words = (args.palette_words or palette_words_for_fidelity(args.fidelity)) and not args.no_palette_words
            plan = plan_scene(meta["user_prompt"], spec, palette_words=words,
                              motion_control=not args.no_motion_control,
                              vehicle_control=args.vehicle_path and not args.no_subject) if auto else None
            prompt = plan.prompt if plan else build_model_prompt(meta["user_prompt"], spec, palette_words=words)
            guide = read_video(d / "guide.mp4")
            if len(guide) < num_frames:
                guide = np.concatenate([guide, np.repeat(guide[-1:], num_frames - len(guide), 0)])
            guide = guide[:num_frames]
            if plan:
                # Both paths share the same VACE pipeline. Reset routing on every clip.
                scale = plan.depth_scale if args.cond_scale is None else args.cond_scale
                use_depth = plan.mode == "depth" and scale > 0
                runner.cand = replace(cand, mode="depth", kwargs={"conditioning_scale": scale}) if use_depth else cand
                if use_depth:
                    spec.camera_motion = plan.camera
                    if plan.motion == "cross":
                        from src.photoreal.vehicle_path import vehicle_path

                        control = vehicle_path(args.width, args.height, num_frames, plan.direction)
                    else:
                        control = render_structure_guide(plan.structure_prompt, spec, width=args.width,
                                                         height=args.height, num_frames=num_frames, fps=args.fps,
                                                         draw_subject=False)
                    write_video(d / "structure_auto.mp4", control, args.fps)
                else:
                    control = guide
                reason = "disabled by --cond-scale" if plan.depth_scale and not use_depth else plan.reason
                decision = dict(prompt=prompt, exclusions=plan.exclusions, mode=runner.cand.mode, exposure=plan.exposure,
                                depth_scale=scale if use_depth else 0, reason=reason, camera=plan.camera,
                                seed=args.seed, steps=args.steps, frames=num_frames, fps=args.fps,
                                width=args.width, height=args.height, fidelity=args.fidelity, match=args.match)
                (d / "plan.json").write_text(json.dumps(decision, indent=2), encoding="utf-8")
            elif cand.mode == "depth":
                spath = d / ("structure_nosubj.mp4" if args.no_subject else "structure.mp4")
                if spath.exists():
                    control = read_video(spath)[:num_frames]
                else:
                    sspec = SimpleNamespace(camera_motion=meta.get("camera"), shot_type=meta.get("shot"),
                                            setting=meta.get("setting"))
                    control = render_structure_guide(meta["user_prompt"], sspec, width=args.width,
                                                     height=args.height, num_frames=num_frames, fps=args.fps,
                                                     draw_subject=not args.no_subject)
                    write_video(spath, control, args.fps)
            else:
                control = guide_to_layout(guide)
            try:

                def progress(i, n):
                    print(f"\r  {d.name}: step {i}/{n}", end="", flush=True)

                if plan:
                    raw, matched, stats = render_auto(
                        runner, cand, plan, decision, guide, control, d, args, progress
                    )
                else:
                    raw, stats = runner.render(
                        prompt,
                        control,
                        width=args.width,
                        height=args.height,
                        num_frames=num_frames,
                        steps=args.steps,
                        seed=args.seed,
                        progress=progress,
                    )
                    matched = color_match(raw, guide, strength=args.match, fidelity=args.fidelity)
                write_video(d / f"{name}_raw.mp4", raw, args.fps)
                write_video(d / f"{name}.mp4", matched, args.fps)
                n = min(len(matched), len(guide))
                left = control if runner.cand.mode == "depth" else guide
                n = min(n, len(left))
                write_video(d / f"compare_{name}.mp4", np.concatenate([left[:n], matched[:n]], axis=2), args.fps)
                r = {"candidate": name, "clip": d.name, "status": "ok", "video_seconds": round(seconds, 2),
                     "palette_fidelity": args.fidelity,
                     "palette_drift_raw": round(mean_lab_distance(raw, guide), 2),
                     "palette_drift_matched": round(mean_lab_distance(matched, guide), 2), **stats}
                print(f"  {d.name}: {stats['render_seconds']} s, {stats['peak_vram_gb']} GB peak")
            except Exception as e:  # noqa: BLE001
                print(f"\n  {d.name}: FAILED {e}")
                r = {"candidate": name, "clip": d.name, "status": "failed", "error": str(e)[:500]}
            results = [x for x in results if not (x["candidate"] == name and x["clip"] == d.name)] + [r]
            write_report(out, results)
        runner.close()
    write_report(out, results)
    print("\nreport:", out / "results.md")
    return int(any(r.get("status") != "ok" for r in results if r.get("candidate") in names))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
