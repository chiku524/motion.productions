"""
Procedural video generator: implements VideoGenerator using interpretation + creation + renderer.
No external "model" — only our algorithms and data. Writes frames to video with a minimal encoder.
Supports SceneScript (multi-shot with transitions and pacing). Phase 2.
"""
from pathlib import Path
from typing import Any

from ..creation.plan import ScenePlan, compile_scene_plan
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
        plan: ScenePlan | None = None,
    ):
        from ..config import resolve_output_config
        cfg = config or {}
        out = resolve_output_config(cfg)
        self.width = out.get("width", width) or width
        self.height = out.get("height", height) or height
        self.fps = out.get("fps", fps) or fps
        self._config = config
        self._prepared = plan
        self.last_plan: ScenePlan | None = None
        self.last_verification: dict | None = None

    def prepare(self, prompt: str, duration: float, seed: int | None = None) -> ScenePlan:
        """Freeze an entire directed shot sequence for a subsequent render."""
        self._prepared = compile_scene_plan(prompt, duration, config=self._config, seed=seed)
        return self._prepared

    def max_clip_seconds(self) -> float:
        if self._prepared is not None:
            return self._prepared.duration
        # Unplanned long-form calls retain their existing segmentation.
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
        if seed is None and self._prepared is not None:
            seed = self._prepared.seed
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

        from ..creation.scene_script import spec_from_shot

        plan = self._prepared
        if plan is None:
            plan = compile_scene_plan(
                prompt, duration_seconds, config=config, seed=seed,
                segment_index=segment_index, total_segments=total_segments,
            )
        elif plan.prompt != prompt or plan.duration != duration_seconds or plan.seed != seed:
            raise ValueError("Render inputs differ from the prepared scene plan")
        self.last_plan = plan
        self.last_verification = None
        base_spec, instruction, scene_script = plan.spec, plan.instruction, plan.script
        render_cfg = (config or {}).get("render") or {}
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

                instance = base_spec.instance or {}
                edit = instance.get("color_edit") or instance.get("color_sequence")
                frame = None
                for i in range(num_frames):
                    if edit or frame is None:
                        frame = render_frame(base_spec, i / fps_val, width, height)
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
