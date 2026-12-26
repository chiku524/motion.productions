"""
Route A photoreal render: procedural guide clip -> open-weight video model -> registry colour match.

The procedural engine still decides *what* is on screen (palette, setting, lighting, camera,
timing). A video model only supplies photoreal detail. Everything here that does not need a GPU
(prompt building, guide preparation, colour matching) is plain NumPy so it can be unit-tested on
CPU; the model runners import torch/diffusers lazily.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from ..knowledge.mission_targets import classify_color_family_rgb

# ---------------------------------------------------------------------------
# Prompt building (SceneSpec + registries -> model text prompt)
# ---------------------------------------------------------------------------

_LIGHTING = {
    "golden_hour": "warm golden hour sunlight, long soft shadows",
    "noir": "high-contrast low-key lighting, deep shadows",
    "neon": "neon light reflections, saturated night lighting",
    "documentary": "natural available light",
    "moody": "moody overcast light, soft diffusion",
    "neutral": "soft natural daylight",
}
_SHOT = {
    "wide": "wide establishing shot",
    "medium": "medium shot",
    "close": "close-up shot",
    "pov": "first-person point of view shot",
    "handheld": "handheld camera shot",
}
_CAMERA = {
    "static": "locked-off camera",
    "zoom": "slow push-in",
    "zoom_out": "slow pull-back",
    "pan": "slow lateral pan",
    "rotate": "gentle rolling camera move",
    "dolly": "smooth dolly move",
    "crane": "rising crane shot",
    "tracking": "tracking shot following the subject",
}

PHOTOREAL_SUFFIX = (
    "photorealistic, shot on a cinema camera, 35mm lens, natural skin and material texture, "
    "realistic physics, high detail, sharp focus"
)
NEGATIVE_PROMPT = (
    "cartoon, anime, illustration, painting, CGI render, abstract, blurry, low quality, "
    "jpeg artifacts, watermark, subtitles, text, deformed, extra fingers, poorly drawn hands, "
    "poorly drawn faces, static still picture, overexposed"
)


def _rgb_phrase(rgb: tuple[int, int, int]) -> str:
    r, g, b = (float(x) for x in rgb)
    fam = classify_color_family_rgb(r, g, b)
    if fam in ("white", "black", "gray"):
        return fam
    lum = (max(r, g, b) + min(r, g, b)) / 510.0
    shade = "deep" if lum < 0.3 else ("pale" if lum > 0.7 else "")
    return f"{shade} {fam}".strip()


def palette_phrase(colors: list[tuple[int, int, int]] | None, max_colors: int = 3) -> str:
    """Name the dominant registry colours in plain words (deduplicated, order kept)."""
    if not colors:
        return ""
    seen: list[str] = []
    for c in colors:
        try:
            p = _rgb_phrase((int(c[0]), int(c[1]), int(c[2])))
        except (TypeError, ValueError, IndexError):
            continue
        if p not in seen:
            seen.append(p)
        if len(seen) >= max_colors:
            break
    if not seen:
        return ""
    if len(seen) == 1:
        return f"{seen[0]} colour palette"
    return ", ".join(seen[:-1]) + f" and {seen[-1]} colour palette"


def build_model_prompt(user_prompt: str, spec: Any | None, *, palette_words: bool = False) -> str:
    """User words first, then registry/spec-controlled values, then the photoreal look.

    Colour words are off by default: in the bake-off they pushed clips toward a CG look with strong
    casts AND drifted further from the registry palette than leaving colour to color_match()
    (palette drift 37.8 -> 27.0 raw, 22.0 -> 17.7 matched, 1.3B, 5 prompts)."""
    parts: list[str] = [user_prompt.strip().rstrip(".")]
    if spec is not None:
        shot = _SHOT.get(str(getattr(spec, "shot_type", "") or ""))
        cam = _CAMERA.get(str(getattr(spec, "camera_motion", "") or ""))
        light = _LIGHTING.get(str(getattr(spec, "lighting_preset", "") or ""))
        pal = palette_phrase(getattr(spec, "palette_colors", None)) if palette_words else ""
        for p in (shot, cam, light, pal):
            if p:
                parts.append(p)
    parts.append(PHOTOREAL_SUFFIX)
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Guide preparation and colour matching (NumPy only)
# ---------------------------------------------------------------------------

def _box_blur(img: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return img
    k = 2 * radius + 1
    pad = np.pad(img.astype(np.float32), ((radius, radius), (radius, radius), (0, 0)), mode="edge")
    c = pad.cumsum(axis=0)
    c = np.concatenate([np.zeros_like(c[:1]), c], axis=0)
    v = (c[k:] - c[:-k]) / k
    c = v.cumsum(axis=1)
    c = np.concatenate([np.zeros_like(c[:, :1]), c], axis=1)
    return (c[:, k:] - c[:, :-k]) / k


def guide_to_layout(frames: np.ndarray, blur_frac: float = 0.04) -> np.ndarray:
    """Soften a procedural guide into a colour/light layout: keeps where colour and light sit and how
    they move, drops the pixel-field slabs and grain a model would otherwise copy as texture."""
    frames = np.asarray(frames)
    h, w = frames.shape[1:3]
    radius = max(1, int(round(min(h, w) * blur_frac)))
    out = np.empty_like(frames)
    for i, f in enumerate(frames):
        # Two box passes approximate a Gaussian.
        out[i] = np.clip(_box_blur(_box_blur(f, radius), radius), 0, 255).astype(frames.dtype)
    return out


def _srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    x = rgb.astype(np.float32) / 255.0
    x = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]], np.float32)
    xyz = x @ m.T / np.array([0.95047, 1.0, 1.08883], np.float32)
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def _lab_to_srgb(lab: np.ndarray) -> np.ndarray:
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16) / 116
    fx = fy + a / 500
    fz = fy - b / 200
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = np.where(f ** 3 > 0.008856, f ** 3, (f - 16 / 116) / 7.787)
    xyz = xyz * np.array([0.95047, 1.0, 1.08883], np.float32)
    m = np.array([[3.2406, -1.5372, -0.4986], [-0.9689, 1.8758, 0.0415], [0.0557, -0.2040, 1.0570]], np.float32)
    x = np.clip(xyz @ m.T, 0, 1)
    x = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)
    return np.clip(x * 255.0 + 0.5, 0, 255).astype(np.uint8)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def color_match(
    frames: np.ndarray,
    reference: np.ndarray,
    strength: float | None = None,
    *,
    fidelity: float = 0.0,
) -> np.ndarray:
    """Pull the model output's colour statistics (Lab mean/std, whole clip) toward the guide's registry
    palette.

    ``fidelity`` is the per-video palette setting: 0 = realism first (the bake-off default: hue nudged,
    luminance contrast kept, chroma contrast changed at most 25%), 1 = exact registry colours (full
    mean transfer, wide contrast range, luminance pulled too). Values in between interpolate.
    ``strength`` (legacy) scales the whole transfer; omitted, it follows fidelity (0.6 -> 1.0)."""
    f = float(np.clip(fidelity, 0.0, 1.0))
    if strength is None:
        strength = _lerp(0.6, 1.0, f)
    if strength <= 0:
        return np.asarray(frames)
    src = _srgb_to_lab(np.asarray(frames))
    ref = _srgb_to_lab(np.asarray(reference))
    axes = tuple(range(src.ndim - 1))
    s_mu, s_sd = src.mean(axis=axes), src.std(axis=axes) + 1e-5
    r_mu, r_sd = ref.mean(axis=axes), ref.std(axis=axes) + 1e-5
    lo, hi = _lerp(0.8, 0.5, f), _lerp(1.25, 2.0, f)
    ratio = np.clip(r_sd / s_sd, lo, hi)
    # Luminance contrast stays the model's at f=0 (stretching it drew outlines); allowed +-30% at f=1.
    ratio[0] = float(np.clip(r_sd[0] / s_sd[0], _lerp(1.0, 0.7, f), _lerp(1.0, 1.3, f)))
    moved = (src - s_mu) * ratio + r_mu
    w = np.array([strength * _lerp(0.5, 0.8, f), strength, strength], np.float32)
    return _lab_to_srgb(src + (moved - src) * w)


def palette_words_for_fidelity(fidelity: float) -> bool:
    """Colour words in the model prompt cost realism (bake-off), so only near-exact settings use them."""
    return float(fidelity) >= 0.8


def mean_lab_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Distance between clip-average Lab colours: a cheap 'did the palette survive' score."""
    axes_a = tuple(range(np.asarray(a).ndim - 1))
    axes_b = tuple(range(np.asarray(b).ndim - 1))
    # A five-second 480p clip already exceeds 32 million pixels. Accumulating
    # their Lab values in float32 can substantially bias the reported drift.
    return float(np.linalg.norm(_srgb_to_lab(a).mean(axis=axes_a, dtype=np.float64)
                                - _srgb_to_lab(b).mean(axis=axes_b, dtype=np.float64)))


def snap_num_frames(n: int) -> int:
    """Wan models need 4k+1 frames."""
    n = max(5, int(n))
    return ((n - 1) // 4) * 4 + 1


# ---------------------------------------------------------------------------
# Model candidates (GPU; torch/diffusers imported lazily)
# ---------------------------------------------------------------------------

@dataclass
class Candidate:
    name: str
    model_id: str
    mode: str  # "t2v" | "layout" | "depth" (VACE control video) | "v2v" (denoise from guide)
    description: str
    approx_download_gb: float
    offload: str = "model"  # "model" | "group" (for weights larger than VRAM)
    kwargs: dict[str, Any] = field(default_factory=dict)


CANDIDATES: dict[str, Candidate] = {
    "vace13_t2v": Candidate(
        "vace13_t2v", "Wan-AI/Wan2.1-VACE-1.3B-diffusers", "t2v",
        "Wan 2.1 VACE 1.3B, registry-built prompt only (baseline)", 19.0,
    ),
    "vace13_layout": Candidate(
        "vace13_layout", "Wan-AI/Wan2.1-VACE-1.3B-diffusers", "layout",
        "Wan 2.1 VACE 1.3B, softened procedural guide as control video", 0.0,
        kwargs={"conditioning_scale": 0.6},
    ),
    "wan13_v2v": Candidate(
        "wan13_v2v", "Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "v2v",
        "Wan 2.1 T2V 1.3B, denoise starting from the softened guide (strength 0.8)", 29.0,
        kwargs={"strength": 0.8},
    ),
    "vace13_depth": Candidate(
        "vace13_depth", "Wan-AI/Wan2.1-VACE-1.3B-diffusers", "depth",
        "Wan 2.1 VACE 1.3B, structural depth guide (horizon, ground, subject, camera) as control", 0.0,
        kwargs={"conditioning_scale": 1.0},
    ),
    "vace14_depth": Candidate(
        "vace14_depth", "Wan-AI/Wan2.1-VACE-14B-diffusers", "depth",
        "Wan 2.1 VACE 14B, structural depth guide as control, weights streamed from system RAM", 0.0,
        offload="group", kwargs={"conditioning_scale": 0.8},
    ),
    "vace14_layout": Candidate(
        "vace14_layout", "Wan-AI/Wan2.1-VACE-14B-diffusers", "layout",
        "Wan 2.1 VACE 14B, softened guide as control, weights streamed from system RAM", 75.0,
        offload="group", kwargs={"conditioning_scale": 0.6},
    ),
}


_DIFFSYNTH_TO_DIFFUSERS = (
    (".self_attn.q.", ".attn1.to_q."), (".self_attn.k.", ".attn1.to_k."), (".self_attn.v.", ".attn1.to_v."),
    (".self_attn.o.", ".attn1.to_out.0."), (".cross_attn.q.", ".attn2.to_q."), (".cross_attn.k.", ".attn2.to_k."),
    (".cross_attn.v.", ".attn2.to_v."), (".cross_attn.o.", ".attn2.to_out.0."),
    (".ffn.0.", ".ffn.net.0.proj."), (".ffn.2.", ".ffn.net.2."),
)


def convert_diffsynth_lora(state: dict[str, Any]) -> dict[str, Any]:
    """DiffSynth-Studio Wan LoRA keys (blocks.N.self_attn.q.lora_A.default.weight, or vace_blocks.N...)
    -> diffusers transformer keys (transformer.blocks.N.attn1.to_q.lora_A.weight)."""
    out: dict[str, Any] = {}
    for k, v in state.items():
        nk = k.replace(".default.", ".")
        for prefix in ("pipe.dit.", "pipe.vace.", "dit.", "vace.", "diffusion_model."):
            if nk.startswith(prefix):
                nk = nk[len(prefix):]
        nk = "." + nk
        for a, b in _DIFFSYNTH_TO_DIFFUSERS:
            nk = nk.replace(a, b)
        out["transformer" + nk] = v
    return out


class ModelRunner:
    """Loads one candidate pipeline and renders clips with it."""

    def __init__(self, cand: Candidate, *, cache_dir: str | None = None, lora_path: str | None = None,
                 lora_scale: float = 1.0):
        import torch
        from diffusers import AutoencoderKLWan
        from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler

        self.cand = cand
        self.torch = torch
        if cand.mode == "v2v":
            from diffusers import WanVideoToVideoPipeline as Pipe
        else:
            from diffusers import WanVACEPipeline as Pipe
        def _load():
            vae = AutoencoderKLWan.from_pretrained(
                cand.model_id, subfolder="vae", torch_dtype=torch.float32, cache_dir=cache_dir,
            )
            p = Pipe.from_pretrained(cand.model_id, vae=vae, torch_dtype=torch.bfloat16, cache_dir=cache_dir)
            p.scheduler = UniPCMultistepScheduler.from_config(p.scheduler.config, flow_shift=3.0)
            return p

        pipe = _load()
        if lora_path:
            from safetensors.torch import load_file

            raw = load_file(lora_path)
            pipe.load_lora_weights(convert_diffsynth_lora(raw) if not any(k.startswith("transformer.") for k in raw)
                                   else raw, adapter_name="mp")
            pipe.set_adapters(["mp"], [float(lora_scale)])
        self.offload_opts: dict[str, Any] = {"model_cpu_offload": True}
        if cand.offload == "group":
            # Stream weights from system RAM. Pinning every weight up front (use_stream alone) fails on
            # Windows/WDDM with "resource already mapped" for 14B + T5, so pin lazily first, then fall
            # back to unpinned transfers. A failed attempt can leave hooks behind, so reload between tries.
            attempts = ({"use_stream": True, "low_cpu_mem_usage": True}, {"use_stream": False})
            for n, opts in enumerate(attempts):
                try:
                    pipe.enable_group_offload(
                        onload_device=torch.device("cuda"), offload_device=torch.device("cpu"),
                        offload_type="leaf_level", **opts,
                    )
                    self.offload_opts = opts
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"[{cand.name}] group offload {opts} failed: {e}")
                    if n == len(attempts) - 1:
                        raise
                    del pipe
                    torch.cuda.empty_cache()
                    pipe = _load()
        else:
            # Wan VACE encodes conditioning video (even for text-only clips)
            # before the transformer runs. Offload T5 before this first VAE pass
            # to avoid simultaneous encoder + video activations on 16 GB cards.
            if cand.model_id == CANDIDATES["vace13_t2v"].model_id:
                pipe.model_cpu_offload_seq = "text_encoder->vae->transformer->transformer_2"
            pipe.enable_model_cpu_offload()
        try:
            pipe.vae.enable_tiling()
        except Exception:
            pass
        self.pipe = pipe

    def render(
        self,
        prompt: str,
        control: np.ndarray,
        *,
        width: int,
        height: int,
        num_frames: int,
        steps: int,
        seed: int,
        exclusions: str = "",
        progress: Callable[[int, int], None] | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        from PIL import Image

        torch = self.torch
        torch.cuda.reset_peak_memory_stats()
        gen = torch.Generator(device="cpu").manual_seed(int(seed))
        frames = [Image.fromarray(f) for f in control[:num_frames]]
        kw: dict[str, Any] = dict(
            prompt=prompt, negative_prompt=", ".join(filter(None, (NEGATIVE_PROMPT, exclusions))),
            height=height, width=width,
            num_inference_steps=steps, guidance_scale=5.0, generator=gen, output_type="np",
        )
        if self.cand.mode == "v2v":
            kw.update(video=frames, strength=float(self.cand.kwargs.get("strength", 0.8)))
        else:
            kw["num_frames"] = num_frames
            if self.cand.mode in ("layout", "depth"):
                kw.update(
                    video=frames,
                    mask=[Image.new("L", (width, height), 255)] * num_frames,
                    conditioning_scale=float(self.cand.kwargs.get("conditioning_scale", 0.6)),
                )
        if progress is not None:
            def _cb(pipe, i, t, cb_kwargs):  # noqa: ANN001
                progress(i + 1, steps)
                return cb_kwargs
            kw["callback_on_step_end"] = _cb
        t0 = time.time()
        out = self.pipe(**kw).frames[0]
        secs = time.time() - t0
        arr = np.clip(np.asarray(out) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        stats = {
            "render_seconds": round(secs, 1),
            "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
        }
        return arr, stats

    def close(self) -> None:
        del self.pipe
        self.torch.cuda.empty_cache()
