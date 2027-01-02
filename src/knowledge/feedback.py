"""Bounded local discovery priorities. A retry is never itself evidence of a registry hit."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from . import keyspace as K

logger = logging.getLogger(__name__)
LIMIT = 256
MAX_TRIES = 3
TTL = 7 * 86400
_MIX_NAMES = ("Amber Chime", "Copper Reed", "Silver Pipe", "Glass Bell", "Willow Flute", "Cedar Drum",
              "Golden Horn", "Maple Harp", "Birch Whistle", "Bronze Gong", "Crystal Key", "Oak String")


def _run(operation, default=None):
    directory = os.getenv("DISCOVERY_FEEDBACK_DIR")
    if not directory:
        return default
    try:
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(root / "priorities.sqlite3", timeout=1)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS priorities (
                role TEXT, target TEXT, demand INTEGER, attempts INTEGER, ready INTEGER,
                updated INTEGER, outcome TEXT, PRIMARY KEY(role,target))""")
            db.execute("""CREATE TABLE IF NOT EXISTS followups (
                role TEXT, target TEXT, brief TEXT, baseline TEXT, probe TEXT,
                delivery TEXT, updated INTEGER, recovery TEXT)""")
            # Existing desktops have first-delivery results only. Leave
            # those closed rows unclassified rather than inferring history.
            if not any(row["name"] == "recovery" for row in db.execute("PRAGMA table_info(followups)")):
                db.execute("ALTER TABLE followups ADD COLUMN recovery TEXT")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS pending_followup
                ON followups(role,target,brief) WHERE delivery IS NULL""")
            now = int(time.time())
            db.execute("DELETE FROM priorities WHERE updated < ?", (now - TTL,))
            db.execute("DELETE FROM followups WHERE updated < ?", (now - TTL,))
            return operation(db, now)
    except Exception as exc:
        logger.warning("Local discovery feedback unavailable (%s)", type(exc).__name__)
        return default


def _fingerprint(prompt):
    return hashlib.sha256(" ".join(prompt.lower().split()).encode()).hexdigest()


_GROUP_CHECKS = {
    "face_pass": {"mirror_face", "foreground_pass", "moving_reflection"},
    "orbit": {"two_subjects", "orbit_center", "orbit_radius", "orbit_turns", "orbit_direction"},
    "tracks": {"two_subjects", "direction_1", "direction_2", "motion_timing"},
    "paths": {"two_subjects", "waypoints_1", "waypoints_2"},
    "placement": {"two_subjects", "relative_position", "position_hold"},
    "following": {"two_subjects", "follow_motion", "follow_order", "follow_spacing"},
    "crossing": {"separate_endpoints", "changes_sides", "occlusion", "crossing_continuity"},
    "collision": {"two_subjects", "contact", "motion_transfer", "audible_impacts", "impact_sync"},
}
_GROUP_CHECKS["mirror_orbit"] = _GROUP_CHECKS["orbit"] | {"moving_reflection"}
_STUDIO_PROBES = {"mirror_orbit", "face_pass"}
_SURFACE_CHECKS = {"light_side", "light_cast", "shadow_softness", "finish"}


def _group_checks(kind, count, windows=(), routes=()):
    if kind == "paths" and any("direction" in r for r in routes):
        required = {"two_subjects", "motion_timing"}
        required.update(("direction_" if "direction" in r else "waypoints_") + str(i+1)
                        for i, r in enumerate(routes))
    elif kind == "collision" and count >= 3:
        visibility = "three_subjects" if count == 3 else "group_visibility"
        required = (_GROUP_CHECKS[kind] - {"two_subjects"}) | {visibility}
    elif kind == "tracks" and count > 2:
        required = {"group_visibility", "motion_timing"} | {f"direction_{i+1}" for i in range(count)}
    else:
        required = _GROUP_CHECKS[kind]
    return required | {"concurrent_travel"} if len(set(windows)) < len(windows) else required


def _probe_color(rgb):
    """Keep registry RGB values without retaining private aliases."""
    from ..analysis.verification import COLORS

    names = {color: name for name, color in COLORS.items()}
    return names.get(tuple(rgb)) or "#%02x%02x%02x" % tuple(map(round, rgb))


def _probe_route(route, duration, start, end, fps=24):
    from ..analysis.verification import _requested_times

    if "direction" in route and "path" not in route:
        return {"direction": route["direction"]}
    times = _requested_times(route, end, start)
    if times is None or duration <= 0:
        return None
    frames = [round(2 * fps * float(t) / duration) for t in times]
    minimum = 6 if route.get("curve") else 3
    if any(b - a < minimum for a, b in zip(frames, frames[1:])):
        return None
    fields = {"path": [[round(x * 100, 2), round(y * 100, 2)] for x, y in route["path"]]}
    if route.get("curve"):
        fields["curve"] = True
    if "arrivals" in route:
        fields["viaFrames"] = frames[1:-1]
    return fields


def _group_target(wants, failed, duration, *, studio=False, fps=24):
    """Reduce a measured group failure to primitive parameters for the two-second slot."""
    kind = next((k for k in _GROUP_CHECKS if k in wants), None)
    if not kind:
        return None
    colors = wants[kind]
    if kind == "orbit" and wants.get("mirror"):
        kind = "mirror_orbit"
    required = _group_checks(kind, len(colors), wants.get("windows", ()), wants.get("routes", ()))
    if kind in ("orbit", "mirror_orbit"):
        required = required | ({"orbit_distance", "orbit_start"} & wants.keys())
        if "orbit_window" in wants:
            required = required | {"orbit_timing"}
    dimensions = {}
    finishes = {k: wants[k] for k in ("finish_1", "finish_2") if k in wants} if studio else {}
    required = required | finishes.keys()
    lighting = {}
    if studio and kind in ("placement", "following", "tracks", "paths", "orbit") and "light_side" in wants:
        lighting = {k: wants[k] for k in ("light_side", "light_cast", "shadow_softness") if k in wants}
        required = required | lighting.keys()
    if kind in ("placement", "following") and ("diameter" in wants or "box_width" in wants):
        if not {"diameter", "box_width"} <= wants.keys():
            return None
        dimensions = {k: round(wants[k], 6) for k in ("diameter", "box_width")}
        gap = wants.get("separation", .22 if kind == "following" else .5)
        if wants.get("heading") in ("up", "down") or wants.get("position") in ("above", "below"):
            from ..creation.composition import vertical_pair_fits

            if not vertical_pair_fits(dimensions["diameter"], dimensions["box_width"], wants.get("separation"),
                                      kind == "following"):
                return None
        elif gap + 1e-9 < sum(dimensions.values())/2 + .03:
            return None
        required = required | dimensions.keys()
    if kind == "placement" and "separation" in wants:
        required = required | {"position_spacing"}
    if kind == "crossing" and "crossing_route" in wants:
        required = required | {"crossing_direction"}
    if kind == "crossing" and "crossing_time" in wants:
        required = required | {"crossing_timing"}
    if kind == "collision" and "contact_times" in wants:
        required = required | {"contact_timing"}
    pan = wants.get("pan") if kind in ("tracks", "paths", "following", "orbit") else None
    if pan:
        setting = next(key for key in ("skyline", "mountain_range", "starfield") if wants.get(key))
        required = required | {"camera_pan", setting}
    moves = kind == "tracks" and "beats" not in wants
    interaction = kind in ("collision", "crossing")
    if interaction:
        if wants.get("silence"):
            if wants.get("impacts") or wants.get("quieter"):
                return None
            required = required | {"silence"}
        if kind == "collision" and wants.get("quieter"):
            required = required | {"decreasing_energy"}
    ocean = wants.get("ocean") and (moves or interaction or kind in ("paths", "following", "orbit", "placement"))
    if ocean:
        required = required | {"ocean", "fixed_background"}
    if not fps:
        return None
    length = 2 * fps
    if moves or interaction:
        if wants.get("weather"):
            required = required | {"falling_" + wants["weather"]}
        if wants.get("camera"):
            required = required | {"fixed_background"}
    if not failed & required:
        return None
    fields = {"group": kind, "colors": [_probe_color(c) for c in colors]}
    if ocean:
        fields.update(landscape="ocean", fixed=True, studio=bool(studio))
    if fps != 24:
        fields["fps"] = fps
    if moves or interaction:
        if wants.get("weather"):
            fields["weather"] = wants["weather"]
        if studio:
            fields["studio"] = True
        if wants.get("camera") and not (lighting or finishes):
            fields["fixed"] = True
    if interaction and wants.get("silence"):
        fields["silence"] = True
    if dimensions:
        fields.update(dimensions=dimensions, studio=bool(studio))
    if finishes:
        fields.update(finishes=finishes, studio=True)
    if lighting:
        fields.update(lighting=lighting, studio=True)
    if pan:
        fields.update(pan=pan, landscape=setting)
        if studio and setting == "starfield":
            fields["studio"] = True
    if any(wants.get("pair_boxes", ())):
        fields["boxes"] = wants["pair_boxes"]
    if kind == "tracks" and "beats" in wants:
        from ..analysis.verification import _beat_times

        if duration <= 0:
            return None
        times = _beat_times(wants, duration)
        if any((b-a)*length/duration < 3 for a, b in zip(times, times[1:])):
            return None
        fields.update(beats=wants["beats"], cuts=[round(t*length/duration) for t in times[1:-1]])
        if len(times)-1 < len(wants["beats"]):
            fields["windows"] = wants["windows"]
    elif kind in ("tracks", "paths"):
        fields["parallel"] = wants["parallel"]
        if kind == "paths":
            from ..analysis.verification import _path_intervals

            fields["routes"] = [_probe_route(r, duration, start, end, fields.get("fps", 24))
                                for r, (start, end) in zip(wants["routes"], _path_intervals(wants, duration))]
            if not all(fields["routes"]):
                return None
        else:
            fields["directions"] = wants["directions"]
        if wants["boundary"] is not None:
            # Preserve the fraction of the shot at the retry's frame rate.
            frame = length * wants["boundary"] / duration if duration > 0 else 0
            if not 3 <= frame <= length-3:
                return None
            fields["frame"] = round(frame)
    elif kind in ("orbit", "mirror_orbit"):
        fields.update(turns=wants["turns"], rotation=wants["rotation"] or "clockwise")
        if "orbit_distance" in wants:
            fields["radius"] = round(wants["orbit_distance"], 6)
        if "orbit_start" in wants:
            fields["startDegrees"] = wants["orbit_start"]
        if "orbit_window" in wants:
            start, end = wants["orbit_window"]
            if not 0 <= start < end <= duration or (end-start)*length/duration + 1e-8 < 8*wants["turns"]:
                return None
            fields["orbitSeconds"] = [round(2*t/duration, 10) for t in (start, end)]
        if studio and any(k in fields for k in ("radius", "startDegrees", "orbitSeconds")):
            fields["studio"] = True
    elif kind in ("placement", "following"):
        low, high = .16, .50
        if kind == "placement":
            fields["position"] = wants["position"]
            low, high = (.30, .60) if fields["position"] in ("above", "below") else (.20, .70)
        elif wants.get("heading"):
            fields["heading"] = wants["heading"]
            if fields["heading"] in ("up", "down"):
                low, high = .32, .48
                if studio:
                    fields["studio"] = True
        if "separation" in wants:
            if not low <= wants["separation"] <= high:
                return None
            fields["separation"] = round(wants["separation"], 6)
    elif kind == "crossing":
        fields["front"] = wants["front"]
        if "crossing_route" in wants:
            fields["crossingRoute"] = wants["crossing_route"]
        if "crossing_time" in wants:
            when = wants["crossing_time"]
            if not 0 < when < duration:
                return None
            frame = round(length*(when/duration))
            if not 8 <= frame <= length-8:
                return None
            fields["crossingFrame"] = frame
    elif kind == "collision":
        fields["impact"] = bool(wants.get("impacts") or wants.get("quieter"))
        if wants.get("quieter"):
            fields["quieter"] = True
        if "contact_times" in wants:
            if duration <= 0:
                return None
            values = wants["contact_times"]
            if any(t is not None and not 0 < t < duration for t in values):
                return None
            contacts = [round(length*(t/duration)) if t is not None else None for t in values]
            last, frame = 0, 0
            for index, anchor in enumerate([*contacts, length], 1):
                if anchor is not None:
                    if anchor-frame < 3*(index-last):
                        return None
                    last, frame = index, anchor
            fields["contacts"] = contacts
    return json.dumps(fields, sort_keys=True)


def _sound_ordinal(bins):
    return K.sound_v2_ordinal(tuple(bins[k] for k in K.SOUND_V2_FIELDS))


_AUDIO_RATES = range(12, 61)
_AUDIO_PROBES = ("mono_mix", "stereo", "sequence", "isolated", "single_sound")


def _audio_target(fields, fps):
    # Retain existing 24 fps keys so queued work still deduplicates.
    if fps != 24:
        fields = {**fields, "fps": fps}
    return "balanced", json.dumps(fields, sort_keys=True)


def _switch_targets(wants, duration, checks, failed, fps=24):
    """Keep consecutive missed transitions together when every phase fits."""
    stereo = wants.get("stereo")
    phases = stereo or wants.get("sound_cells", [])
    times = [0., *wants.get("sound_times", []), duration]
    if len(phases) < 2 or len(times) != len(phases)+1 or any(a >= b for a, b in zip(times, times[1:])):
        return
    missed = []
    for i in range(1, len(phases)):
        before, after = phases[i-1:i+1]
        if stereo:
            sides = ("left", "right")
            switches = {f"sound_{s}_switch_{i}" for s in sides if before[s] != after[s]}
            required = {f"sound_{s}_{j}" for s in (*sides, "overlap") for j in (i, i+1)}
        else:
            switches = {"sound_switch" if len(phases) == 2 else f"sound_switch_{i}"}
            required = {f"sound_phase_{i}", f"sound_phase_{i+1}"}
        routing = False
        if "sound_sides" in wants:
            peaks = checks.get("channel_isolation", {}).get("observed")
            routing = "stereo_channels" in failed or ("channel_isolation" in failed and (
                not isinstance(peaks, list) or any(p is None or p > 1 for p in peaks[i-1:i+1])))
        if not routing and (not switches & failed or not all(
                checks.get(k, {}).get("status") == "pass" for k in required)):
            continue
        missed.append(i)

    while missed:
        start = missed[0]-1
        end = start+1
        for boundary in missed:
            if boundary != end:
                break
            end += 1
        # Scale the longest consecutive prefix that leaves at least four
        # decoded frames per phase. Never bridge an unrelated boundary.
        while end > start+1:
            span = times[end]-times[start]
            edges = [round(2*fps*(t-times[start])/span) for t in times[start:end+1]]
            if all(b-a >= 4 for a, b in zip(edges, edges[1:])):
                break
            end -= 1
        if end == start+1:
            missed.pop(0)
            continue

        run = phases[start:end]
        cuts = edges[1:-1]
        fields = {"cut": cuts[0]} if len(cuts) == 1 else {"cuts": cuts}
        if stereo:
            fields["stereo"] = [_sound_ordinal(p[s]) for p in run for s in ("left", "right")]
        elif "isolated" in wants:
            fields["isolated"] = [_sound_ordinal(p) for p in run]
            if "sound_sides" in wants:
                routes = wants["sound_sides"][start:end]
                if len(routes) == 2:
                    fields.update(side=routes[0], nextSide=routes[1])
                else:
                    fields["sides"] = routes
            else:
                fields["side"] = wants["isolated"]
        else:
            fields["sequence"] = [_sound_ordinal(p) for p in run]
        yield _audio_target(fields, fps)
        del missed[:len(cuts)]


def _targets(prompt, plan, report):
    from ..analysis.verification import _requirements
    from .color_cells import rgb_to_id

    checks = report["checks"]
    failed = {k for k, v in checks.items() if v["status"] == "fail"}
    wants, _ = _requirements(prompt, plan.bindings)
    if failed & {"solid_rgb", "ball_hue_shape", "box_hue_shape"} and "rgb" in wants:
        yield "explorer", str(rgb_to_id(*wants["rgb"]))
    routing = "isolated" in wants and failed & {"stereo_channels", "channel_isolation"}
    # Only reproduce rates supported by the bounded two-second probe.
    rate = report.get("fps", 24)
    fps = int(rate) if rate in _AUDIO_RATES else None
    if (fps and "fps" in report and "color_sequence" in wants
            and failed & {"color_sequence", "color_sequence_timing", "field_uniformity", "wipe_fields"}):
        edits = wants["color_sequence"]
        # Preserve the time base. Skip sequences that cannot fit the local slot.
        if (edits[-1][2] + edits[-1][3] <= (2*fps-1)/fps
                and all(not length or length*fps >= 3 for _, _, _, length in edits)):
            yield "balanced", json.dumps({
                "colorSequence": [list(step[2:]) for step in edits],
                **({"directions": wants["sequence_wipes"]} if "sequence_wipes" in wants else {}),
                "colors": [_probe_color(edits[0][0]), *(_probe_color(step[1]) for step in edits)],
                "fps": fps}, sort_keys=True)
    if (fps and "fps" in report and "color_edit" in wants
            and failed & {"color_edit", "color_edit_timing", "field_uniformity", "wipe_fields"}):
        before, after, start, length = wants["color_edit"]
        if (0 < start <= start+length <= min(plan.duration, (2*fps-1)/fps)
                and (not length or length*fps >= 3)):
            edit = "dissolve" if length else "cut"
            if "wipe" in wants:
                edit = "wipe " + wants["wipe"]
            yield "balanced", json.dumps({
                "edit": edit, "colors": [_probe_color(before), _probe_color(after)],
                "start": start, "duration": length, "fps": fps}, sort_keys=True)
    if fps and "fps" in report and "sound_continuity" in failed and not routing:
        # A dropout alone warrants an encoded retry, without penalizing a
        # sound cell that still matched the majority of delivered frames.
        gap = checks["sound_continuity"].get("observed") or {}
        index = gap.get("phase", 1) - 1
        cells = wants.get("sound_cells", [wants.get("acoustics")])
        if 0 <= index < len(cells) and cells[index] is not None:
            key = f"sound_phase_{index+1}" if "sound_cells" in wants else "sound_window"
            if checks.get(key, {}).get("status") == "pass":
                ordinal = _sound_ordinal(cells[index])
                if "isolated" in wants:
                    side = wants["sound_sides"][index] if "sound_sides" in wants else wants["isolated"]
                    yield _audio_target({"isolated": [ordinal], "side": side}, fps)
                else:
                    yield _audio_target({"single_sound": [ordinal]}, fps)
    if fps and routing and "sound_sides" not in wants:
        cells = wants["sound_cells"] if "sound_cells" in wants else [wants["acoustics"]]
        for cell in cells:
            yield _audio_target({"isolated": [_sound_ordinal(cell)], "side": wants["isolated"]}, fps)
    if not routing and "acoustics" in wants and failed & {"sound_cell", "sound_window"}:
        ordinal = _sound_ordinal(wants["acoustics"])
        yield "sound", str(ordinal)
        # The WAV survey tests reachability. Recheck the encoded delivery
        # separately when the decoder supplied a reproducible frame rate.
        if fps and "fps" in report:
            if "isolated" in wants:
                yield _audio_target({"isolated": [ordinal], "side": wants["isolated"]}, fps)
            else:
                yield _audio_target({"single_sound": [ordinal]}, fps)
    if fps:
        yield from _switch_targets(wants, plan.duration, checks, failed, fps)
    stereo = wants.get("stereo", [])
    mix = wants.get("mono_mix", [])
    for i, bins in enumerate(mix, 1):
        if f"sound_layer_{i}" in failed:
            yield "sound", str(_sound_ordinal(bins))
    # Test the combination without attributing a joint failure to one cell.
    joint_checks = {"sound_mix", "sound_band_coverage", "sound_tone_isolation", "sound_continuity",
                    "sound_layer_continuity"}
    if (fps and mix and failed & joint_checks
            and all(checks.get(f"sound_layer_{i+1}", {}).get("status") == "pass" for i in range(len(mix)))):
        ordinals = sorted(map(_sound_ordinal, mix))
        yield _audio_target({"mono_mix": ordinals}, fps)
    for i, phase in enumerate(stereo):
        suffix = f"_{i+1}" if len(stereo) > 1 else ""
        dropout = ("sound_continuity" in failed
                   and (checks["sound_continuity"].get("observed") or {}).get("phase") == i+1)
        if (fps and (dropout or "sound_overlap" + suffix in failed) and all(
                checks.get("sound_" + side + suffix, {}).get("status") == "pass" for side in ("left", "right"))):
            pair = [_sound_ordinal(phase[side]) for side in ("left", "right")]
            yield _audio_target({"stereo": pair}, fps)
        for side, bins in phase.items():
            if "sound_" + side + suffix in failed:
                yield "sound", str(_sound_ordinal(bins))
    for i, bins in enumerate(wants.get("sound_cells", [])):
        if not routing and f"sound_phase_{i+1}" in failed:
            yield "sound", str(_sound_ordinal(bins))
    studio = (getattr(plan.spec, "instance", None) or {}).get("studio")
    surface = {k: wants[k] for k in _SURFACE_CHECKS if k in wants}
    size = "box_width" if wants.get("box") else "diameter"
    if wants.get("ocean") and failed & {"ocean", "fixed_background"}:
        if "ocean" in failed:
            yield "semantic", json.dumps(["setting", "ocean"])
        if fps and not {"rgb", "tracks", "paths", "orbit", "following", "placement", "collision", "crossing"}.intersection(wants):
            yield "balanced", json.dumps({"ocean": True, "fps": fps, "studio": bool(studio)}, sort_keys=True)
    single_path = "path" in wants and "rgb" in wants
    complex_motion = {"path", "bounce", "pan", "paths", "tracks", "following", "placement",
                      "collision", "crossing", "orbit"}
    simple = not complex_motion.intersection(wants)
    backdrop = None
    if simple and "rgb" in wants and (wants.get("ball") or wants.get("box")):
        backdrop = next((k for k in ("starfield", "ocean") if wants.get(k)), None)
    for key, setting in (("starfield", "space"), ("skyline", "city"), ("mountain_range", "mountain")):
        if not wants.get(key):
            continue
        pan = wants.get("pan")
        if key in failed:
            yield "semantic", json.dumps(["setting", setting])
        if key == backdrop or single_path:
            continue  # Keep the foreground and setting in one probe below.
        if pan and any(k in wants for k in ("paths", "tracks", "following", "orbit")):
            continue  # Both subjects and the camera share one group probe.
        pan_checks = {"camera_pan", "direction", "waypoints", "ball_hue_shape", "box_hue_shape"}
        if key == "starfield":
            pan_checks.update({size, "camera_tracking"})
            if studio:
                pan_checks.update(surface)
        if key in failed or (pan and failed & pan_checks):
            fields = {key: True}
            if pan:
                fields["pan"] = pan
                if key == "starfield":
                    if wants.get("tracking"):
                        fields["tracking"] = True
                    if fps and fps != 24:
                        fields["fps"] = fps
                    if studio:
                        fields.update(surface, studio=True)
                    if size in wants:
                        fields[size] = round(wants[size], 6)
                if "rgb" in wants and "direction" in wants:
                    fields.update(colors=[_probe_color(wants["rgb"])], box=bool(wants.get("box")),
                                  travel=wants["direction"])
            yield "balanced", json.dumps(fields, sort_keys=True)
    weather = wants.get("weather")
    weather_miss = weather and "falling_" + weather in failed
    if weather_miss:
        yield "semantic", json.dumps(["setting", weather])

    shape = "box_hue_shape" if wants.get("box") else "ball_hue_shape"
    # A bright subject can obscure particles or stars. Keep the setting,
    # foreground and measured rate together for these shots.
    single_setting = (weather or backdrop) and simple
    contextual = {size, "direction", "fixed_background"}
    if studio:
        contextual.update(surface)
    paired_moves = "tracks" in wants and "beats" not in wants
    if ((weather or backdrop) and fps and not paired_moves and not single_path
            and not {"bounce", "crossing", "collision"}.intersection(wants)
            and (weather_miss or backdrop in failed or shape in failed or (single_setting and failed & contextual))):
        fields = {backdrop: True} if backdrop else {"weather": weather, "colors": []}
        if "rgb" in wants and (wants.get("ball") or wants.get("box")):
            fields["colors"] = [_probe_color(wants["rgb"])]
            if wants.get("box"):
                fields["box"] = True
            if single_setting and "direction" in wants:
                fields["travel"] = wants["direction"]
            if single_setting and studio:
                fields.update(surface, studio=True)
            if single_setting and size in wants:
                fields[size] = round(wants[size], 6)
        if fps != 24:
            fields["fps"] = fps
        yield "balanced", json.dumps(fields, sort_keys=True)
    sized = (size in wants and "rgb" in wants and not wants.get("pan")
             and failed.intersection({size, shape, "direction"} | set(surface)))
    # Reproduce straight travel and studio appearance together. A static
    # retry cannot reveal a lost highlight during motion.
    moving_surface = (studio and surface and "direction" in wants and "rgb" in wants
                      and not {"pan", "bounce", "path"}.intersection(wants)
                      and failed.intersection({shape, "direction"} | set(surface)))
    if "bounce" in wants:
        impact = bool(wants.get("impacts") or wants.get("quieter"))
        silence = bool(wants.get("silence"))
        bounce_checks = {"ball_hue_shape", "diameter", "direction", "bounces", "bounce_timing", "fixed_background",
                         "audible_impacts", "impact_sync", "decreasing_energy", "silence"}
        if weather:
            bounce_checks.add("falling_" + weather)
        if (fps and wants.get("ball") and "rgb" in wants and not (impact and silence)
                and wants.get("direction") in (None, "left", "right")
                and not {"pan", "path"}.intersection(wants) and (studio or not surface)
                and failed.intersection(bounce_checks | set(surface))):
            fields = {"colors": [_probe_color(wants["rgb"])], "count": wants["bounce"],
                      "direction": wants.get("direction"), "fps": fps, "impact": impact,
                      "quieter": bool(wants.get("quieter")), "silence": silence}
            if studio:
                fields.update(surface, studio=True)
            if weather:
                fields["weather"] = weather
            if "diameter" in wants:
                fields["diameter"] = round(wants["diameter"], 6)
            if "bounce_times" in wants and plan.duration > 0:
                contacts = [round(min(t, plan.duration)*2*fps/plan.duration) for t in wants["bounce_times"]]
                anchors = [0, *contacts, 2*fps]
                if all(b-a >= 3 for a, b in zip(anchors, anchors[1:])):
                    fields["bounceFrames"] = contacts
                    yield "balanced", json.dumps(fields, sort_keys=True)
            elif "bounce_times" not in wants and "bounce_timing" not in checks:
                yield "balanced", json.dumps(fields, sort_keys=True)
    elif single_path:
        landscape = next((k for k in ("starfield", "ocean", "skyline", "mountain_range") if wants.get(k)), None)
        relevant = {"waypoints", shape, size, "camera_pan", "fixed_background", landscape} | set(surface)
        if fps and (weather_miss or failed.intersection(relevant)):
            fields = _probe_route(wants, plan.duration, 0., plan.duration, fps)
            if fields:
                if fps != 24:
                    fields["fps"] = fps
                if landscape:
                    fields[landscape] = True
                if weather:
                    fields["weather"] = weather
                if wants.get("pan"):
                    fields["pan"] = wants["pan"]
                elif wants.get("camera") and not landscape and (weather or not (size in wants or (studio and surface))):
                    fields["fixed"] = True
                fields["colors"] = [_probe_color(wants["rgb"])]
                if wants.get("box"):
                    fields["box"] = True
                if size in wants:
                    fields[size] = round(wants[size], 6)
                if studio:
                    fields.update(surface, studio=True)
                yield "balanced", json.dumps(fields, sort_keys=True)
    elif (sized or moving_surface) and not single_setting:
        fields = {"colors": [_probe_color(wants["rgb"])]}
        if sized:
            fields[size] = round(wants[size], 6)
        if wants.get("box"):
            fields["box"] = True
        if studio:
            fields.update(surface, studio=True)
        if "direction" in wants:
            fields["travel"] = wants["direction"]
        yield "balanced", json.dumps(fields, sort_keys=True)
    elif studio and not single_setting and not wants.get("pan") and failed.intersection(surface) and "rgb" in wants:
        if wants.get("box"):
            surface["box"] = True
        yield "balanced", json.dumps({**surface, "colors": [_probe_color(wants["rgb"])]}, sort_keys=True)
    group = _group_target(wants, failed, plan.duration, studio=studio, fps=fps)
    if group and (wants.get("mirror") or wants.get("face_pass")):
        if not studio or not studio.get("reflectors"):
            group = None
    if group:
        yield "balanced", group
    elif single_setting or single_path or ((sized or moving_surface) and "direction" in wants):
        pass  # The combined probe already includes travel.
    elif ("direction" in wants and "pan" not in wants and "bounce" not in wants and "path" not in wants
          and "rgb" in wants and (wants.get("ball") or wants.get("box"))
          and failed & {"direction", "ball_hue_shape", "box_hue_shape"}):
        yield "balanced", json.dumps({
            "travel": wants["direction"], "colors": [_probe_color(wants["rgb"])],
            "box": bool(wants.get("box")),
        }, sort_keys=True)
    if "unmeasured_prompt" in checks or any("ambiguous" in w.lower() for w in plan.warnings):
        yield "interpret", _fingerprint(prompt)
        from .origins import NARRATIVE_ORIGINS
        # A synthetic interpretation probe may use only public primitive values.
        for entry in plan.bindings:
            target = entry.get("target")
            if entry["domain"] not in ("semantic", "interpretation") or target not in ("setting", "theme"):
                continue
            value = entry.get("value")
            if value in NARRATIVE_ORIGINS[target + "s"]:
                yield "semantic", json.dumps([target, value])


def capture(prompt, plan, report):
    """Record the first comparable delivery and whether a pass holds for two more."""
    status = report.get("status")
    # Ambiguous playback or unsupported display geometry cannot establish recovery.
    checks = report.get("checks") or {}
    if any(checks.get(k, {}).get("status") == "unsupported"
           for k in ("video_streams", "audio_streams", "video_geometry")):
        return
    if not plan or status not in ("pass", "fail", "unsupported"):
        return

    def write(db, now):
        identity = [_fingerprint(prompt), float(plan.duration), plan.spec.render_engine]
        rate = report.get("fps", 24)
        if rate != 24:
            identity.append(float(rate))
        brief = _fingerprint(json.dumps(identity))
        # Advance existing streaks before opening new ones. Stop at the
        # first non-pass so another probe cannot share an active streak.
        db.execute("""UPDATE followups SET recovery=CASE
                WHEN ? != 'pass' THEN ?
                WHEN recovery='one' THEN 'two'
                ELSE 'sustained' END, updated=?
            WHERE brief=? AND recovery IN ('one','two')""", (status, status, now, brief))
        db.execute("""UPDATE followups SET delivery=?, recovery=?, updated=?
            WHERE brief=? AND probe IS NOT NULL AND delivery IS NULL""",
                   (status, "one" if status == "pass" else None, now, brief))
        # A fresh delivery supersedes failures that never reached a probe.
        db.execute("DELETE FROM followups WHERE brief=? AND probe IS NULL", (brief,))
        if status == "pass":
            return
        for role, target in sorted(set(_targets(prompt, plan, report))):
            db.execute("""INSERT INTO priorities VALUES (?,?,1,0,0,?,'pending')
                ON CONFLICT(role,target) DO UPDATE SET
                demand=MIN(100,demand+1), updated=excluded.updated,
                attempts=CASE WHEN outcome='hit' OR (attempts>=? AND ready<=excluded.updated)
                              THEN 0 ELSE attempts END,
                outcome=CASE WHEN outcome='hit' OR (attempts>=? AND ready<=excluded.updated)
                             THEN 'pending' ELSE outcome END""", (role, target, now, MAX_TRIES, MAX_TRIES))
            db.execute("""INSERT INTO followups(role,target,brief,baseline,updated)
                        VALUES (?,?,?,?,?)""", (role, target, brief, status, now))
        db.execute("""DELETE FROM priorities WHERE rowid IN
            (SELECT rowid FROM priorities ORDER BY outcome='hit', attempts>=?, updated DESC, demand DESC
             LIMIT -1 OFFSET ?)""", (MAX_TRIES, LIMIT))
        db.execute("""DELETE FROM followups WHERE probe IS NULL AND NOT EXISTS
            (SELECT 1 FROM priorities p WHERE p.role=followups.role AND p.target=followups.target)""")
        db.execute("""DELETE FROM followups WHERE rowid IN
            (SELECT rowid FROM followups ORDER BY updated DESC, rowid DESC LIMIT -1 OFFSET ?)""",
                   (LIMIT * 4,))
    _run(write)


def claim(role):
    """One atomic, expiring reservation. Count crashes against the retry budget."""
    def pick(db, now):
        row = db.execute("""SELECT * FROM priorities WHERE role=? AND attempts<? AND ready<=?
            AND outcome!='hit' ORDER BY demand*1.0/(attempts+1) DESC, updated, target LIMIT 1""",
                         (role, MAX_TRIES, now)).fetchone()
        if not row:
            return None
        cooldown = 86400 if row["attempts"] + 1 >= MAX_TRIES else 600
        db.execute("""UPDATE priorities SET attempts=attempts+1, ready=?, outcome='testing'
                   WHERE role=? AND target=?""", (now + cooldown, role, row["target"]))
        return row["target"]
    return _run(pick)


def _note_probe(db, role, target, outcome, now):
    db.execute("""UPDATE followups SET probe=?, updated=?
        WHERE role=? AND target=? AND delivery IS NULL""", (outcome, now, role, target))


def finish(role, target, hit, *, measured=True):
    def settle(db, now):
        result = "hit" if hit else "miss"
        changed = db.execute("""UPDATE priorities SET outcome=?, ready=MAX(ready,?) WHERE role=? AND target=?
                   AND outcome='testing'""", (result, now + 600, role, target))
        if changed.rowcount and measured:
            _note_probe(db, role, target, result, now)
    _run(settle)


def delivery_outcomes():
    """Local counts by baseline and latest probe. Never expose the brief fingerprint."""
    return _run(lambda db, _: [dict(row) for row in db.execute("""
        SELECT role, baseline, probe, COUNT(*) AS total,
               SUM(delivery IS NULL) AS awaiting,
               COUNT(delivery) AS measured,
               COUNT(*) FILTER (WHERE delivery='pass') AS passed,
               COUNT(*) FILTER (WHERE delivery='fail') AS failed,
               COUNT(*) FILTER (WHERE delivery='unsupported') AS unsupported
        FROM followups WHERE probe IS NOT NULL
        GROUP BY role, baseline, probe ORDER BY role, baseline, probe""")], [])


def recovery_outcomes():
    """Track three consecutive passes among cases whose first delivery passed."""
    return _run(lambda db, _: [dict(row) for row in db.execute("""
        SELECT role, baseline, probe, COUNT(*) AS total,
               SUM(recovery='one') AS one_pass,
               SUM(recovery='two') AS two_passes,
               SUM(recovery='sustained') AS sustained,
               SUM(recovery='fail') AS failed,
               SUM(recovery='unsupported') AS unsupported
        FROM followups WHERE recovery IS NOT NULL
        GROUP BY role, baseline, probe ORDER BY role, baseline, probe""")], [])


def priorities():
    return _run(lambda db, _: [dict(row) for row in db.execute(
        "SELECT * FROM priorities ORDER BY role,demand DESC,updated DESC")], [])


def prioritize_language(items, prompt_of):
    """Reorder only existing queue work. Never send extra prompts to the API."""
    weights = {row["target"]: row["demand"] for row in priorities()
               if row["role"] == "interpret" and row["outcome"] != "hit"}
    if not weights:
        return items
    return sorted(items, key=lambda item: -weights.get(_fingerprint(prompt_of(item) or ""), 0))


def language_processed(prompt):
    """Retire a priority only after its existing queue item was processed."""
    def settle(db, now):
        target = _fingerprint(prompt)
        changed = db.execute("""UPDATE priorities SET outcome='hit', ready=?
            WHERE role='interpret' AND target=? AND outcome!='hit'""", (now + 600, target))
        if changed.rowcount:
            _note_probe(db, "interpret", target, "processed", now)
    _run(settle)


def sound_targets(cells, limit, config=None):
    if not os.getenv("DISCOVERY_FEEDBACK_DIR") or limit < 1:
        return cells, None
    target = claim("sound")
    if target is None:
        # Keep most capacity for unexplored cells, reserving one for an
        # independent observation of a weak cell instead of replaying verified ones.
        from .sound_v2 import _load, UNREACHABLE_AFTER
        from .evidence import OBSERVED
        weak = [(int(row.get("attempts", 0)), int(row["ordinal"]))
                for row in _load(config)["entries"]
                if row.get("evidence_tier") == OBSERVED and row.get("count", 0) > 0
                and row.get("attempts", 0) < UNREACHABLE_AFTER]
        if not weak or (limit == 1 and cells):
            return cells, None
        ordinal = min(weak)[1]
    else:
        ordinal = int(target)
    return ([ordinal] + [c for c in cells if c != ordinal])[:limit], target


def sound_result(target, segments):
    if target is None:
        return
    key = K.sound_v2_ordinal_to_key(int(target))
    finish("sound", target, any(cell == key for cell, _ in K.sound_observations(segments)))


def semantic_probe(generated, avoid):
    if not generated:
        return generated, None
    target = claim("semantic")
    if target is None:
        return generated, None
    field, value = json.loads(target)
    label = value.replace("_", " ")
    for subject in ("A ball", "A moving circle", "A bright sphere"):
        phrase = f"{subject} in a {label} setting" if field == "setting" else f"{subject} with a theme of {label}"
        if phrase not in avoid and phrase not in generated:
            return [phrase, *generated[1:]], (phrase, target)
    finish("semantic", target, False, measured=False)
    return generated, None


def semantic_result(probe, prompt, instruction):
    if probe and prompt == probe[0]:
        field, value = json.loads(probe[1])
        finish("semantic", probe[1], getattr(instruction, field, None) == value)


def _route_prompt(fields, fps=24):
    if "direction" in fields and "path" not in fields:
        return "moves " + fields["direction"]
    points = [f"({x}%, {y}%)" for x, y in fields["path"]]
    for i, frame in enumerate(fields.get("viaFrames", []), 1):
        points[i] += f" at {frame / fps:.8f} seconds"
    verb = "curves" if fields.get("curve") else "moves"
    return verb + " from " + " via ".join(points[:-1]) + " to " + points[-1]


def _sound_names(ordinals):
    return dict(zip(dict.fromkeys(ordinals), _MIX_NAMES))


def _audio_cuts(fields):
    return [fields["cut"]] if "cut" in fields else fields.get("cuts", [])


def _probe_sides(fields):
    """Expand legacy single-side and handoff targets into per-phase routes."""
    if "nextSide" in fields:
        return [fields.get("side"), fields["nextSide"]]
    return fields.get("sides", [fields.get("side")]*len(fields["isolated"]))


def _probe_prompt(fields):
    if "colorSequence" in fields:
        colors = fields["colors"]
        parts = [f"A solid {colors[0]} frame."]
        directions = fields.get("directions", [None]*len(fields["colorSequence"]))
        for color, (start, length), direction in zip(colors[1:], fields["colorSequence"], directions, strict=True):
            verb = f"Wipe {direction}" if direction else "Dissolve" if length else "Cut"
            span = f" over {Decimal(str(length)):f} seconds" if length else ""
            parts.append(f"{verb} to solid {color} at {Decimal(str(start)):f} seconds{span}.")
        return " ".join(parts) + " No sound."
    if "edit" in fields:
        before, after = fields["colors"]
        start = Decimal(str(fields["start"]))
        span = f" over {fields['duration']} seconds" if fields["duration"] else ""
        return (f"A solid {before} frame. {fields['edit']} to solid {after} "
                f"at {start:f} seconds{span}. No sound.")
    pairing = next((k for k in _AUDIO_PROBES if k in fields), None)
    if pairing and pairing != "mono_mix":
        stereo = pairing == "stereo"
        ids = fields[pairing]
        cuts = _audio_cuts(fields)
        fps = fields.get("fps", 24)
        edges = [0, *cuts, 2*fps]
        if ((pairing == "single_sound" and cuts) or len(ids) > 12 or len(ids) != (2 if stereo else 1) * (len(cuts)+1)
                or any(b-a < 4 for a, b in zip(edges, edges[1:]))):
            raise ValueError("Invalid sound probe phase count")
        names = _sound_names(ids)
        cues = [f"sound named {names[o]}" for o in ids]
        if stereo:
            cues = [f"left channel: {left}, right channel: {right}" for left, right in zip(cues[::2], cues[1::2])]
        if "isolated" in fields:
            routes = _probe_sides(fields)
            if len(routes) != len(cues) or any(s not in ("left", "right") for s in routes):
                raise ValueError("Invalid probe channel")
            for i, side in enumerate(routes):
                if not i or side != routes[i-1]:
                    cues[i] = f"{side} channel only: {cues[i]}"
        changes = "".join(f", then at {cut/fps:.8f} seconds {cue}" for cut, cue in zip(cuts, cues[1:]))
        return f"{cues[0]}{changes}. A solid blue frame. No motion."
    if "mono_mix" in fields:
        count = len(fields["mono_mix"])
        if not 2 <= count <= K.MAX_MONO_LAYERS:
            raise ValueError("Expected two to six mono layers")
        cues = ", plus ".join(f"sound named {name}" for name in _MIX_NAMES[:count])
        return f"Mono mix: {cues}. A solid blue frame. No motion."
    measure = "box_width" if fields.get("box") else "diameter"
    if "weather" in fields and not fields["colors"]:
        return fields["weather"] + "."
    backdrop = next((k for k in ("starfield", "ocean") if fields.get(k) and fields.get("colors")), None)
    if (backdrop or ("weather" in fields and "group" not in fields) or "count" in fields
            or measure in fields or _SURFACE_CHECKS.intersection(fields)):
        finish = fields["finish"] + " " if "finish" in fields else ""
        cast = fields["light_cast"] + " " if "light_cast" in fields else ""
        softness = fields["shadow_softness"] + " " if "shadow_softness" in fields else ""
        light = f" {cast}{softness}light from the {fields['light_side']}." if "light_side" in fields else ""
        if "count" in fields:
            # Older desktop queues used a red ball for every bounce.
            color = fields.get("colors", ["red"])[0]
            count = {None: "", 1: " once", 2: " twice", 3: " three times"}[fields["count"]]
            prompt = f"A {finish}{color} ball bounces{count}"
            if fields["direction"]:
                prompt += f" to the {fields['direction']}"
            if "bounceFrames" in fields:
                prompt += " at " + ", ".join(f"{frame/fields['fps']:.8f}s" for frame in fields["bounceFrames"])
            if "weather" in fields:
                prompt += " in the " + fields["weather"]
            if fields["impact"]:
                prompt += " with " + ("progressively quieter " if fields["quieter"] else "") + "impact sounds"
            silent = " No sound." if fields.get("silence") else ""
            size = f" Diameter {100*fields['diameter']:.4f}% of frame width." if "diameter" in fields else ""
            return f"{prompt}.{size}{light} Fixed camera.{silent}"
        shape = "cube" if fields.get("box") else "ball"
        move = f" moves {fields['travel']}" if "travel" in fields else ""
        if "path" in fields:
            move = " " + _route_prompt(fields, fields.get("fps", 24))
        label = "Width" if fields.get("box") else "Diameter"
        size = f" {label} {100*fields[measure]:.4f}% of frame width." if measure in fields else ""
        setting = f" in the {fields['weather']}" if "weather" in fields else ""
        if backdrop:
            setting = " in space" if backdrop == "starfield" else " in the ocean"
        elif fields.get("skyline") or fields.get("mountain_range"):
            setting = " in a city setting" if fields.get("skyline") else " in a mountain setting"
        camera = " Fixed camera." if not setting or fields.get("studio") or backdrop or fields.get("fixed") else ""
        if fields.get("tracking"):
            camera = " Tracking camera."
        elif fields.get("pan"):
            camera = f" Camera pans {fields['pan']}."
        return f"A {finish}{fields['colors'][0]} {shape}{move}{setting}.{size}{light}{camera}"
    if fields.get("ocean"):
        return "Ocean. Fixed camera."
    if fields.get("starfield"):
        return f"Space. Camera pans {fields['pan']}." if fields.get("pan") else "Space. Fixed camera."
    if fields.get("skyline") or fields.get("mountain_range"):
        scene = "City" if fields.get("skyline") else "Mountain range"
        camera = f"Camera pans {fields['pan']}" if fields.get("pan") else "Fixed camera"
        if "travel" in fields or "path" in fields:
            shape = "cube" if fields.get("box") else "ball"
            action = _route_prompt(fields, fields.get("fps", 24)) if "path" in fields else f"moves {fields['travel']}"
            scene = f"A {fields['colors'][0]} {shape} {action} in a {scene.lower()} setting"
        return f"{scene}. {camera}."
    if "travel" in fields:
        shape = "box" if fields["box"] else "ball"
        return f"A {fields['colors'][0]} {shape} moves {fields['travel']}."
    if "path" in fields:
        shape = "box" if fields.get("box") else "ball"
        camera = " Fixed camera." if fields.get("fixed") else ""
        return f"A {fields['colors'][0]} {shape} {_route_prompt(fields, fields.get('fps', 24))}{camera}"
    kind = fields.get("group")
    fps = fields.get("fps", 24)
    colors = fields["colors"]
    shapes = ["box" if box else "ball" for box in fields.get("boxes", [False] * len(colors))]
    if kind == "face_pass":
        return f"A {colors[0]} ball passes in front of a mirror white cube. Fixed camera."
    geometry = f" with a radius of {100*fields['radius']:.4f}%" if "radius" in fields else ""
    if "startDegrees" in fields:
        # Keep small angles in decimal notation for the prompt grammar.
        geometry += f" starting at {Decimal(str(fields['startDegrees'])):f} degrees"
    if "orbitSeconds" in fields:
        start, end = fields["orbitSeconds"]
        geometry += f" from {start:.10f} seconds to {end:.10f} seconds"
    finishes = fields.get("finishes", {})
    if finishes:
        colors = [(finishes.get(f"finish_{i}", "") + " " + color).strip()
                  for i, color in enumerate(colors, 1)]
    if kind == "mirror_orbit":
        return (f"A {colors[0]} {shapes[0]} orbits a mirror white ball "
                f"{fields['turns']} times {fields['rotation']}{geometry}. Fixed camera.")
    if kind == "tracks" and "beats" in fields:
        names = ("Pip", "Dot", "Kit", "Sam", "Max", "Zoe")
        actors = [f'{color} {shape} named "{name}"' for color, shape, name in zip(colors, shapes, names)]
        intro = "A " + ", a ".join(actors[:-1]) + " and a " + actors[-1] + ". "
        actions = []
        windows = fields.get("windows", range(len(fields["beats"])))
        for i, (actor, direction) in enumerate(fields["beats"]):
            if i and windows[i] == windows[i-1]:
                actions.append(" while ")
            elif i:
                actions.append(f", then at {fields['cuts'][windows[i]-1]/fps:.8f} seconds ")
            actions.append(f'"{names[actor]}" moves {direction}')
        return intro + "".join(actions) + "."
    backdrop = f" in the {fields['weather']}" if "weather" in fields else ""
    if fields.get("landscape") == "ocean":
        backdrop = " in the ocean"
    silent = " No sound." if fields.get("silence") else ""
    if kind == "collision":
        sound = " with impact sounds" if len(colors) > 2 else " with an impact sound"
        if fields.get("quieter"):
            sound = " with progressively quieter impact sounds"
        contacts = fields.get("contacts", [None]*(len(colors)-1))
        prompt = f"A {colors[0]} ball"
        for i, color in enumerate(colors[1:]):
            prompt += (", which then" if i else "") + f" hits a {color} ball"
            if contacts[i] is not None:
                prompt += f" at {contacts[i]/fps:.8f} seconds"
        camera = " Fixed camera." if fields.get("fixed") else ""
        return prompt + (sound if fields["impact"] else "") + backdrop + "." + camera + silent
    first, second = colors
    left, right = shapes
    if fields.get("pan"):
        scene = {"skyline": "a city setting", "mountain_range": "a mountain setting",
                 "starfield": "space"}[fields["landscape"]]
        backdrop = f" in {scene}. Camera pans {fields['pan']}"
    appearance = ""
    if "lighting" in fields:
        light = fields["lighting"]
        cast = light["light_cast"] + " " if "light_cast" in light else ""
        softness = light["shadow_softness"] + " " if "shadow_softness" in light else ""
        appearance = f" {cast}{softness}light from the {light['light_side']}."
    if not fields.get("pan") and ("dimensions" in fields or appearance or finishes or fields.get("fixed")):
        appearance += " Fixed camera."
    if kind == "orbit":
        prompt = f"A {first} {left} orbits a {second} {right} {fields['turns']} times {fields['rotation']}{geometry}"
        return prompt + backdrop + "." + appearance
    if kind in ("tracks", "paths"):
        if kind == "paths":
            a, b = (_route_prompt(route, fields.get("fps", 24)) for route in fields["routes"])
        else:
            a, b = ("moves " + d for d in fields["directions"])
        link = "while" if fields["parallel"] else "then"
        if "frame" in fields:
            link += f" at {fields['frame'] / fields.get('fps', 24):.8f} seconds"
        prompt = f"A {first} {left} {a}, {link} a {second} {right} {b}"
        return prompt + backdrop + "." + appearance
    if kind in ("placement", "following"):
        direction = f" to the {fields['heading']}" if "heading" in fields else ""
        if fields.get("heading") in ("up", "down"):
            direction = " " + fields["heading"]
        relation = fields.get("position", "follows")
        spacing = f" with centers {100*fields['separation']:.4f}% apart" if "separation" in fields else ""
        brief = f"A {first} {left} {relation} a {second} {right}{direction}{spacing}"
        brief += backdrop + "."
        if "dimensions" in fields:
            sizes = fields["dimensions"]
            brief += (f" Diameter {100*sizes['diameter']:.4f}% of frame width."
                      f" Width {100*sizes['box_width']:.4f}% of frame width.")
        return brief + appearance
    if kind == "crossing":
        relation = "behind" if fields["front"] == 1 else "in front of"
        time = f" at {fields['crossingFrame']/fps:.8f} seconds" if "crossingFrame" in fields else ""
        route = f" from {fields['crossingRoute']}" if "crossingRoute" in fields else ""
        return f"A {first} {left} passes {relation} a {second} {right}{route}{time}{backdrop}.{appearance}{silent}"
    raise ValueError("Unknown group probe")


def _bounce_hit(fields, result, controls):
    """Require the same bounce and audio brief plus measured playback evidence."""
    request = result.get("bounceRequest") or {}
    if not request.get("rgb") or [_probe_color(request["rgb"])] != fields.get("colors", ["red"]):
        return False
    if any(request.get(k) != fields.get(k, False) for k in ("count", "direction", "impact", "quieter", "silence")):
        return False
    appearance = result.get("appearanceRequest") or {}
    if appearance.get("controls", {}) != controls:
        return False
    fps = fields.get("fps", 24)
    if result.get("fps") != fps or result.get("frames") != 2*fps:
        return False
    checks = result.get("checks", {})
    required = {"video_frames", "audio_duration", "fixed_background", "ball_hue_shape", "bounces"} | controls.keys()
    if (result.get("weatherRequest") or {}).get("setting") != fields.get("weather"):
        return False
    if "weather" in fields:
        required.add("falling_" + fields["weather"])
    if "diameter" in fields or "diameter" in checks:
        expected = checks.get("diameter", {}).get("expected")
        if not isinstance(expected, (int, float)) or round(expected, 6) != fields.get("diameter"):
            return False
        required.add("diameter")
    if checks.get("bounce_timing", {}).get("expected") != fields.get("bounceFrames"):
        return False
    if "bounceFrames" in fields:
        required.add("bounce_timing")
    if fields.get("direction"):
        required.add("direction")
    if fields.get("impact"):
        required.update(("audible_impacts", "impact_sync"))
    if fields.get("quieter"):
        required.add("decreasing_energy")
    if fields.get("silence"):
        required.add("silence")
    return all(checks.get(key, {}).get("status") == "pass" for key in required)


def _probe_hit(fields, result):
    if result.get("status") != "pass":
        return False
    checks = result.get("checks", {})
    if fields.get("group"):
        fps = fields.get("fps", 24)
        if (not isinstance(fps, int) or fps not in _AUDIO_RATES
                or result.get("fps") != fps or result.get("frames") != 2*fps
                or any(checks.get(k, {}).get("status") != "pass" for k in ("video_frames", "audio_duration"))):
            return False
    ocean_group = fields.get("landscape") == "ocean"
    if "oceanRequest" in result or fields.get("ocean") or ocean_group:
        request = result.get("oceanRequest") or {}
        if request.get("setting") != "ocean" or request.get("group") != fields.get("group"):
            return False
        if ocean_group:
            fps = fields.get("fps", 24)
            if (not fields.get("group") or result.get("fps") != fps or result.get("frames") != 2*fps
                    or request.get("boxes") != fields.get("boxes", [False]*len(fields["colors"]))
                    or [_probe_color(c) for c in request.get("colors", [])] != fields["colors"]):
                return False
        elif (not fields.get("ocean") or fields.get("group")
              or (request.get("rgb") is not None) != bool(fields.get("colors"))):
            return False
    if fields.get("ocean") and not fields.get("colors"):
        fps = fields["fps"]
        return (result.get("fps") == fps and result.get("frames") == 2*fps
                and all(checks.get(key, {}).get("status") == "pass"
                        for key in ("video_frames", "audio_duration", "ocean", "fixed_background")))
    space_group = fields.get("landscape") == "starfield"
    if "starfieldRequest" in result or ((space_group or fields.get("starfield")) and fields.get("pan")):
        sky = result.get("starfieldRequest") or {}
        if (not (space_group or fields.get("starfield")) or sky.get("setting") != "space"
                or sky.get("pan") != fields.get("pan")):
            return False
        if sky.get("tracking") != fields.get("tracking"):
            return False
        if fields.get("tracking") and checks.get("camera_tracking", {}).get("status") != "pass":
            return False
        if sky.get("group") != fields.get("group"):
            return False
        if space_group and (sky.get("boxes") != fields.get("boxes", [False, False])
                            or [_probe_color(c) for c in sky.get("colors", [])] != fields["colors"]):
            return False
        if not space_group and (sky.get("rgb") is not None) != bool(fields.get("colors")):
            return False
        if fields.get("pan"):
            fps = fields.get("fps", 24)
            if (result.get("fps") != fps or result.get("frames") != 2*fps
                    or any(checks.get(k, {}).get("status") != "pass" for k in ("video_frames", "audio_duration"))):
                return False
    if "colorSequence" in fields:
        required = ("video_frames", "audio_duration", "silence", "color_sequence",
                    "color_sequence_timing", "field_uniformity")
        if "directions" in fields:
            required += ("wipe_fields",)
        expected = checks.get("color_sequence", {}).get("expected") or {}
        return (all(checks.get(k, {}).get("status") == "pass" for k in required)
                and result.get("fps") == fields["fps"] and result.get("frames") == 2*fields["fps"]
                and expected.get("edits") == fields["colorSequence"]
                and expected.get("directions") == fields.get("directions")
                and [_probe_color(rgb) for rgb in expected.get("colors", [])] == fields["colors"])
    if "edit" in fields:
        wipe = fields["edit"].startswith("wipe ")
        spatial = "wipe_fields" if wipe else "field_uniformity"
        required = ("video_frames", "audio_duration", "silence", "color_edit", "color_edit_timing", spatial)
        if not all(checks.get(key, {}).get("status") == "pass" for key in required):
            return False
        timing = checks["color_edit_timing"].get("expected") or {}
        if wipe and timing.get("direction") != fields["edit"].split()[1]:
            return False
        edit = checks["color_edit"].get("expected") or {}
        return (result.get("fps") == fields["fps"] and result.get("frames") == 2*fields["fps"]
                and edit.get("start") == fields["start"] and edit.get("duration") == fields["duration"]
                and all(edit.get(k) is not None for k in ("from", "to"))
                and [_probe_color(edit[k]) for k in ("from", "to")] == fields["colors"])
    audio = {k: fields[k] for k in _AUDIO_PROBES if k in fields}
    if audio:
        if len(audio) != 1:
            return False
        mode, = audio
        if mode == "isolated":
            audio["sides"] = _probe_sides(fields)
        if result.get("soundRequest") != audio:
            return False
        fps = fields.get("fps", 24)
        if result.get("fps") != fps or result.get("frames") != 2*fps:
            return False
        required = {"audio_duration", "video_frames", "sound_continuity"}
        switches = {}
        cuts = _audio_cuts(fields)
        phases = range(1, len(cuts)+2)
        if "mono_mix" in fields:
            if cuts:
                return False
        elif len(fields[mode]) != len(phases)*(2 if mode == "stereo" else 1):
            return False
        if "isolated" in fields:
            required.update(("stereo_channels", "channel_isolation"))
        if "single_sound" in fields:
            if cuts or len(fields["single_sound"]) != 1:
                return False
            bins = K.decode_sound_v2_ordinal(fields["single_sound"][0])
            for field, value in zip(K.SOUND_V2_FIELDS, bins):
                name = "sound_" + field
                if checks.get(name, {}).get("expected", {}).get("bin") != value:
                    return False
                required.add(name)
            required.update(("sound_cell", "sound_window"))
        elif "isolated" in fields and not cuts:
            required.update(("sound_cell", "sound_window"))
        elif "sequence" in fields or "isolated" in fields:
            required.update(f"sound_phase_{i}" for i in phases)
            for i, cut in enumerate(cuts, 1):
                switches["sound_switch" if len(cuts) == 1 else f"sound_switch_{i}"] = cut
        elif "stereo" in fields and cuts:
            required.add("stereo_channels")
            required.update(f"sound_{s}_{i}" for s in ("left", "right", "overlap") for i in phases)
            ids = fields["stereo"]
            for i, cut in enumerate(cuts, 1):
                for j, side in enumerate(("left", "right")):
                    if ids[2*i+j-2] != ids[2*i+j]:
                        switches[f"sound_{side}_switch_{i}"] = cut
        elif "stereo" in fields:
            required.update(("stereo_channels", "sound_left", "sound_right", "sound_overlap"))
        else:
            required.update(("mono_channels", "sound_mix", "sound_band_coverage", "sound_tone_isolation",
                             "sound_layer_continuity"))
            required.update(f"sound_layer_{i+1}" for i in range(len(fields["mono_mix"])))
        return (all(checks.get(k, {}).get("status") == "pass" for k in required | switches.keys())
                and all(checks[k].get("expected", {}).get("frame") == cut for k, cut in switches.items()))
    if "path" in fields or "routes" in fields:
        request = result.get("routeRequest") or {}
        routes = fields.get("routes", [{k: fields[k] for k in ("path", "curve", "viaFrames") if k in fields}])
        boxes = fields.get("boxes", [bool(fields.get("box"))]*len(routes))
        fps = fields.get("fps", 24)
        setting = next((k for k in ("starfield", "ocean", "skyline", "mountain_range") if fields.get(k)),
                       fields.get("landscape") or fields.get("weather"))
        if (result.get("frames") != 2*fps or result.get("fps") != fps or request.get("routes") != routes
                or request.get("setting") != setting or request.get("pan") != fields.get("pan")
                or (fields.get("fixed") and checks.get("fixed_background", {}).get("status") != "pass")
                or any(checks.get(k, {}).get("status") != "pass" for k in ("video_frames", "audio_duration"))
                or request.get("parallel") != fields.get("parallel") or request.get("frame") != fields.get("frame")
                or request.get("boxes") != boxes
                or [_probe_color(rgb) for rgb in request.get("colors", [])] != fields["colors"]):
            return False
    elif "routeRequest" in result:
        return False
    surface = _SURFACE_CHECKS.intersection(fields)
    controls = {**{k: fields[k] for k in surface}, **fields.get("lighting", {}), **fields.get("finishes", {})}
    if "count" in fields:
        return _bounce_hit(fields, result, controls)
    if (space_group or ocean_group) and (result.get("appearanceRequest") or {}).get("controls", {}) != controls:
        return False
    if controls:
        request = result.get("appearanceRequest") or {}
        count = len(fields["colors"]) + int(fields.get("group") == "mirror_orbit")
        boxes = fields.get("boxes", [bool(fields.get("box"))]*count)
        timed = fields.get("group") or any(k in fields for k in ("weather", "starfield", "ocean", "path"))
        fps = fields.get("fps", 24) if timed else 24
        if (result.get("fps") != fps or result.get("frames") != 2*fps
                or request.get("controls") != controls or request.get("boxes") != boxes
                or [_probe_color(rgb) for rgb in request.get("colors", [])] != fields["colors"]):
            return False
    measure = "box_width" if fields.get("box") else "diameter"
    backdrop = next((k for k in ("starfield", "ocean") if fields.get(k) and fields.get("colors")), None)
    if backdrop or ("weather" in fields and "group" not in fields):
        request = result.get((backdrop or "weather") + "Request") or {}
        expected = fields.get("weather", "ocean" if backdrop == "ocean" else "space")
        colors = [_probe_color(request["rgb"])] if request.get("rgb") is not None else []
        fps = fields.get("fps", 24)
        if (result.get("fps") != fps or result.get("frames") != 2*fps
                or request.get("setting") != expected or colors != fields["colors"]
                or request.get("box") != bool(fields.get("box"))
                or request.get("direction") != fields.get("travel")):
            return False
        setting = backdrop or "falling_" + fields["weather"]
        required = {setting, "video_frames", "audio_duration"}
        if backdrop:
            required.add("camera_pan" if fields.get("pan") else "fixed_background")
        if "path" in fields:
            required.add("waypoints")
        if fields.get("studio"):
            if (result.get("appearanceRequest") or {}).get("controls", {}) != controls:
                return False
            required.update(controls, {"camera_pan" if fields.get("pan") else "fixed_background"})
        if colors:
            required.add("box_hue_shape" if fields.get("box") else "ball_hue_shape")
        if "travel" in fields:
            required.add("direction")
        if measure in fields or measure in checks:
            expected = checks.get(measure, {}).get("expected")
            if not isinstance(expected, (int, float)) or round(expected, 6) != fields.get(measure):
                return False
            required.add(measure)
        return all(checks.get(name, {}).get("status") == "pass" for name in required)
    if surface or measure in fields:
        if measure in fields:
            expected = checks.get(measure, {}).get("expected")
            if not isinstance(expected, (int, float)) or round(expected, 6) != fields[measure]:
                return False
            surface.add(measure)
        if checks.get("direction", {}).get("expected") != fields.get("travel"):
            return False
        if "travel" in fields:
            surface.add("direction")
        if "path" in fields:
            surface.add("waypoints")
        shape = "box_hue_shape" if fields.get("box") else "ball_hue_shape"
        surface.update(k for k in ("skyline", "mountain_range") if fields.get(k))
        camera = "camera_pan" if fields.get("pan") else "fixed_background"
        return all(checks.get(k, {}).get("status") == "pass"
                   for k in surface | {shape, camera})
    for setting in ("starfield", "skyline", "mountain_range"):
        if fields.get(setting):
            camera = "camera_pan" if fields.get("pan") else "fixed_background"
            required = {setting, camera}
            if "travel" in fields or "path" in fields:
                required.add("waypoints" if "path" in fields else "direction")
                required.add("box_hue_shape" if fields.get("box") else "ball_hue_shape")
            return all(checks.get(k, {}).get("status") == "pass" for k in required)
    if "path" in fields or "travel" in fields:
        shape = "box_hue_shape" if fields.get("box") else "ball_hue_shape"
        motion = "waypoints" if "path" in fields else "direction"
        return all(checks.get(k, {}).get("status") == "pass" for k in (shape, motion))
    kind = fields.get("group")
    if kind is None:
        return False
    required = _group_checks(kind, len(fields["colors"]), fields.get("windows", ()), fields.get("routes", ()))
    if ocean_group:
        required = required | {"ocean", "fixed_background", "video_frames", "audio_duration"}
        if kind == "orbit" and (checks.get("orbit_turns", {}).get("expected") != fields["turns"]
                                or checks.get("orbit_direction", {}).get("expected") != fields["rotation"]):
            return False
    if kind == "tracks" and "beats" in fields:
        request = result.get("beatRequest") or {}
        timing = checks.get("motion_timing", {}).get("expected")
        if (not isinstance(timing, dict) or timing.get("handoffFrames") != fields["cuts"]
                or request.get("beats") != fields["beats"]
                or request.get("windows") != fields.get("windows", list(range(len(fields["beats"]))))
                or request.get("boxes") != fields.get("boxes", [False]*len(fields["colors"]))
                or [_probe_color(c) for c in request.get("colors", [])] != fields["colors"]):
            return False
    if kind == "tracks" and "beats" not in fields:
        fps = fields.get("fps", 24)
        request = result.get("trackRequest") or {}
        if (result.get("fps") != fps or result.get("frames") != 2*fps
                or request.get("directions") != fields["directions"]
                or request.get("parallel") != fields["parallel"]
                or request.get("pan") != fields.get("pan") or request.get("weather") != fields.get("weather")
                or request.get("boxes") != fields.get("boxes", [False, False])
                or [_probe_color(c) for c in request.get("colors", [])] != fields["colors"]):
            return False
        required = required | {"video_frames", "audio_duration"}
        if "weather" in fields:
            required = required | {"falling_" + fields["weather"]}
        if fields.get("fixed"):
            required = required | {"fixed_background"}
        if not fields["parallel"]:
            timing = checks.get("motion_timing", {}).get("expected")
            if not isinstance(timing, dict) or timing.get("handoffFrame") != fields.get("frame", fps):
                return False
    if kind in ("tracks", "paths", "following", "orbit") and fields.get("pan"):
        required = required | {"camera_pan", fields["landscape"]}
    if kind in ("orbit", "mirror_orbit") and "radius" in fields:
        expected = checks.get("orbit_distance", {}).get("expected")
        if not isinstance(expected, (int, float)) or round(expected, 6) != fields["radius"]:
            return False
        required = required | {"orbit_distance"}
    if kind in ("orbit", "mirror_orbit") and "orbitSeconds" in fields:
        if checks.get("orbit_timing", {}).get("expected") != fields["orbitSeconds"]:
            return False
        required = required | {"orbit_timing"}
    if kind in ("orbit", "mirror_orbit") and "startDegrees" in fields:
        if checks.get("orbit_start", {}).get("expected") != fields["startDegrees"]:
            return False
        required = required | {"orbit_start"}
    if kind in _STUDIO_PROBES:
        required = required | {"fixed_background"}
    camera = "camera_pan" if fields.get("pan") else "fixed_background"
    if "finishes" in fields:
        required = required | fields["finishes"].keys() | {camera}
    if "lighting" in fields:
        required = required | fields["lighting"].keys() | {camera}
    if kind in ("placement", "following"):
        for key, value in fields.get("dimensions", {}).items():
            expected = checks.get(key, {}).get("expected")
            if not isinstance(expected, (float, int)) or round(expected, 6) != value:
                return False
            required = required | {key, "fixed_background"}
        if kind == "placement" and checks.get("relative_position", {}).get("expected") != fields["position"]:
            return False
        if "heading" in fields and checks.get("follow_motion", {}).get("expected") != fields["heading"]:
            return False
        if "separation" in fields:
            spacing = "position_spacing" if kind == "placement" else "follow_spacing"
            required = required | {spacing}
            expected = checks.get(spacing, {}).get("expected")
            if not isinstance(expected, (float, int)) or round(expected, 6) != fields["separation"]:
                return False
    if kind in ("crossing", "collision"):
        request = result.get("interactionRequest") or {}
        if (request.get("group") != kind or request.get("boxes") != fields.get("boxes", [False]*len(fields["colors"]))
                or [_probe_color(c) for c in request.get("colors", [])] != fields["colors"]
                or request.get("ocean") != ocean_group or request.get("weather") != fields.get("weather")
                or any(request.get(k) != fields.get(k) for k in ("front", "crossingRoute", "crossingFrame", "contacts"))
                or any(request.get(k, False) != fields.get(k, False) for k in ("impact", "quieter", "silence", "fixed"))):
            return False
        if fields.get("weather"):
            required = required | {"falling_" + fields["weather"]}
        for key, name in (("fixed", "fixed_background"), ("silence", "silence"), ("quieter", "decreasing_energy")):
            if fields.get(key):
                required = required | {name}
    if kind == "crossing" and "crossingRoute" in fields:
        if checks.get("crossing_direction", {}).get("expected") != fields["crossingRoute"]:
            return False
        required = required | {"crossing_direction"}
    if kind == "crossing" and "crossingFrame" in fields:
        if checks.get("crossing_timing", {}).get("expected") != fields["crossingFrame"]:
            return False
        required = required | {"crossing_timing"}
    if kind == "collision" and "contacts" in fields:
        if checks.get("contact_timing", {}).get("expected") != fields["contacts"]:
            return False
        required = required | {"contact_timing"}
    if kind == "collision" and not fields["impact"]:
        required = required - {"audible_impacts", "impact_sync"}
    return all(checks.get(name, {}).get("status") == "pass" for name in required)


def balanced_probe(cycle):
    """Run a small isolated temporal probe, outside publication and registry writes."""
    if cycle % 8 or os.getenv("D1_BUDGET_NAME") != "balanced":
        return
    target = claim("balanced")
    if target is None:
        return
    try:
        import tempfile
        from ..pipeline import generate_full_video
        from ..procedural.generator import ProceduralVideoGenerator

        fields = json.loads(target)
        fps = fields.get("fps", 24)
        if not isinstance(fps, int) or fps not in _AUDIO_RATES:
            finish("balanced", target, False, measured=False)
            return
        prompt = _probe_prompt(fields)
        with tempfile.TemporaryDirectory(prefix="motion-probe-") as root:
            cfg = {"generation_mode": "production", "feedback_probe": True,
                   "output": {"dir": str(Path(root) / "output"), "width": 256, "height": 144, "fps": fps},
                   "render": {"engine": "procedural"}}
            mirror = fields.get("group") in _STUDIO_PROBES
            surface = _SURFACE_CHECKS.intersection(fields)
            if mirror or surface or fields.get("studio"):
                cfg["render"] = {"engine": "photoreal", "upgrade_resolution": False}
            pairing = next((k for k in _AUDIO_PROBES if k in fields), None)
            if pairing:
                cfg["registry_mappings"] = [
                    dict(domain="sound", key=K.sound_v2_ordinal_to_key(ordinal), name=name)
                    for ordinal, name in _sound_names(fields[pairing]).items()]
            for color in fields.get("colors", []):
                if color.startswith("#"):
                    r, g, b = bytes.fromhex(color[1:])
                    cfg.setdefault("registry_mappings", []).append(
                        dict(domain="color", key="probe-" + color[1:], r=r, g=g, b=b))
            generator = ProceduralVideoGenerator(config=cfg)
            plan = generator.prepare(prompt, 2, seed=cycle)
            if pairing:
                keys = [b["key"] for b in plan.bindings if b["domain"] == "sound"]
                mode = "frame" if pairing == "single_sound" else pairing
                if plan.spec.sound_pairing != mode or keys != [K.sound_v2_ordinal_to_key(o) for o in fields[pairing]]:
                    finish("balanced", target, False, measured=False)
                    return
            studio = plan.spec.instance.get("studio") or {}
            if (mirror and not studio.get("reflectors")) or ((surface or fields.get("studio")) and not studio):
                finish("balanced", target, False)
                return
            generate_full_video(prompt, 2, generator=generator, config=cfg, output_path=Path(root) / "test.mp4")
            result = generator.last_verification or {}
            hit = _probe_hit(fields, result)
            finish("balanced", target, hit)
            motion = next((k for k in ("path", "travel", "starfield", "skyline", "mountain_range", "ocean")
                           if k in fields), "bounce")
            measure = "box_width" if fields.get("box") else "diameter"
            kind = (pairing or ("color_sequence" if "colorSequence" in fields else fields.get("edit")) or fields.get("group") or fields.get("weather")
                    or (measure if measure in fields else motion))
            logger.info("Balanced %s probe %s", kind, "hit" if hit else "miss")
    except Exception:
        logger.exception("Skipped local temporal probe")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--outcomes", action="store_const", dest="summary", const=delivery_outcomes,
                      help="Summarize first production deliveries after probes")
    view.add_argument("--recovery", action="store_const", dest="summary", const=recovery_outcomes,
                      help="Check whether a first pass held for two more deliveries")
    parser.set_defaults(summary=priorities)
    print(json.dumps(parser.parse_args().summary(), indent=2))
