"""Compile registry choices once. Only the public projection crosses the HTTP boundary."""
from __future__ import annotations

import re
import secrets
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

from ..audio.pairing import primitive_sound_entry
from ..cinematography import SceneScript
from ..interpretation import InterpretedInstruction, interpret_user_prompt
from ..interpretation.linguistic_client import fetch_linguistic_registry
from ..knowledge import get_knowledge_for_creation
from ..knowledge.catalog import lookup_prompt, normalize, sound_entry
from ..knowledge.blend_depth import SOUND_ORIGIN_PRIMITIVES
from ..procedural.parser import SceneSpec
from ..random_utils import fresh_seed
from .builder import build_spec_from_instruction
from .scene_script import build_scene_script_from_instruction, cut_meta_from_script, cut_times_from_script

VERSION = "motion.scene.v1"


@dataclass
class ScenePlan:
    prompt: str
    duration: float
    seed: int
    instruction: InterpretedInstruction
    spec: SceneSpec
    script: SceneScript
    bindings: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    resolutions: list[dict] = field(default_factory=list)
    plan_id: str = field(default_factory=lambda: secrets.token_hex(16))

    def preview(self) -> dict[str, Any]:
        """Expose render decisions, without private registry history or API settings."""
        spec = self.spec
        layers = []
        for layer in spec.scene_layers or []:
            layers.append({k: layer.get(k) for k in ("id", "kind", "color", "keyframes", "bounce", "z", "width_radius")})
            if layer.get("label"):
                layers[-1]["label"] = layer["label"]
        return {
            "version": VERSION, "id": self.plan_id, "prompt": self.prompt,
            "durationSeconds": self.duration, "seed": self.seed, "engine": spec.render_engine,
            "mode": spec.instance["generation_mode"], "composition": spec.creation_mode,
            "registryVersion": "motion.bindings.v1",
            "studio": spec.instance.get("studio"),
            "resolutions": self.resolutions, "bindings": self.bindings, "warnings": self.warnings,
            "shots": [asdict(shot) for shot in self.script.shots],
            "subjects": layers, "actions": spec.instance.get("actions", []),
            "setting": spec.setting, "theme": self.instruction.theme,
            "genre": spec.genre, "lighting": spec.lighting_preset,
            "palette": spec.pure_colors or spec.palette_colors,
            "camera": {"motion": spec.camera_motion, "steadiness": spec.camera_steadiness},
            "audio": {"presence": spec.audio_presence, "events": spec.sfx_events or [],
                      "sounds": [s.get("name") for s in spec.pure_sounds or []]},
            "controls": {"locked": sorted({b["domain"] for b in self.bindings if b["locked"]}),
                         "unbound": "Renderer defaults may vary between plans."},
            "constraints": {"avoidMotion": self.instruction.avoid_motion,
                            "avoidPalette": self.instruction.avoid_palette},
        }


_SILENCE = re.compile(r"\b(?:silent|silence|muted audio|(?:no|without) (?:any )?(?:audio|sound|music or sound))\b", re.I)
_SOUND = re.compile(r"\b(?:with (?:the )?)?(?:sound of|audio of|sound named)\s+"
                    r"([\w #():-]+?(?:\.(?=\w)[\w #():-]+?)*)(?=\s*[,;!?]|\.(?!\w)|$)", re.I)
_HANDOFF = re.compile(r"\s*,\s*then at (\d+(?:\.\d+)?)\s*(?:s|seconds?)\s+", re.I)


_ISOLATED = re.compile(r"\b(left|right) channel only\s*:\s*$", re.I)


def _sound_sequence(prompt):
    cues = list(_SOUND.finditer(prompt))
    isolated = _ISOLATED.search(prompt[:cues[0].start()]) if cues else None
    sides = [isolated[1].lower()] if isolated else []
    if len(cues) < 2 and not isolated:
        return None
    mix = re.search(r"\bmono mix\s*:\s*$", prompt[:cues[0].start()], re.I)
    if mix:
        if all(re.fullmatch(r"\s*,\s*plus\s+", prompt[a.end():b.start()], re.I)
               for a, b in zip(cues, cues[1:])):
            return cues, [0.], mix.start(), "mono_mix", sides
        return None
    left = re.search(r"\bleft channel\s*:\s*$", prompt[:cues[0].start()], re.I)
    if left and len(cues) % 2:
        return None
    starts = [0.]
    for i, (current, following) in enumerate(zip(cues, cues[1:])):
        link = prompt[current.end():following.start()]
        if left:
            if i % 2 == 0:
                if not re.fullmatch(r"\s*,\s*right channel\s*:\s*", link, re.I):
                    return None
                continue
            link, found = re.subn(r"left channel\s*:\s*$", "", link, flags=re.I)
            if not found:
                return None
        if isolated:
            route = _ISOLATED.search(link)
            sides.append(route[1].lower() if route else sides[-1])
            if route:
                link = link[:route.start()]
        timing = _HANDOFF.fullmatch(link)
        if not timing:
            return None
        starts.append(float(timing[1]))
    if isolated:
        return cues, starts, isolated.start(), "isolated", sides
    return cues, starts, left.start() if left else cues[0].start(), "stereo" if left else "sequence", sides


_TRACK_CAMERA = re.compile(r"\b(?:tracking camera|follow the (ball|sphere|cube|box))\b", re.I)
_PAN = re.compile(r"\b(?:camera pans?|pan the camera) (?:to (?:the )?)?(left|right)\b", re.I)
_SIZE = re.compile(r"\b(diameter|width)\s+(?:of\s+)?(-?\d+(?:\.\d+)?)\s*%\s+of\s+(?:the\s+)?frame width\b", re.I)
_COLOR_EDIT = re.compile(
    r"(?:a |an )?solid (.+?) frame[.,]\s*(cut|dissolve|wipe (?:left|right|up|down)) to solid (.+?) at (\d+(?:\.\d+)?)\s*(?:s|seconds?)"
    r"(?: over (\d+(?:\.\d+)?)\s*(?:s|seconds?))?[.,! ]*", re.I,
)
_FIXED = re.compile(
    r"\b(?:(?:keep (?:the )?|the )?camera (?:is |stays |remains )?(?:fixed|locked|static|stationary|still)"
    r"|(?:fixed|locked|static|stationary) camera|no camera movement)\b", re.I,
)
_BOUNCES = re.compile(r"\bbounc(?:e|es|ing)\s+(once|twice|(?:one|two|three|[123]) times?)\b", re.I)
_BOUNCE_TIME = r"\d+(?:\.\d+)?\s*(?:seconds?|s)\b"
_BOUNCE_SCHEDULE = re.compile(
    rf"(?:\s+to (?:the )?(?:left|right))?(?P<cue>\s+at\s+(?P<times>{_BOUNCE_TIME}"
    rf"(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+){_BOUNCE_TIME})*))", re.I)
_BOUNCE_AUDIO = re.compile(
    r"\bwith (?:an? )?(?:(?:progressively|gradually|successively) )?(?:quieter )?"
    r"(?:synchroni[sz]ed )?(?:impact|bounce|thump) sounds?\b", re.I)
_BARE_BOUNCE = re.compile(
    rf"\b(?:ball|sphere|circle)\s+(bounces?)(?=\s*(?:[.,!?]|$|(?:to the (?:left|right)\s+)?{_BOUNCE_AUDIO.pattern}))",
    re.I)
_TRAVEL = re.compile(r"\b(?:from )?(?:left to right|right to left)\b", re.I)


_FIELDS = {
    "setting": "setting", "theme": "theme", "genre": "genre", "style": "style",
    "mood": "audio_mood", "audio_mood": "audio_mood", "audio_genre": "audio_genre",
    "tension_curve": "tension_curve", "lighting": "lighting_preset", "camera": "camera_motion",
    "motion": "motion_type", "gradient": "gradient_type", "shot": "shot_type", "tone": "tone",
    "palette": "palette_name", "transition": "transition_in", "composition_balance": "composition_balance",
    "composition_symmetry": "composition_symmetry",
}


def _parser_text(visual, matches):
    """Keep words inside a registry label out of the free-form entity parser."""
    for hit in sorted(matches, key=lambda m: -len(m["text"])):
        if hit["domain"] == "color" and hit["confidence"]:
            # A subject adjective should not select the whole scene's palette.
            # The builder binds its RGB from the original, unmodified brief.
            visual = re.sub(r"(?<!\w)" + re.escape(hit["text"]) +
                            r"(?=\s+(?:ball|circle|sphere|box|cube|block|square)\b)",
                            " ", visual, flags=re.I)
        phrase_setting = hit["target"] == "setting" and " " in hit["text"]
        if hit.get("source") == "origin" and hit.get("key") == hit["text"].lower() and not phrase_setting:
            continue
        if hit["domain"] == "color":
            if " " not in hit["text"] and not hit["text"].startswith("color:"):
                continue
            replacement = " "
        elif hit["domain"] in ("semantic", "interpretation") and hit["target"] in _FIELDS:
            if " " not in hit["text"] and hit["confidence"]:
                continue
            # Themes are applied directly below. Substituting a noun like
            # "adventure" here would also create an unintended foreground actor.
            replacement = (hit["recipe"]["value"]
                           if hit["confidence"] and hit["target"] != "theme" else " ")
        else:
            continue
        visual = re.sub(r"(?<!\w)" + re.escape(hit["text"]) + r"(?!\w)", lambda _: replacement, visual)
    return visual.strip() or visual


def _apply_language(instruction, matches, warnings):
    choices = defaultdict(list)
    for hit in matches:
        if not hit["confidence"] or hit["domain"] not in ("semantic", "interpretation"):
            continue
        if hit["source"] == "origin" and hit["key"] == hit["text"].lower():
            # The built-in parser already applies contextual and negative controls.
            continue
        field_name = _FIELDS.get(hit["target"])
        if not field_name:
            warnings.append(f"Recognized {hit['text']} but cannot direct {hit['target']} yet.")
            continue
        choices[field_name].append(hit)
    for attr, hits in choices.items():
        values = {hit["recipe"]["value"] for hit in hits}
        if len(values) > 1:
            warnings.append(f"Conflicting registry values for {attr}.")
            continue
        value = values.pop()
        if attr == "motion_type" and value in (instruction.avoid_motion or []):
            continue
        if attr == "palette_name" and value in (instruction.avoid_palette or []):
            continue
        setattr(instruction, attr, value)
        if attr == "transition_in":
            instruction.transition_out = value


def _language_bindings(plan):
    for hit in plan.resolutions:
        attr = _FIELDS.get(hit["target"])
        if not attr or not hit["confidence"] or hit["domain"] not in ("semantic", "interpretation"):
            continue
        value = hit["recipe"]["value"]
        if getattr(plan.spec, attr, getattr(plan.instruction, attr)) == value:
            plan.bindings.append({**hit, "value": value, "locked": False})


def _fit_horizontal_follow(layers, action, duration, margin):
    """Reserve room for both silhouettes at either end while preserving center spacing."""
    gap = action["separation"]
    for layer in layers:
        offset = gap if layer["id"] == action["object"] else 0.
        for frame in layer["keyframes"]:
            x = margin + offset + frame["t"]/duration*(1 - 2*margin - gap)
            frame["x"] = 1 - x if action["direction"] == "left" else x


def _fit_vertical_motion(layer, fraction, output):
    """Leave headroom for a sized subject without changing contact or move times."""
    keys = layer["keyframes"]
    aspect = float(output.get("width") or 1280) / max(1, float(output.get("height") or 720))
    # Include the pitched cube's slightly taller silhouette.
    margin = fraction * aspect * (1.02 if layer["kind"] == "rect" else 1.) / 2 + .015
    top = min(k["y"] for k in keys)
    floor = max(k["y"] for k in keys)
    # Leave room for the final, lowest rebound to remain measurable.
    if 1 - 2*margin < .30 or floor <= top:
        return False
    low, high = max(top, margin), min(floor, 1-margin)
    for key in keys:
        key["y"] = low + (high-low)*(key["y"]-top)/(floor-top)
    if layer.get("bounce"):
        layer["bounce_floor"] = high
    return True


def _counted_bounces(plan: ScenePlan, match: re.Match) -> None:
    """Sample gravity arcs at a fixed timeline and share contact times with audio."""
    implicit = match.re is _BARE_BOUNCE
    count = 2 if implicit else {"once": 1, "one": 1, "twice": 2, "two": 2, "three": 3,
                                "1": 1, "2": 2, "3": 3}[match[1].lower().split()[0]]
    balls = [layer for layer in plan.spec.scene_layers or [] if layer.get("kind") == "circle"]
    if len(balls) != 1:
        plan.warnings.append("A counted bounce needs one identifiable ball.")
        return
    schedule = None if implicit else _BOUNCE_SCHEDULE.match(plan.prompt, match.end())
    if not schedule and re.match(r"(?:\s+to (?:the )?(?:left|right))?\s+at\b", plan.prompt[match.end():], re.I):
        plan.warnings.append("Specify bounce times in seconds.")
        return
    if schedule:
        times = [float(value) for value in re.findall(r"\d+(?:\.\d+)?", schedule["times"])]
        boundaries = [0., *times, plan.duration]
        if (len(times) != count or any(a >= b for a, b in zip(boundaries, boundaries[1:]))
                or re.match(r"\s*(?:,|and\b)\s*(?:and\s+)?(?:at\s+)?[\d.-]", plan.prompt[schedule.end():], re.I)):
            plan.warnings.append("Give one increasing time per bounce inside the clip.")
            return
    ball = balls[0]
    x0, x1 = (ball["keyframes"][i]["x"] for i in (0, -1))
    # The first drop occupies half an arc. Each rebound loses 25% of vertical speed.
    half = plan.duration / (1 + sum(2 * 0.75 ** i for i in range(1, count)) + 0.75 ** count)
    keys, hits = [], []
    t = 0.0
    for arc in range(count + 1):
        rise = 0.75 ** arc
        start, end = (0.5 if arc == 0 else 0), (0.5 if arc == count else 1)
        for step in range(17):
            if arc and not step:
                continue
            u = start + (end - start) * step / 16
            if schedule:
                # Retime each arc independently, retaining its rebound height.
                sec = boundaries[arc] + (boundaries[arc+1]-boundaries[arc])*step/16
                if step == 16:
                    sec = boundaries[arc+1]
            else:
                sec = t + 2 * half * rise * (u - start)
            keys.append({"t": sec, "x": x0 + (x1 - x0) * sec / plan.duration,
                         "y": 0.76 - 0.56 * rise ** 2 * 4 * u * (1 - u),
                         "scale": 0.9 if u == 1 else 1.0, "rot": 0.0, "opacity": 1.0})
        t = keys[-1]["t"]
        if arc < count:
            hits.append({"t_sec": t, "kind": "bounce", "layer_id": ball["id"], "strength": 0.85 * rise})
    ball.update(keyframes=keys, bounce=True)
    if plan.spec.audio_presence == "sfx" and plan.instruction.audio_presence == "sfx":
        # Keep unrelated transient beds out of the measured impact timeline.
        plan.spec.audio_presence = plan.instruction.audio_presence = "events"
    replaced = {"bounce"}
    if plan.spec.setting in ("rain", "snow") and _BOUNCE_AUDIO.search(plan.prompt):
        # Inferred weather accents would add unrequested contact onsets.
        replaced.add("drip" if plan.spec.setting == "rain" else "rustle")
    plan.spec.sfx_events = [e for e in plan.spec.sfx_events or [] if e.get("kind") not in replaced] + hits
    plan.bindings.append({"domain": "motion", "key": "bounce", "target": ball["id"],
                          **({"defaultCount": count} if implicit else {"count": count}),
                          **({"contactTimes": times} if schedule else {}),
                          "source": "instruction", "span": [match.start(1 if implicit else 0),
                                                            schedule.end() if schedule else match.end()],
                          "locked": True})


def _direct_audio(plan: ScenePlan) -> None:
    spec, inst = plan.spec, plan.instruction
    silent = _SILENCE.search(plan.prompt)
    if silent or inst.audio_presence == "silence":
        spec.audio_presence = inst.audio_presence = "silence"
        spec.audio_vocals = inst.audio_vocals = False
        spec.sfx_events = inst.sfx_events = []
        spec.pure_sounds = spec.sound_pairing = None
        plan.bindings.append({"domain": "sound", "key": "silence", "source": "origin",
                              "span": list(silent.span()) if silent else None, "locked": True})
        return
    # Only explicit sound phrases select a named bed. Descriptive prose stays with the interpreter.
    sequence = _sound_sequence(plan.prompt)
    if sequence:
        cues, starts, _, pairing, sides = sequence
        stereo = pairing == "stereo"
        if len(cues) > 12 or any(a >= b for a, b in zip(starts, starts[1:] + [plan.duration])):
            plan.warnings.append("Use up to six stereo pairs with increasing start times inside the clip." if stereo else
                                 "Use up to 12 timed sounds with increasing start times inside the clip.")
            return
        hits = [[h for h in plan.resolutions if h["domain"] == "sound" and h["confidence"]
                 and h["span"] == list(cue.span(1)) and h["recipe"].get("space") == "sound.L1"]
                for cue in cues]
        keys = [group[0]["key"] if len(group) == 1 else None for group in hits]
        if pairing == "mono_mix":
            from ..audio.v2_synth import tonal_carrier
            from ..knowledge.keyspace import MAX_MONO_LAYERS, broadband_mix, shared_tone_groups

            cells = [group[0]["recipe"]["bins"] for group in hits if len(group) == 1]
            noisy = broadband_mix(cells)
            if (len(cells) != len(cues) or not 2 <= len(cells) <= MAX_MONO_LAYERS
                    or any(tonal_carrier(c, single=bool(noisy and c["flat"])) is None for c in cells)
                    or shared_tone_groups(cells) is None):
                plan.warnings.append("Mono mix needs two to six audible tonal cells with compatible crossing rates "
                                     "in bands 2–6. Pairs or trios may share bands 5 and 6 with attack 1 or 2 and distinct "
                                     "amplitude bins 1–8 if all amplitudes are within three bins. Or use one to five tones "
                                     "in distinct lower intervals starting at band 2 plus a broadband cell in bands 4–6 "
                                     "with flatness 2 or 3.")
                return
            starts = [0.] * len(cells)
        phases = list(zip(keys[::2], keys[1::2])) if stereo else keys
        if sides:
            phases = list(zip(keys, sides))
        if (None in keys or (stereo and any(a == b for a, b in phases))
                or any(a == b for a, b in zip(phases, phases[1:]))):
            plan.warnings.append("Stereo channels need two distinct sound.L1 cells and a change at each cut." if stereo else
                                 "Each isolated cue needs a resolved sound.L1 cell and a change of cell or side." if sides else
                                 "Each timed sound change must resolve to a different sound.L1 cell.")
            return
        spec.pure_sounds = []
        spec.sound_pairing = pairing
        for i, group in enumerate(hits):
            start = starts[i//2 if stereo else i]
            hit = group[0]
            spec.pure_sounds.append({**sound_entry(hit), "startSeconds": start})
            channel = {"channel": ("left", "right")[i % 2]} if stereo else {}
            if pairing == "isolated":
                side = sides[i]
                spec.pure_sounds[-1]["channel"] = side
                channel = {"channel": side, "exclusive": True}
            if pairing == "mono_mix":
                channel = {"channel": "mono", "gain": 1 / len(cues)}
            plan.bindings.append({**hit, **channel, "startSeconds": start, "locked": True})
        return
    if len(list(_SOUND.finditer(plan.prompt))) > 1:
        plan.warnings.append("Separate explicit sound names with ', then at N seconds '.")
        return
    match = _SOUND.search(plan.prompt)
    if not match:
        return
    name = match[1].strip().lower()
    entries = [hit for hit in plan.resolutions if hit["domain"] == "sound"
               and normalize(hit["text"]) == normalize(name) and hit["confidence"]]
    if name in SOUND_ORIGIN_PRIMITIVES:
        sound, source = primitive_sound_entry(name), "origin"
    elif len(entries) == 1:
        hit = entries[0]
        source = hit["source"]
        sound = sound_entry(hit)
    else:
        plan.warnings.append(f"Unresolved or ambiguous sound: {name}")
        return
    spec.pure_sounds, spec.sound_pairing = [sound], "frame"
    plan.bindings.append({**(entries[0] if len(entries) == 1 else {}),
                          "domain": "sound", "key": sound.get("key") or name, "name": name,
                          "source": source, "span": list(match.span(1)), "locked": True})


def _apply_field_edits(plan, edits, knowledge):
    """Resolve the entire palette and timeline before committing any transition."""
    from .builder import _directed_colors
    from ..cinematography import ShotSpec

    spec = plan.spec
    if len(edits) > 6 or not all(edits):
        plan.warnings.append("Specify up to six complete color edits.")
        return
    targets = _directed_colors(knowledge)
    palette = [spec.palette_colors[0]] if spec.creation_mode == "solid" else []
    actions, bindings = [], []
    cursor = 0
    for i, edit in enumerate(edits):
        kind, _, direction = edit[2].lower().partition(" ")
        start, length = float(edit[4]), float(edit[5] or 0)
        target = targets.get(" ".join(edit[3].lower().split()))
        if not palette or not target:
            plan.warnings.append("A color edit requires resolved colors.")
            return
        previous = actions[-1]["end"] if actions else 0.
        if not previous < start <= start + length < plan.duration or (
                kind == "cut" and edit[5] is not None or kind != "cut" and not length):
            plan.warnings.append("Separate edits with a hold and give positive durations for dissolves and wipes only.")
            return
        if max(abs(a-b) for a, b in zip(palette[-1], target["rgb"])) < 32:
            plan.warnings.append("Choose colors at least 32 levels apart on one RGB channel.")
            return
        action = {"verb": kind, "start": start, "end": start + length}
        if direction:
            action["direction"] = direction
        actions.append(action)
        palette.append(target["rgb"])
        occurrence = re.compile(r"to solid (" + re.escape(edit[3]) + r") at \d", re.I).search(plan.prompt, cursor)
        if occurrence:
            cursor = occurrence.end()
        bindings.append({**target, "target": "second_frame" if not i else f"frame_{i+2}",
                         "span": list(occurrence.span(1)) if occurrence else None})
        bindings.append({"domain": "transition", "key": kind, **action, "source": "instruction", "locked": True})
    spec.instance["actions"] = actions
    if len(actions) == 1:
        spec.instance["color_edit"] = actions[0]
    else:
        spec.instance["color_sequence"] = actions
    spec.palette_colors = palette
    plan.bindings.extend(bindings)
    plan.script = SceneScript([ShotSpec(duration_seconds=plan.duration)])
    spec.cut_times = spec.cut_transitions = None


def compile_scene_plan(
    prompt: str, duration: float, *, config: dict | None = None, seed: int | None = None,
    segment_index: int | None = None, total_segments: int | None = None,
) -> ScenePlan:
    config = config or {}
    seed = fresh_seed() if seed is None else int(seed)
    mode = config.get("generation_mode", "production")
    api = config.get("api_base") or config.get("API_BASE")
    linguistic = fetch_linguistic_registry(str(api).rstrip("/")) if api else None
    knowledge = get_knowledge_for_creation(config)
    matches, warnings = [], []
    visual = prompt
    edit = None
    motion_prompt = prompt
    if mode == "production":
        matches, warning = lookup_prompt(prompt, config, knowledge, linguistic)
        if warning:
            warnings.append(warning)
        for hit in matches:
            if not hit["confidence"]:
                warnings.append(f"Unresolved or ambiguous {hit['domain']}: {hit['text']}")
        knowledge["_resolutions"] = matches
        # Camera and soundtrack directions are controls, not additional visible objects.
        sequence = _sound_sequence(prompt)
        if sequence:
            cues, _, start, _, _ = sequence
            end = cues[-1].end()
            # The audio change must not create a new visual beat. Preserve registry offsets.
            motion_prompt = visual = prompt[:start] + " " * (end - start) + prompt[end:]
        sizes = list(_SIZE.finditer(motion_prompt))
        for size in sizes:
            start, end = size.span()
            motion_prompt = visual = motion_prompt[:start] + " " * (end - start) + motion_prompt[end:]
        for directive in (_FIXED, _SILENCE, _SOUND, _PAN):
            visual = directive.sub(" ", visual)
        clauses = re.split(r"[.,]\s*(?=(?:cut|dissolve|wipe \w+) to solid )", visual.strip(), flags=re.I)
        if len(clauses) > 1 and re.fullmatch(r"(?:a |an )?solid .+? frame", clauses[0], re.I):
            edit = [_COLOR_EDIT.fullmatch(f"{clauses[0]}. {step}") for step in clauses[1:8]]
            visual = motion_prompt = clauses[0] + "."
        # Plural impact cues and volume modifiers can otherwise become
        # extra foreground objects. Keep the singular audio cue for SFX.
        bounce = _BOUNCES.search(visual) or _BARE_BOUNCE.search(visual)
        if bounce:
            schedule = _BOUNCE_SCHEDULE.match(visual, bounce.end())
            if schedule:
                visual = visual[:schedule.start("cue")] + visual[schedule.end():]
            visual = visual[:bounce.end()] + _BOUNCE_AUDIO.sub("with an impact sound", visual[bounce.end():])
        visual = _BOUNCES.sub("bounces", visual)
        if (config.get("render") or {}).get("engine") in ("photoreal", "realistic"):
            from ..photoreal.studio import geometry_prompt
            visual = geometry_prompt(visual, [m["text"] for m in matches if m["domain"] == "color" and m["confidence"]])
        visual = visual.strip(" .,!;") or prompt
    parsed = _parser_text(visual, matches) if matches else visual
    # A bare wave brief describes the surface itself. Leave requests for
    # individual actors (boats, fish, etc.) with the scene parser.
    if mode == "production" and re.fullmatch(r"(?:the )?(?:ocean|sea) waves", parsed.strip(" .,!"), re.I):
        parsed = "ocean"
    instruction = interpret_user_prompt(parsed, default_duration=duration,
                                        linguistic_registry=linguistic, knowledge=knowledge)
    if mode == "production":
        instruction.raw_prompt = visual.lower()
        if (config.get("render") or {}).get("engine") in ("photoreal", "realistic"):
            adjectives = {hit["text"].lower() for hit in matches if hit["domain"] == "color"}
            instruction.entities = [e for e in instruction.entities or []
                                    if e.get("kind") != "composed" or e.get("label") not in adjectives]
        _apply_language(instruction, [m for m in matches if m["text"].lower() in visual.lower()], warnings)
        # A setting alias such as "Deep Orbit" must not introduce an actor
        # relationship. Keep source offsets intact for color and name bindings.
        for hit in matches:
            if (hit["target"] == "setting" and hit["confidence"] and " " in hit["text"]
                    and hit["recipe"]["value"] == instruction.setting):
                start, end = hit["span"]
                motion_prompt = motion_prompt[:start] + " " * (end - start) + motion_prompt[end:]
        instruction.duration_seconds = duration
        travel = _TRAVEL.search(motion_prompt)
        if travel and len(_TRAVEL.findall(motion_prompt)) == 1:
            for entity in instruction.entities or []:
                if not entity.get("is_prop"):
                    entity["trajectory"] = travel[0].lower().split()[-1]
                    entity["directionality"] = "horizontal"
    prompt_ids = {e["id"] for e in instruction.entities or [] if "id" in e}
    spec = build_spec_from_instruction(instruction, knowledge=knowledge, creation_seed=seed,
                                       generation_mode=mode)
    fixed = _FIXED.search(prompt) if mode == "production" else None
    if fixed:
        spec.camera_motion = instruction.camera_motion = "static"
        spec.camera_steadiness = "locked"
        instruction.shot_type = spec.shot_type = "medium" if spec.shot_type == "handheld" else spec.shot_type
    if mode == "production":
        instruction.raw_prompt = spec.raw_prompt = prompt
    render = config.get("render") or {}
    override = (render.get("engine") or render.get("render_engine") or "").strip().lower()
    if override:
        spec.render_engine = override
    if render.get("film_look") is True or override in ("enhanced", "photoreal", "realistic"):
        if spec.render_engine == "cel":
            spec.render_engine = "procedural"
        spec.film_look = spec.depth_parallax = True
        if not override and spec.render_engine == "procedural":
            spec.render_engine = "enhanced"
    if spec.render_engine in ("photoreal", "realistic") and spec.creation_mode == "blended":
        from ..photoreal import bind_spec_to_registries
        bind_spec_to_registries(spec, knowledge)
    script = build_scene_script_from_instruction(
        instruction, duration_seconds=duration, segment_index=segment_index, total_segments=total_segments,
    )
    cuts, transitions = cut_meta_from_script(script)
    spec.cut_times = cuts or cut_times_from_script(script)
    spec.cut_transitions = transitions or None
    spec.creation_seed = seed
    for event in spec.sfx_events or []:
        if isinstance(event, dict) and event.get("t_sec") is None:
            event["t_sec"] = 0.5
    plan = ScenePlan(prompt, duration, seed, instruction, spec, script, warnings=warnings, resolutions=matches)
    if mode == "production":
        from .composition import compose, vertical_pair_fits
        tracking = _TRACK_CAMERA.search(motion_prompt) if spec.setting == "space" else None
        if tracking:
            start, end = tracking.span()
            motion_prompt = motion_prompt[:start] + " " * (end-start) + motion_prompt[end:]
        group = compose(plan, motion_prompt)
        if group:
            from ..cinematography import ShotSpec
            plan.script = SceneScript([ShotSpec(duration_seconds=duration)])
            spec.cut_times = spec.cut_transitions = None
        else:
            # Keep single cubes consistent with the box geometry used by groups.
            squares = {e.get("id") for e in instruction.entities or [] if e.get("label") in ("cube", "square")}
            for layer in spec.scene_layers or []:
                if layer["id"] in squares and layer["kind"] in ("composed", "rect"):
                    layer["kind"] = "rect"
                    if spec.render_engine not in ("photoreal", "realistic"):
                        layer["width_radius"] = .075
            ocean_actor = (spec.setting == "ocean" and spec.camera_motion == "static" and not bounce
                           and re.search(r"\b(ball|sphere|circle|box|cube|square)\b", motion_prompt, re.I))
            if (ocean_actor or (spec.setting in ("rain", "snow", "space") and spec.render_engine in ("photoreal", "realistic"))
                    or (spec.setting in ("rain", "snow") and bounce)):
                # The renderer supplies this backdrop directly. Only remove scenery
                # added by the setting generator, never a requested actor.
                props = {e["id"] for e in instruction.entities or [] if e.get("is_prop")} - prompt_ids
                actors = [layer for layer in spec.scene_layers or [] if layer["id"] not in props]
                if (actors and (not ocean_actor or len(actors) == 1)
                        and all(layer["kind"] in ("circle", "rect") for layer in actors)):
                    spec.scene_layers = actors
                    if ocean_actor and spec.render_engine not in ("photoreal", "realistic"):
                        actors[0].setdefault("width_radius", .075)
                    if bounce and fixed:
                        spec.instance["studio_background"] = True
                        # Keep generated offsets from clipping a directed arc.
                        if not any(m["target"] == "composition_balance" for m in matches):
                            spec.composition_balance = "balanced"
        for binding in ([] if group else spec.instance.get("color_bindings", [])):
            match = re.search(r"\b" + r"\s+".join(map(re.escape, binding["name"].split())) + r"\b", prompt, re.I)
            plan.bindings.append({**binding, "span": list(match.span()) if match else None})
        if edit:
            _apply_field_edits(plan, edit, knowledge)
        if fixed:
            if spec.setting in ("rain", "snow"):
                # Keep the background still while particles and actors move.
                spec.instance["studio_background"] = True
            plan.bindings.append({"domain": "camera", "key": "static", "source": "instruction",
                                  "locked": True, "span": list(fixed.span())})
        pans = list(_PAN.finditer(motion_prompt))
        if tracking:
            actions = spec.instance.get("actions") or []
            layers = spec.scene_layers or []
            target = (tracking[1] or "").lower()
            kind = "rect" if target in ("box", "cube") else "circle"
            if (fixed or pans or len(_TRACK_CAMERA.findall(prompt)) > 1 or len(layers) != 1
                    or (target and layers[0]["kind"] != kind) or len(actions) != 1
                    or actions[0]["verb"] != "move" or actions[0]["direction"] not in ("left", "right", "up", "down")):
                plan.warnings.append("Use one tracking camera with one straight move in space.")
            else:
                spec.camera_motion = instruction.camera_motion = "tracking"
                spec.camera_steadiness = "locked"
                spec.instance["track_subject"] = True
                plan.bindings.append({"domain": "camera", "key": "tracking", "source": "instruction",
                                      "locked": True, "span": list(tracking.span())})
        if pans:
            actions = spec.instance.get("actions") or []
            layers = spec.scene_layers or []
            verbs = {a.get("verb") for a in actions}
            screen_paths = bool(verbs) and verbs <= {"path", "curve"}
            supported = (1 <= len(actions) <= 2 and len(layers) == len(actions)
                         and len({a.get("subject") for a in actions}) == len(actions)
                         and verbs <= {"path", "curve", "move"}
                         and all(layer["kind"] in ("circle", "rect") for layer in layers))
            following = (len(actions) == 1 and len(layers) == 2 and not sizes
                         and verbs <= {"follow", "follows"} and "separation" in actions[0])
            orbit = (len(actions) == 1 and len(layers) == 2 and verbs == {"orbit"}
                     and not re.search(r"\bmirror\b", motion_prompt, re.I))
            if fixed or len(pans) > 1:
                plan.warnings.append("Use one camera direction per shot.")
            elif (spec.setting not in ("city", "mountain", "space") or spec.creation_mode != "blended"
                  or (layers and not supported and not following and not orbit)):
                plan.warnings.append("City, mountain and space pans support up to two moves or paths, "
                                     "an unsized following pair or a non-mirror orbit.")
            else:
                pan = pans[0]
                side = pan[1].lower()
                spec.camera_motion = instruction.camera_motion = "pan"
                spec.camera_steadiness = "locked"
                spec.instance["directed_pan"] = {"side": side, "duration": duration,
                                                 "screen_path": screen_paths}
                if following and actions[0]["direction"] in ("left", "right"):
                    _fit_horizontal_follow(layers, actions[0], duration, .15)
                if "move" in verbs and len(verbs) > 1:
                    # Only explicit percentage routes stay fixed to screen coordinates.
                    path_ids = {a["subject"] for a in actions if a["verb"] in ("path", "curve")}
                    for layer in layers:
                        layer["screen_path"] = layer["id"] in path_ids
                plan.bindings.append({"domain": "camera", "key": "pan", "direction": side,
                                      "source": "instruction", "locked": True, "span": list(pan.span())})
        if travel and not group and len(_TRAVEL.findall(motion_prompt)) > 1:
            plan.warnings.append("Multiple travel directions require separate shot instructions.")
        elif travel and not group:
            plan.bindings.append({"domain": "motion", "key": travel[0].lower().split()[-1],
                                  "source": "instruction", "locked": True, "span": list(travel.span())})
        plan.warnings.extend(spec.instance.get("binding_warnings", []))
        bounce = _BOUNCES.search(prompt) or _BARE_BOUNCE.search(prompt)
        if bounce and not group:
            _counted_bounces(plan, bounce)
        if sizes:
            layers = spec.scene_layers or []
            actions = spec.instance.get("actions") or []
            dimensions = {s[1].lower(): float(s[2])/100 for s in sizes}
            mixed = (len(layers) == 2 and {layer["kind"] for layer in layers} == {"circle", "rect"}
                     and len(actions) == 1 and actions[0]["start"] == 0 and actions[0]["end"] == duration
                     and actions[0]["verb"] in ("left of", "right of", "above", "below", "follow", "follows")
                     and set(dimensions) == {"width", "diameter"} and len(sizes) == 2)
            vertical = mixed and (actions[0]["verb"] in ("above", "below")
                                  or actions[0].get("direction") in ("up", "down"))
            output = config.get("output") or {}
            measure = sizes[0][1].lower()
            shape, label = ("circle", "ball") if measure == "diameter" else ("rect", "box")
            if (not mixed and len(sizes) != 1) or any(not .10 <= f <= .26 for f in dimensions.values()):
                plan.warnings.append(f"Specify one {measure} between 10% and 26% of frame width."
                                     if not mixed else "Both width and diameter must be 10% to 26% of frame width.")
            elif vertical and not vertical_pair_fits(
                dimensions["diameter"], dimensions["width"], actions[0].get("separation"),
                actions[0]["verb"].startswith("follow"),
                float(output.get("width") or 1280)/max(1, float(output.get("height") or 720))
            ):
                plan.warnings.append("Reduce vertical pair sizes to leave 3% of frame height between subjects "
                                     "and 1.5% at the frame edges.")
            elif mixed and not vertical and actions[0].get("separation", .5) + 1e-9 < sum(dimensions.values())/2 + .03:
                plan.warnings.append("Leave at least 3% of frame width between the ball and box edges.")
            elif not mixed and (len(layers) != 1 or layers[0]["kind"] != shape
                                or (shape == "rect" and layers[0].get("bounce"))):
                plan.warnings.append(f"A fixed {measure} requires a single {label} with supported motion.")
            elif (not mixed and (layers[0].get("bounce") or (
                    len(actions) == 1 and actions[0]["verb"] == "move" and actions[0]["direction"] in ("up", "down")))
                  and not _fit_vertical_motion(layers[0], dimensions[measure], output)):
                plan.warnings.append(f"Reduce the {measure} to leave 30% of frame height for vertical motion.")
            else:
                if mixed and not vertical and actions[0]["verb"].startswith("follow"):
                    margin = max(.14, max(dimensions.values())/2 + .02)
                    _fit_horizontal_follow(layers, actions[0], duration, margin)
                for size in sizes:
                    measure = size[1].lower()
                    fraction = dimensions[measure]
                    shape = "circle" if measure == "diameter" else "rect"
                    layer = next(layer for layer in layers if layer["kind"] == shape)
                    layer["width_radius"] = fraction/2
                    # A missing form kind would trigger randomized procedural sizing.
                    layer["form"] = {**(layer.get("form") or {}), "kind": shape, "radius_mul": 1.0}
                    for frame in layer["keyframes"]:
                        frame["scale"] = 1.
                    plan.bindings.append({"domain": "geometry", "key": measure, "fraction": fraction,
                                          "subject": layer["id"], "source": "instruction",
                                          "locked": True, "span": list(size.span())})
        _direct_audio(plan)
        _language_bindings(plan)
        if (spec.setting == "ocean" and spec.creation_mode == "blended" and spec.camera_motion == "static"
                and not spec.text_overlay and (spec.scene_layers or spec.shape_overlay == "none")):
            layers = spec.scene_layers or []
            actions = spec.instance.get("actions", ())
            chain = (3 <= len(layers) <= 6 and all(layer["kind"] == "circle" for layer in layers)
                     and len(actions) == len(layers)-1 and all(a.get("verb") == "collision" for a in actions))
            if (len(layers) <= 2 or chain) and all(layer["kind"] in ("rect", "circle") for layer in layers):
                spec.instance["ocean_view"] = True
        if edit and spec.creation_mode == "solid":
            spec.render_engine = "procedural"
        if spec.render_engine in ("photoreal", "realistic"):
            from ..photoreal.studio import prepare
            if not prepare(plan):
                if spec.setting in ("city", "mountain") and spec.creation_mode == "blended":
                    # The generic environment plate would cover the skyline.
                    spec.render_engine = "enhanced"
                plan.warnings.append("The studio cannot represent this scene. Using enhanced procedural grading.")
        if any(layer.get("kind") == "composed" for layer in spec.scene_layers or []):
            plan.warnings.append("Some subjects use approximate geometry. Their identity is unverified.")
    return plan
