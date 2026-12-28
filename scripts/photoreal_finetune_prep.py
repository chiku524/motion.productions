#!/usr/bin/env python3
"""
Build a Wan VACE LoRA training set (DiffSynth-Studio layout) from source clips.

Each source clip is resampled to --fps, centre-cropped to --width x --height and cut into
--frames-long segments. For every segment it writes:
  <out>/videos/<id>.mp4    target footage
  <out>/control/<id>.mp4   control video: depth (Depth-Anything-V2-Small) or our structure guide
  <out>/metadata.csv       video, vace_video, prompt   (DiffSynth: --data_file_keys "video,vace_video")
Captions = the clip's own caption (captions.csv or prompt.json) + registry vocabulary measured from the
pixels: dominant colour names (registry names when --registry-colors is given), light level, camera
motion. That is how the registries enter the model: as words it learns to obey, not as pixels.

Sources:
  --src DIR            any *.mp4/*.mov/*.mkv; optional DIR/captions.csv with columns file,caption
  --from-bakeoff DIR   pilot: photoreal bake-off outputs (<candidate>_raw.mp4 + prompt.json)

  python scripts/photoreal_finetune_prep.py --src D:/footage --out data/vace_lora
  python scripts/photoreal_finetune_prep.py --from-bakeoff output/photoreal_bakeoff_nopal --out data/vace_pilot
"""
from __future__ import annotations

import argparse
import re
import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".ogv"}


# ---------------------------------------------------------------------------
# Pixel measurements -> registry vocabulary (NumPy only, unit-tested)
# ---------------------------------------------------------------------------

def dominant_colors(frames: np.ndarray, k: int = 3) -> list[tuple[int, int, int]]:
    """Most common colours after coarse quantisation (8 levels per channel), most frequent first."""
    sample = np.asarray(frames)[:: max(1, len(frames) // 8), ::8, ::8].reshape(-1, 3).astype(np.int32)
    q = sample // 32
    keys = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
    counts = np.bincount(keys, minlength=512)
    out = []
    for key in np.argsort(counts)[::-1][:k]:
        if counts[key] == 0:
            break
        m = keys == key
        out.append(tuple(int(x) for x in sample[m].mean(axis=0).round()))
    return out


def light_phrase(frames: np.ndarray) -> str:
    luma = float(np.asarray(frames, np.float32).mean())
    if luma < 50:
        return "low-key night lighting"
    if luma < 100:
        return "dim moody light"
    if luma > 170:
        return "bright high-key daylight"
    return "natural daylight"


def _global_shift(a: np.ndarray, b: np.ndarray) -> float:
    """Whole-frame translation between two grey frames (pixels), by phase correlation."""
    fa, fb = np.fft.fft2(a - a.mean()), np.fft.fft2(b - b.mean())
    r = fa * np.conj(fb)
    r /= np.abs(r) + 1e-6
    c = np.abs(np.fft.ifft2(r))
    dy, dx = np.unravel_index(int(np.argmax(c)), c.shape)
    h, w = a.shape
    dy = dy - h if dy > h // 2 else dy
    dx = dx - w if dx > w // 2 else dx
    return float(np.hypot(dx, dy))


def motion_phrase(frames: np.ndarray) -> str:
    """Camera motion = the whole frame translating (phase correlation), so moving water or leaves inside
    a locked-off shot don't read as camera movement."""
    f = np.asarray(frames, np.float32)[:, ::4, ::4].mean(axis=-1)
    if len(f) < 2:
        return "locked-off camera"
    step = max(1, len(f) // 8)
    shifts = [_global_shift(f[i], f[i + step]) / step for i in range(0, len(f) - step, step)]
    per_frame = float(np.median(shifts)) * 4  # back to full-resolution pixels per frame
    if per_frame < 0.5:
        return "locked-off camera"
    if per_frame < 3.0:
        return "slow camera movement"
    return "fast camera movement"


def load_registry_colors(path: Path | None) -> list[tuple[str, tuple[int, int, int]]]:
    """Accepts a JSON list of {name, r,g,b} / {name, rgb:[...]} or a {name: [r,g,b]} mapping."""
    if path is None:
        return []
    data = json.loads(Path(path).read_text("utf-8"))
    if isinstance(data, dict) and "registries" in data:  # json registry exports/ format
        ps = data["registries"].get("pure_static", {})
        rows = list(ps.get("primitives", {}).get("color_primaries", [])) + list(ps.get("discoveries", {}).get("colors", []))
    else:
        rows = data.get("colors", data) if isinstance(data, dict) and "colors" in data else data
    out: list[tuple[str, tuple[int, int, int]]] = []
    if isinstance(rows, dict):
        rows = [{"name": k, "rgb": v} for k, v in rows.items()]
    for r in rows or []:
        try:
            name = str(r.get("name") or r.get("key"))
            rgb = r.get("rgb") or [r["r"], r["g"], r["b"]]
            out.append((name, (int(round(float(rgb[0]))), int(round(float(rgb[1]))), int(round(float(rgb[2]))))))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            continue
    return out


def nearest_registry_name(rgb: tuple[int, int, int], registry: list[tuple[str, tuple[int, int, int]]]) -> str | None:
    if not registry:
        return None
    arr = np.array([c for _, c in registry], np.float32)
    i = int(np.argmin(((arr - np.array(rgb, np.float32)) ** 2).sum(axis=1)))
    return registry[i][0]


def registry_caption(base: str, frames: np.ndarray, registry: list[tuple[str, tuple[int, int, int]]]) -> str:
    from src.photoreal.model_render import PHOTOREAL_SUFFIX, palette_phrase

    cols = dominant_colors(frames)
    parts = [base.strip().rstrip(".")]
    pal = palette_phrase(cols)
    if pal:
        parts.append(pal)
    names = [n for n in (nearest_registry_name(c, registry) for c in cols) if n]
    if names:
        parts.append("registry colours " + ", ".join(dict.fromkeys(names)))
    parts += [light_phrase(frames), motion_phrase(frames), PHOTOREAL_SUFFIX]
    return ", ".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# Video handling
# ---------------------------------------------------------------------------

def load_resampled(path: Path, fps: float, width: int, height: int) -> np.ndarray:
    import imageio.v3 as iio
    from PIL import Image

    meta = iio.immeta(path)
    src_fps = float(meta.get("fps") or fps)
    frames = np.asarray(iio.imread(path, index=None))
    if frames.ndim != 4 or len(frames) == 0:
        return np.zeros((0, height, width, 3), np.uint8)
    idx = np.round(np.arange(0, len(frames), src_fps / fps)).astype(int)
    frames = frames[idx[idx < len(frames)]][..., :3]
    h, w = frames.shape[1:3]
    scale = max(width / w, height / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    x0, y0 = (nw - width) // 2, (nh - height) // 2
    out = np.empty((len(frames), height, width, 3), np.uint8)
    for i, f in enumerate(frames):
        im = Image.fromarray(f).resize((nw, nh), Image.BICUBIC)
        out[i] = np.asarray(im)[y0:y0 + height, x0:x0 + width]
    return out


class DepthControl:
    def __init__(self):
        from transformers import pipeline

        import torch

        dev = 0 if torch.cuda.is_available() else -1
        self.pipe = pipeline("depth-estimation", model="depth-anything/Depth-Anything-V2-Small-hf", device=dev)

    def __call__(self, frames: np.ndarray) -> np.ndarray:
        from PIL import Image

        out = np.empty_like(frames)
        h, w = frames.shape[1:3]
        for i, f in enumerate(frames):
            d = np.asarray(self.pipe(Image.fromarray(f))["depth"].resize((w, h)), np.float32)
            d = (d - d.min()) / max(1e-5, d.max() - d.min()) * 255.0  # near = bright
            out[i] = d.astype(np.uint8)[..., None]
        return out


BOILERPLATE = re.compile(
    r"(audio (has been|was) removed|music|youtube|copyright|subscribe|join |follow us|licen[cs]e|"
    r"credit|courtesy|video by|footage by|filmed by|uploaded|download|https?://|www\.|@|\bcc[- ]?by\b|"
    r"public domain|all rights|creative commons|equipment|info:|(filmed|shot|recorded) (with|on)|\bcanon\b|"
    r"\bsony\b|\bnikon\b|\bdji\b|mavic|phantom|gopro|flycam|mark ii|\b\d+(-\d+)?mm\b|f/\d|\b4k\b|"
    r"\bin hd\b|please enjoy|happy new year|frames stacked)", re.I)


def clean_caption(text: str, max_len: int = 200) -> str:
    """Drop source boilerplate (credits, music, licence, links) and a leading 'search theme: ' prefix."""
    text = re.sub(r"^[a-z][a-z ]{1,30}: ", "", (text or "").strip())
    text = re.sub(r"\s*\(\d{6,}\)", "", text)  # Flickr ids
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\s+-\s+", text) if x.strip()]
    kept = [x for x in sentences if not BOILERPLATE.search(x)]
    out = " ".join(kept).strip(" .")
    if len(out) > max_len:
        out = out[:max_len].rsplit(" ", 1)[0]
    return out


def sources_from_dir(src: Path) -> list[tuple[Path, str]]:
    caps: dict[str, str] = {}
    cpath = src / "captions.csv"
    if not cpath.exists() and (src.parent / "captions.csv").exists():
        cpath = src.parent / "captions.csv"  # photoreal_fetch_commons.py writes it next to videos/
    if cpath.exists():
        with cpath.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                caps[row["file"]] = clean_caption(row["caption"])
    apath = cpath.parent / "attribution.csv"
    if apath.exists():  # Commons titles are the fallback when the description was all boilerplate
        with apath.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                title = re.sub(r"\.[a-z0-9]+$", "", re.sub(r"^File:", "", row.get("title", "")), flags=re.I)
                if not caps.get(row["file"]):
                    title = title.replace("_", " ").strip()
                    caps[row["file"]] = clean_caption(title) or title
    out = []
    for p in sorted(src.rglob("*")):
        if p.suffix.lower() in VIDEO_EXT:
            rel = p.relative_to(src).as_posix()
            out.append((p, caps.get(rel) or caps.get(p.name) or p.stem.replace("_", " ").replace("-", " ")))
    return out


def sources_from_bakeoff(folders: list[Path], exclude: set[str]) -> list[tuple[Path, str]]:
    out = []
    for folder in folders:
        for meta_path in sorted(folder.glob("*/prompt.json")):
            user_prompt = json.loads(meta_path.read_text("utf-8"))["user_prompt"]
            for raw in sorted(meta_path.parent.glob("*_raw.mp4")):
                if raw.name[: -len("_raw.mp4")] not in exclude:
                    out.append((raw, user_prompt))
    return out


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from scripts.photoreal_bakeoff import write_video
    from src.photoreal.structure_guide import render_structure_guide

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--src", type=Path)
    g.add_argument("--from-bakeoff", type=Path, nargs="+")
    ap.add_argument("--exclude-candidates", default="wan13_v2v,vace13_layout",
                    help="bake-off candidates whose clips are not good enough to learn from")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--width", type=int, default=832)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--fps", type=float, default=16)
    ap.add_argument("--frames", type=int, default=81, help="frames per segment (4k+1)")
    ap.add_argument("--max-segments", type=int, default=4, help="per source clip")
    ap.add_argument("--control", choices=["depth", "structure"], default="depth",
                    help="depth = estimated from the footage (teaches real geometry); "
                         "structure = our schematic guide from the caption (teaches the engine's guides)")
    ap.add_argument("--registry-colors", type=Path, default=None,
                    help="JSON of registry colours (name + rgb) to name dominant colours in captions")
    args = ap.parse_args()

    from src.photoreal.model_render import snap_num_frames

    n = snap_num_frames(args.frames)
    exclude = {x.strip() for x in args.exclude_candidates.split(",") if x.strip()}
    sources = sources_from_dir(args.src) if args.src else sources_from_bakeoff(args.from_bakeoff, exclude)
    if not sources:
        print("no source clips found")
        return 1
    registry = load_registry_colors(args.registry_colors)
    (args.out / "videos").mkdir(parents=True, exist_ok=True)
    (args.out / "control").mkdir(parents=True, exist_ok=True)
    depth = DepthControl() if args.control == "depth" else None
    rows = []
    for si, (path, caption) in enumerate(sources):
        try:
            frames = load_resampled(path, args.fps, args.width, args.height)
        except Exception as e:  # noqa: BLE001
            print(f"skip {path}: {e}")
            continue
        segs = min(args.max_segments, len(frames) // n)
        if segs == 0:
            print(f"skip {path}: shorter than {n} frames at {args.fps:g} fps")
            continue
        for k in range(segs):
            seg = frames[k * n:(k + 1) * n]
            sid = f"{si:04d}_{k}"
            if depth is not None:
                ctrl = depth(seg)
            else:
                ctrl = render_structure_guide(caption, SimpleNamespace(camera_motion="static", shot_type="medium",
                                                                       setting=None),
                                              width=args.width, height=args.height, num_frames=n, fps=args.fps)
            write_video(args.out / "videos" / f"{sid}.mp4", seg, args.fps)
            write_video(args.out / "control" / f"{sid}.mp4", ctrl, args.fps)
            rows.append({"video": f"videos/{sid}.mp4", "vace_video": f"control/{sid}.mp4",
                         "prompt": registry_caption(caption, seg, registry), "source": str(path)})
            print(f"[{len(rows)}] {sid} <- {path.name}")
    with (args.out / "metadata.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["video", "vace_video", "prompt"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in ("video", "vace_video", "prompt")})
    with (args.out / "sources.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["video", "source"])
        w.writeheader()
        for r in rows:
            w.writerow({"video": r["video"], "source": r["source"]})
    print(f"\n{len(rows)} segments -> {args.out / 'metadata.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
