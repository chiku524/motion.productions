"""
Procedural video generator: implements VideoGenerator using interpretation + creation + renderer.
No external "model" — only our algorithms and data. Writes frames to video with a minimal encoder.
Supports SceneScript (multi-shot with transitions and pacing). Phase 2.
"""
from pathlib import Path
from typing import Any

from ..video_generator.base import VideoGenerator
from ..photoreal import get_render_backend


class ProceduralVideoGenerator(VideoGenerator):
    """
    Generates video from a prompt using only our procedural engine:
    prompt → (our parser) → spec → (our renderer) → frames → (encoder) → file.
    No neural network, no external model.
    """

    def __init__(
        self,
        width: int = 512,
        height: int = 512,
        fps: int = 24,
        config: dict | None = None,
    ):
        from ..config import resolve_output_config
        cfg = config or {}
        out = resolve_output_config(cfg)
        self.width = out.get("width", width) or width
        self.height = out.get("height", height) or height
        self.fps = out.get("fps", fps) or fps
        self._config = config

    def max_clip_seconds(self) -> float:
        # Pipeline uses this for "single call" vs segmenting. Long-form = multiple segments.
        if self._config:
            v = self._config.get("video", {})
            return float(v.get("max_single_clip_seconds", 15))
        return 15.0

    def generate_clip(
        self,
        prompt: str,
        output_path: Path,
        duration_seconds: float,
        *,
        conditioning_image_path: Path | None = None,
        seed: int | None = None,
        config: dict[str, Any] | None = None,
        segment_index: int | None = None,
        total_segments: int | None = None,
    ) -> Path:
        # Conditioning is for temporal continuation; procedural engine ignores it for now
        # (we could use it later to match last frame color/mood)
        del conditioning_image_path

        from ..random_utils import fresh_seed

        # Discovery and production both accept a caller-supplied seed.
        seed = int(seed) if seed is not None else fresh_seed()
        if config is None:
            config = self._config
        if config:
            out_cfg = config.get("output", {})
            width = out_cfg.get("width", self.width)
            height = out_cfg.get("height", self.height)
            fps = out_cfg.get("fps", self.fps)
        else:
            width, height, fps = self.width, self.height, self.fps
        # Coerce to int/float in case config returns dict or wrong type
        width = int(width) if width is not None else self.width
        height = int(height) if height is not None else self.height
        if isinstance(fps, dict):
            try:
                num = fps.get("num") or fps.get("numerator", 24)
                den = fps.get("den") or fps.get("denominator", 1)
                fps = float(num) / float(den) if den else float(self.fps)
            except (TypeError, ValueError, ZeroDivisionError):
                fps = float(self.fps)
        else:
            try:
                fps = float(fps) if fps is not None else float(self.fps)
            except (TypeError, ValueError):
                fps = float(self.fps)
        if fps <= 0:
            fps = float(self.fps)

        from ..interpretation import interpret_user_prompt
        from ..creation import build_spec_from_instruction
        from ..creation.scene_script import (
            build_scene_script_from_instruction,
            spec_from_shot,
            cut_times_from_script,
            cut_meta_from_script,
        )
        from ..knowledge import get_knowledge_for_creation

        linguistic_registry = None
        try:
            from ..interpretation.linguistic_client import fetch_linguistic_registry
            api_base = (config or {}).get("api_base") or (config or {}).get("API_BASE")
            if api_base:
                linguistic_registry = fetch_linguistic_registry(str(api_base).rstrip("/"))
        except Exception:
            linguistic_registry = None

        knowledge = get_knowledge_for_creation(config)
        instruction = interpret_user_prompt(
            prompt,
            default_duration=duration_seconds,
            linguistic_registry=linguistic_registry,
            knowledge=knowledge,
        )
        base_spec = build_spec_from_instruction(
            instruction, knowledge=knowledge, creation_seed=seed,
            generation_mode=(config or {}).get("generation_mode", "production"),
        )

        # Optional render overrides from config / HTTP render service
        render_cfg = (config or {}).get("render") or {}
        engine_override = (render_cfg.get("engine") or render_cfg.get("render_engine") or "").strip().lower()
        if engine_override:
            base_spec.render_engine = engine_override
        if render_cfg.get("film_look") is True or engine_override in ("enhanced", "photoreal", "realistic"):
            if (base_spec.render_engine or "").lower() == "cel":
                base_spec.render_engine = "procedural"
            base_spec.film_look = True
            base_spec.depth_parallax = True
            if not engine_override and base_spec.render_engine == "procedural":
                base_spec.render_engine = "enhanced"
        if (
            base_spec.render_engine in ("photoreal", "realistic")
            and base_spec.creation_mode != "pure_per_frame"
        ):
            from ..photoreal import bind_spec_to_registries
            bind_spec_to_registries(base_spec, knowledge)
        # Enhanced path defaults to 720p unless draft quality is forced or size already larger
        out_cfg = (config or {}).get("output") or {}
        if (
            base_spec.render_engine in ("enhanced", "photoreal", "realistic")
            and render_cfg.get("upgrade_resolution", True)
            and out_cfg.get("quality") != "draft"
            and width <= 512
            and height <= 512
        ):
            width, height = 1280, 720
            fps = max(float(fps), 24.0)

        scene_script = build_scene_script_from_instruction(
            instruction,
            duration_seconds=duration_seconds,
            segment_index=segment_index,
            total_segments=total_segments,
        )
        cuts, cut_trans = cut_meta_from_script(scene_script)
        base_spec.cut_times = cuts or cut_times_from_script(scene_script)
        base_spec.cut_transitions = cut_trans or None
        # Re-time SFX events to actual duration
        if base_spec.sfx_events:
            for ev in base_spec.sfx_events:
                if isinstance(ev, dict) and ev.get("t_sec") is None:
                    ev["t_sec"] = 0.5
        base_spec.creation_seed = seed
        self._last_spec = base_spec  # Pipeline uses this for audio (pure_sounds mixing)
        self._last_instruction = instruction
        self._last_cut_times = base_spec.cut_times
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.suffix == "":
            output_path = output_path.with_suffix(".mp4")

        num_frames = int(duration_seconds * fps)
        try:
            import imageio
        except ImportError:
            raise ImportError(
                "Procedural generator needs 'imageio' to write video. "
                "Install with: pip install imageio imageio-ffmpeg"
            ) from None

        writer = imageio.get_writer(
            str(output_path),
            fps=fps,
            codec="libx264",
            quality=8,
        )
        fps_val = float(fps)
        from ..cinematography.transitions import apply_transition, cross_blend

        # Cumulative shot end times (seconds)
        shot_end_times: list[float] = []
        acc = 0.0
        for s in scene_script.shots:
            acc += s.duration_seconds
            shot_end_times.append(acc)

        last_clean = None
        outgoing_hold = None
        prev_shot_index = -1

        try:
            # A literal solid frame must bypass grading, camera effects and shot fades.
            if base_spec.creation_mode == "solid":
                from .renderer import render_frame

                frame = render_frame(base_spec, 0, width, height)
                for _ in range(num_frames):
                    writer.append_data(frame)
                return output_path
            for i in range(num_frames):
                t_global = i / fps_val
                shot_index = 0
                for k, end in enumerate(shot_end_times):
                    if t_global < end:
                        shot_index = k
                        break
                if t_global >= shot_end_times[-1]:
                    shot_index = len(scene_script.shots) - 1

                if shot_index != prev_shot_index:
                    # Freeze last clean frame of previous shot for cross-blend
                    outgoing_hold = last_clean
                    prev_shot_index = shot_index

                shot = scene_script.shots[shot_index]
                shot_start = shot_end_times[shot_index - 1] if shot_index > 0 else 0.0
                shot_end = shot_end_times[shot_index]
                shot_dur = max(0.5, shot_end - shot_start)
                # Cap transition length so short shots aren't mostly transition
                trans_duration = min(0.5, max(0.12, 0.22 * shot_dur))
                t_local = t_global - shot_start
                pacing = getattr(shot, "pacing", 1.0) or 1.0
                t_local_paced = t_local * pacing  # Pacing: faster = more motion per second
                spec = spec_from_shot(base_spec, shot)
                backend = get_render_backend(getattr(spec, "render_engine", None))
                frame = backend.render_frame(
                    spec, t_local_paced, width, height, seed=seed,
                    duration_seconds=duration_seconds,
                    t_content=t_global,
                )

                # Transitions at shot boundaries
                shot_elapsed = t_global - shot_start

                is_first_frames = shot_elapsed < trans_duration
                is_last_frames = (shot_end - t_global) < trans_duration
                # Avoid stacking fade-out with next dissolve-in on tiny shots
                out_frame = frame

                if is_first_frames and shot.transition_in != "cut" and shot_index > 0:
                    progress = shot_elapsed / max(1e-6, trans_duration)
                    if shot.transition_in in ("dissolve", "wipe") and outgoing_hold is not None:
                        out_frame = cross_blend(
                            outgoing_hold, frame, progress, shot.transition_in,
                        )
                    else:
                        out_frame = apply_transition(
                            frame, shot_elapsed, trans_duration, shot.transition_in, is_in=True
                        )
                elif is_first_frames and shot.transition_in == "fade" and shot_index == 0:
                    out_frame = apply_transition(
                        frame, shot_elapsed, trans_duration, "fade", is_in=True
                    )
                elif is_last_frames and shot.transition_out == "fade":
                    t_out = trans_duration - (shot_end - t_global)
                    out_frame = apply_transition(
                        frame, t_out, trans_duration, "fade", is_in=False
                    )
                # dissolve/wipe out handled by next shot's cross-blend in

                writer.append_data(out_frame)
                last_clean = frame
        finally:
            writer.close()

        return output_path
