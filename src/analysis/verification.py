"""Measure the delivered file. No scene graph, animation curves or scheduled events are evidence."""
from __future__ import annotations

import json
import logging
import re
import subprocess
from collections import deque
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import imageio_ffmpeg
import numpy as np

from ..knowledge.blend_depth import COLOR_ORIGIN_PRIMITIVES
from ..audio.features import CELL_SAMPLE_RATE, FFT_MAX, has_cell_signal, measure_audio_frame
from ..audio.timing import inspect_audio
from ..media_streams import MultipleStreamsError
from ..knowledge.keyspace import (
    MAX_MONO_LAYERS, SOUND_V2_BAND_EDGES, SOUND_V2_FIELDS, SOUND_V2_RADICES, SOUND_V2_ZCR_EDGES, broadband_mix,
    shared_tone_groups,
    sound_v2_amp_range, sound_v2_bins, sound_v2_ordinal,
)
from .reflection import aligned_reflection, neutral_disk, neutral_face, face_sample, check_face_pass
from .skyline import check_pan, covered_peak, lit_skyline, pan_offset, ridge_peaks
from .ocean import sky_drift, water_view, wave_motion
from .starfield import persistent_stars, star_centers, star_pan_offset
from .weather import falling, particles
from .video_timing import MAX_FPS, MAX_SECONDS, PROBE_FRAMES, VideoGeometryError, inspect_video

VERSION = "motion.verification.v1"
RATE = CELL_SAMPLE_RATE
COLORS = dict(COLOR_ORIGIN_PRIMITIVES)
COUNTS = {"once": 1, "twice": 2, "one": 1, "two": 2, "three": 3, "1": 1, "2": 2, "3": 3}


def _distinct_hues(colors):
    """Every pair of hue masks must be disjoint even if luminance differs."""
    if any(np.ptp(c) < 32 for c in colors):
        return False
    hues = [(np.asarray(c) - min(c)) / np.ptp(c) for c in colors]
    return all(np.max(np.abs(a - b)) > 2 * .31 for a, b in combinations(hues, 2))


def _separate_subjects(colors, boxes):
    """Every role needs a unique combination of color and geometry."""
    roles = {(tuple(color), box) for color, box in zip(colors, boxes)}
    return len(roles) == len(colors) and _distinct_hues(set(map(tuple, colors)))


def _color_terms(text, bindings):
    """Protect multiword aliases from the motion grammar. Literal RGB takes precedence."""
    terms = dict(COLORS)
    aliases = {}
    for binding in bindings:
        if binding.get("domain") != "color":
            continue
        name = (binding.get("name") or "").lower()
        rgb = binding.get("rgb")
        if name and name not in COLORS and name in text:
            valid = (isinstance(rgb, (list, tuple)) and len(rgb) == 3
                     and all(type(c) in (int, float) and 0 <= c <= 255 for c in rgb))
            aliases.setdefault(name, set()).add(tuple(rgb) if valid else None)
    names = sorted(aliases, key=len, reverse=True)
    issues = set()
    patterns = [r"#[a-f0-9]{6}", r"rgb(?:\s+\d{1,3}){3}", *map(re.escape, names)]
    prefix = "registrycolor"
    while prefix in text:
        prefix += "x"

    def replace(match):
        label = match[0]
        if re.fullmatch(r"#[a-f0-9]{6}", label):
            rgb = tuple(bytes.fromhex(label[1:]))
        elif re.fullmatch(r"rgb(?:\s+\d{1,3}){3}", label):
            rgb = tuple(map(int, label.split()[1:]))
        else:
            choices = aliases[label]
            if None in choices:
                issues.add("invalid_rgb")
                return "invalidcolor"
            if len(choices) != 1:
                issues.add("ambiguous_color")
                return "ambiguouscolor"
            rgb = next(iter(choices))
        if not all(isinstance(c, (int, float)) and 0 <= c <= 255 for c in rgb):
            issues.add("invalid_rgb")
            return "invalidcolor"
        key = f"{prefix}{len(terms)}"
        terms[key] = rgb
        return key

    text = re.sub(r"(?<!\w)(?:" + "|".join(patterns) + r")(?!\w)", replace, text)
    return text, terms, sorted(issues)


_SHAPE = r"ball|sphere|circle|box|cube|square|block"
_TRAVEL = {"left": (0, -1), "right": (0, 1), "up": (1, -1), "down": (1, 1)}


def _pair_boxes(match):
    return [match[key] in ("box", "cube", "square", "block") for key in ("shape1", "shape2")]


def _resolve_subjects(text, palette, terms, wants, unsupported):
    """Resolve named subjects directly from the brief, without planner identities."""
    actor = (rf'(?:a |the )?((?:{palette}) (?:{_SHAPE})) '
             r'(?:named|called) ["“]([a-z][a-z0-9_-]{0,31})["”]')
    intro = re.match(rf"\s*{actor}(?:(?:,\s*(?:and\s+)?|\s+and\s+){actor}){{1,5}}\s*[.:]\s*", text)
    if not intro:
        return text
    declarations = re.findall(actor, intro[0])
    names = {name: description for description, name in declarations}
    if len(names) != len(declarations):
        return text
    indices = {name: i for i, name in enumerate(names)}
    actions = text[intro.end():]
    refs = re.findall(r'["“]([\w-]+)["”]', actions)
    if 3 <= len(refs) <= 6 and set(refs) == set(names):
        if len(refs) == len(names) and re.search(r"\b(?:hits|strikes|collides with|bumps into)\b", actions):
            return re.sub(r'["“]([\w-]+)["”]', lambda m: names[m[1]], actions)
        beat = (r'["“]([\w-]+)["”]\s+(?:moves?|slides?|rolls?)\s+'
                r'(?:to (?:the )?)?(left|right|up|down)\b')
        moves = list(re.finditer(beat, actions))
        links = [re.fullmatch(r"\s*,?\s+(?:(?:and )?then(?: at (\d+(?:\.\d+)?)\s*(?:s|seconds?))?|(while|as))\s+",
                              actions[a.end():b.start()]) for a, b in zip(moves, moves[1:])]
        if len(moves) != len(refs) or moves[0].start() or not all(links):
            return text
        handoffs, windows = [], [0]
        for link in links:
            if not link[2]:
                handoffs.append(float(link[1]) if link[1] else None)
            windows.append(len(handoffs))
        if len(set(zip(windows, refs))) != len(refs):
            # Two simultaneous instructions for one actor have no single direction.
            return text
        subjects = [name.split() for name in names.values()]
        colors = [terms[hue] for hue, _ in subjects]
        boxes = [shape in ("box", "cube", "square", "block") for _, shape in subjects]
        if not _separate_subjects(colors, boxes):
            unsupported.append("indistinct_subjects")
        else:
            wants.update(tracks=colors, pair_boxes=boxes,
                         beats=[(indices[m[1]], m[2]) for m in moves],
                         handoffs=handoffs, windows=windows)
        return actions[moves[-1].end():]
    if len(refs) != 2 or set(refs) != set(names):
        return text
    return re.sub(r'["“]([\w-]+)["”]', lambda m: names[m[1]], actions)


def _requirements(prompt, bindings):
    """Extract explicit requirements independently. Only registry values come from the plan."""
    text = prompt.lower()
    wants = {}
    unsupported = []

    def take(pattern):
        nonlocal text
        found = re.search(r"\b(?:" + pattern + r")\b", text)
        if found:
            text = text[:found.start()] + " " + text[found.end():]
        return found

    cue = r"(?:sound named|sound of|audio of)\s+"
    cue_count = len(re.findall(r"\b" + cue, text))
    cues = []
    if cue_count:
        aliases = {}
        for binding in bindings:
            recipe = binding.get("recipe") or {}
            label = (binding.get("text") or "").strip().lower()
            if (label and binding.get("domain") == "sound" and isinstance(recipe, dict)
                    and recipe.get("space") == "sound.L1"):
                bins = recipe.get("bins")
                if not isinstance(bins, dict) or not all(
                    type(bins.get(k)) is int and 0 <= bins[k] < size
                    for k, size in zip(SOUND_V2_FIELDS, SOUND_V2_RADICES)
                ):
                    bins = None
                aliases.setdefault(label, []).append(bins)
        # Read the complete name from the brief before looking up its bins.
        # A rejected cue must not leak visual instructions into the scene.
        pattern = rf"\b{cue}((?:[^,;!?.]|\.(?=\w))+)"
        cues = list(re.finditer(pattern, text))
        labels = [m[1].strip() for m in cues]
        if (len(cues) != cue_count or cue_count > 12
                or any(k not in aliases or None in aliases[k] for k in labels)):
            unsupported.append("sound_sequence" if cue_count > 1 else "named_sound")
            text = re.sub(pattern, " ", text)
            cues = []
    isolated = re.search(r"\b(left|right) channel only\s*:\s*$", text[:cues[0].start()]) if cues else None
    if cue_count > 1 and cues:
        changes = [re.fullmatch(r"\s*,\s*then at (\d+(?:\.\d+)?)\s*(?:s|seconds?)\s+(?:with (?:the )?)?",
                                text[a.end():b.start()]) for a, b in zip(cues, cues[1:])]
        # A returning label can have multiple bindings. Only accept a
        # consistent recipe and never infer order or timing from the plan.
        cells = [aliases[label][0] for label in labels]
        left = re.search(r"\bleft channel\s*:\s*$", text[:cues[0].start()]) if cues else None
        mix = re.search(r"\bmono mix\s*:\s*$", text[:cues[0].start()]) if cues else None
        if mix:
            changes = []
            valid = (2 <= len(cues) <= MAX_MONO_LAYERS
                     and all(re.fullmatch(r"\s*,\s*plus\s+", text[a.end():b.start()])
                             for a, b in zip(cues, cues[1:]))
                     and (broadband_mix(cells) or all(c["flat"] == 0 and c["amp"] > 0
                                                       and 2 <= c["band"] <= 6 for c in cells))
                     and shared_tone_groups(cells) is not None)
        elif isolated:
            changes = [re.fullmatch(r"\s*,\s*then at (\d+(?:\.\d+)?)\s*(?:s|seconds?)\s+"
                                    r"(?:(left|right) channel only\s*:\s*)?(?:with (?:the )?)?",
                                    text[a.end():b.start()]) for a, b in zip(cues, cues[1:])]
            sides = [isolated[1]]
            for change in changes:
                sides.append(change[2] if change and change[2] else sides[-1])
            phases = list(zip(cells, sides))
            valid = all(a != b for a, b in zip(phases, phases[1:]))
        elif left:
            links = [text[a.end():b.start()] for a, b in zip(cues, cues[1:])]
            changes = [re.fullmatch(r"\s*,\s*then at (\d+(?:\.\d+)?)\s*(?:s|seconds?)\s+left channel\s*:\s*", link)
                       for link in links[1::2]]
            pairs = list(zip(cells[::2], cells[1::2]))
            valid = (len(cells) % 2 == 0 and all(a != b for a, b in pairs)
                     and all(re.fullmatch(r"\s*,\s*right channel\s*:\s*", link) for link in links[::2])
                     and all(a != b for a, b in zip(pairs, pairs[1:])))
        else:
            valid = all(a != b for a, b in zip(cells, cells[1:]))
        if (valid and all(changes)
                and all(len(aliases[k]) <= labels.count(k) and all(v == aliases[k][0] for v in aliases[k])
                        for k in set(labels))):
            if mix:
                wants["mono_mix"] = cells
            elif left:
                wants["stereo"] = [dict(left=a, right=b) for a, b in pairs]
            else:
                wants["sound_cells"] = cells
            wants["sound_times"] = [float(m[1]) for m in changes]
            if isolated and len(set(sides)) > 1:
                wants["sound_sides"] = sides
        else:
            unsupported.append("sound_sequence")
        text = text[:(isolated or mix or left or cues[0]).start()] + " " + text[cues[-1].end():]
    elif cue_count == 1 and cues:
        choices = aliases[labels[0]]
        if len(choices) == 1:
            wants["acoustics"] = choices[0]
        else:
            unsupported.append("ambiguous_sound")
        text = text[:(isolated or cues[0]).start()] + " " + text[cues[0].end():]
    if isolated and ("acoustics" in wants or "sound_cells" in wants):
        wants["isolated"] = isolated[1]
    text, terms, issues = _color_terms(text, bindings)
    if issues:
        # Never treat the only remaining recognizable color as the missing actor.
        return wants, unsupported + issues
    palette = "|".join(terms)
    text = _resolve_subjects(text, palette, terms, wants, unsupported)
    if re.search(r'\b(?:ball|circle|sphere|box|cube|square|block)\s+(?:named|called)\s+["“]', text):
        unsupported.append("named_subjects")
        text = re.sub(r'["“][\w-]+["”]', " ", text)
    if take(r"no (?:audio|sound|music or sound)|silent|silence|without (?:any )?(?:sound|audio)|muted audio"):
        wants["silence"] = True
    if take(r"(?:keep (?:the )?)?camera (?:is |stays |remains )?(?:still|locked|fixed|static|stationary)|"
            r"(?:fixed|locked|static|stationary) camera|no camera movement"):
        wants["camera"] = True
    # Parse each complete cue from the original brief, independent of scene actions.
    fields = re.split(r"[.,]\s*(?=(?:cut|dissolve|wipe \w+) to solid )", text.strip(" .,!"))
    first = re.fullmatch(rf"(?:a |an )?solid ({palette}) frame", fields[0])
    if len(fields) > 2 and first:
        before = terms[first[1]]
        edits, directions = [], []
        for step in fields[1:]:
            cue = re.fullmatch(rf"(cut|dissolve|wipe (?:left|right|up|down)) to solid ({palette}) at (\d+(?:\.\d+)?)\s*(?:seconds?|s)"
                               r"(?: over (\d+(?:\.\d+)?)\s*(?:seconds?|s))?", step)
            if not cue or len(edits) >= 6 or (cue[1] == "cut") != (cue[4] is None):
                unsupported.append("color_sequence")
                return wants, unsupported
            after, start, length = terms[cue[2]], float(cue[3]), float(cue[4] or 0)
            if ((cue[4] and not length) or max(abs(a-b) for a, b in zip(before, after)) < 32
                    or start <= (edits[-1][2] + edits[-1][3] if edits else 0)):
                unsupported.append("color_sequence")
                return wants, unsupported
            directions.append(cue[1].partition(" ")[2] or None)
            edits.append((before, after, start, length))
            before = after
        wants["color_sequence"] = edits
        if any(directions):
            wants["sequence_wipes"] = directions
        if wants.pop("camera", False):
            unsupported.append("camera_on_solid")
        return wants, unsupported
    edit = re.fullmatch(
        rf"(?:a |an )?solid ({palette}) frame[.,]\s*(cut|dissolve|wipe (?:up|down|left|right)) to solid ({palette}) "
        r"at (\d+(?:\.\d+)?)\s*(?:seconds?|s)(?: over (\d+(?:\.\d+)?)\s*(?:seconds?|s))?",
        text.strip(" .,!"))
    if edit:
        before, after = terms[edit[1]], terms[edit[3]]
        if (edit[2] == "cut") != (edit[5] is None) or (edit[5] and not float(edit[5])):
            unsupported.append("edit_duration")
        elif max(abs(a-b) for a, b in zip(before, after)) < 32:
            unsupported.append("indistinct_colors")
        else:
            wants["color_edit"] = (before, after, float(edit[4]), float(edit[5] or 0))
            if edit[2].startswith("wipe "):
                wants["wipe"] = edit[2].split()[1]
        if wants.pop("camera", False):
            unsupported.append("camera_on_solid")
        return wants, unsupported
    if take(r"no motion|no movement|motionless|still|static"):
        wants["still"] = True
    settings = {"rain": "rain", "snow": "snow", "space": "space", "outer space": "space", "starfield": "space"}
    settings.update(dict.fromkeys(("ocean", "sea", "ocean waves", "sea waves"), "ocean"))
    settings.update({"city": "city", "city skyline": "city"})
    settings.update(dict.fromkeys(("mountain", "mountains", "mountain range"), "mountain"))
    conflicts = set()
    for binding in bindings:
        if binding.get("domain") in ("semantic", "interpretation") and binding.get("target") == "setting":
            label = binding.get("text", "").lower()
            if label and binding.get("value") in ("rain", "snow", "space", "city", "mountain", "ocean"):
                if settings.setdefault(label, binding["value"]) != binding["value"]:
                    conflicts.add(label)
    choices = "|".join(map(re.escape, sorted(settings, key=len, reverse=True)))
    # A recognized impact cue does not describe the setting. Keep the
    # guard for unrelated audio such as "rain sounds" and negated scenery.
    setting_context = re.sub(
        r"\bwith (?:an? )?(?:(?:progressively|gradually|successively) )?(?:quieter )?"
        r"(?:synchroni[sz]ed )?(?:impact|bounce|thump) sounds?\b", " ", text)
    if not re.search(r"\b(?:no|without|avoid|sound|audio|sounds|music)\b", setting_context):
        setting = take(rf"(?:in (?:(?:a|the) )?)?({choices})(?: setting)?")
        if setting:
            if re.search(rf"\b(?:{choices})\b", text):
                unsupported.append("multiple_settings")
            elif setting[1] in conflicts:
                unsupported.append("ambiguous_setting")
            elif settings[setting[1]] == "ocean":
                wants["ocean"] = True
            elif settings[setting[1]] == "space":
                wants["starfield"] = True
            elif settings[setting[1]] == "city":
                wants["skyline"] = True
            elif settings[setting[1]] == "mountain":
                wants["mountain_range"] = True
            else:
                wants["weather"] = settings[setting[1]]
    tracking = take(r"tracking camera|follow the (ball|sphere|cube|box)") if wants.get("starfield") else None
    pan = take(r"(?:camera pans?|pan the camera) (?:to (?:the )?)?(left|right)")
    if pan:
        if wants.get("camera") or not (wants.get("skyline") or wants.get("mountain_range") or wants.get("starfield")):
            unsupported.append("camera_pan")
        else:
            wants["pan"] = pan[1]
    first = rf"(?P<hue1>{palette})\s+(?P<shape1>{_SHAPE})"
    article = r"(?:(?:an?|the) )?"
    subject = rf"(?P<hue2>{palette})\s+(?P<shape2>{_SHAPE})"
    second = article + subject
    surface = r"matte|glossy|polished"
    first_surface = rf"(?:(?P<finish1>{surface}) )?{first}"
    second_surface = rf"{article}(?:(?P<finish2>{surface}) )?{subject}"
    move = r"\s+(?:moves?|slides?|rolls?)\s+(?:to (?:the )?)?"
    link = (r"\s*,?\s+(?:(?:and )?then(?: at (?P<time>\d+(?:\.\d+)?)\s*(?:s|seconds?))?"
            r"|(?P<parallel>while|as))\s+")
    # Parse percentages and optional absolute times directly from the brief.
    coord = r"\d{1,3}(?:\.\d+)?\s*%"
    point = rf"\(\s*{coord}\s*,\s*{coord}\s*\)"
    via = rf"\s*,?\s*via\s*{point}(?:\s+at\s+(\d+(?:\.\d+)?)\s*(?:s|seconds?)\b)?"
    route = (rf"\b(?:moves?|slides?|travels?|curves?)\s+from\s*{point}"
             rf"(?:{via}){{0,10}}\s*,?\s*to\s*{point}(?!\s+at\b)")

    def read_path(clause):
        values = [float(n) / 100 for n in re.findall(r"(\d+(?:\.\d+)?)\s*%", clause)]
        if max(values) > 1:
            return None
        result = {"path": list(zip(values[::2], values[1::2]))}
        if clause.startswith("curve"):
            if len(result["path"]) < 3:
                return None
            result["curve"] = True
        arrivals = [float(m[1]) if m[1] else None for m in re.finditer(via, clause)]
        if any(t is not None for t in arrivals):
            result["arrivals"] = arrivals
        return result

    def action(i):
        return rf"(?:\s+(?P<path{i}>{route})|{move}(?P<dir{i}>left|right|up|down)\b)"

    pair = re.search(rf"\b{first_surface}{action(1)}{link}{second_surface}{action(2)}", text)
    paths = pair and (pair["path1"] or pair["path2"])
    if pair:
        text = text[:pair.start()] + " " + text[pair.end():]
        colors = [terms[pair["hue1"]], terms[pair["hue2"]]]
        if not _separate_subjects(colors, _pair_boxes(pair)):
            unsupported.append("indistinct_subjects")
        else:
            wants["pair_boxes"] = _pair_boxes(pair)
            wants["parallel"] = bool(pair["parallel"])
            wants["boundary"] = float(pair["time"]) if pair["time"] else None
            if paths:
                routes = [read_path(pair[f"path{i}"]) if pair[f"path{i}"] else {"direction": pair[f"dir{i}"]}
                          for i in (1, 2)]
                if all(routes):
                    wants.update(paths=colors, routes=routes)
                else:
                    unsupported.append("path_sequence")
            else:
                wants["tracks"] = colors
                wants["directions"] = [pair["dir1"], pair["dir2"]]
    strike = r"(?:hits|strikes|collides with|bumps into) (?:(?:an?|the) )?"
    sphere = rf"({palette}) (?:ball|sphere)"
    impact_target = sphere + r"(?: at (\d+(?:\.\d+)?)\s*(?:s|seconds?)\b)?"
    link = rf",? which (?:then )?{strike}{impact_target}"
    collision = take(rf"{sphere} {strike}{impact_target}" + f"(?:{link})?"*4)
    face_pass = take(rf"({palette}) (?:ball|sphere|circle) passes in front of {article}mirror white (?:cube|box|block)")
    crossing = take(rf"{first} passes (?P<relation>behind|in front of) {second}"
                    r"(?: from (?P<route>left to right|right to left|top to bottom|bottom to top))?"
                    r"(?: at (?P<when>\d+(?:\.\d+)?)\s*(?:s|seconds?))?")
    following = take(rf"{first_surface} follows {second_surface}(?: (?:to (?:the )?)?(?P<heading>left|right|up|down))?"
                     r"(?: with cent(?:er|re)s (?P<gap>\d+(?:\.\d+)?)\s*% apart)?")
    placement = take(rf"{first_surface} (?:is )?(?:to the )?(?P<position>left of|right of|above|below) {second_surface}"
                     r"(?: with cent(?:er|re)s (?P<gap>\d+(?:\.\d+)?)\s*% apart)?")
    rotation_word = r"(?:counter[- ]?|anti[- ]?)?clockwise"
    target = rf"{article}(?:(?P<mirror>mirror )|(?P<finish2>{surface}) )?{subject}"
    orbit = take(rf"{first_surface} orbits (?:(?P<rotation>{rotation_word}) )?(?:around )?{target}")
    if sum(bool(m) for m in (collision, pair, crossing, following, placement, orbit, face_pass, wants.get("beats"))) > 1:
        unsupported.append("multiple_interactions")
        wants.pop("tracks", None)
        wants.pop("paths", None)
    elif face_pass:
        if np.ptp(terms[face_pass[1]]) >= 32:
            wants["face_pass"] = [terms[face_pass[1]]]
        else:
            unsupported.append("indistinct_subjects")
    elif orbit:
        colors = [terms[orbit["hue1"]], terms[orbit["hue2"]]]
        boxes = _pair_boxes(orbit)
        mirror = orbit["mirror"] and not boxes[1] and orbit["hue2"] == "white" and np.ptp(colors[0]) >= 32
        count = take(r"once|twice|(?:one|two|three|four|five|six|\d+(?:\.\d+)?) (?:times?|turns?)")
        token = count[0].split()[0] if count else "once"
        turns = {**COUNTS, "four": 4, "five": 5, "six": 6, "4": 4, "5": 5, "6": 6}.get(token)
        radius = re.search(r"\bwith (?:a )?radius (?:of )?(-?\d+(?:\.\d+)?)\s*%(?!\w)", text)
        if radius:
            text = text[:radius.start()] + " " + text[radius.end():]
            if 20 <= float(radius[1]) <= 36:
                wants["orbit_distance"] = float(radius[1])/100
            else:
                unsupported.append("orbit_distance")
        if re.search(r"\bstarting at\b", text):
            start = re.search(r"\bstarting at (\d+(?:\.\d+)?)\s*(?:degrees?\b|°(?!\w))", text)
            if start and float(start[1]) < 360 and len(re.findall(r"\bstarting at\b", text)) == 1:
                wants["orbit_start"] = float(start[1])
                text = text[:start.start()] + " " + text[start.end():]
            else:
                unsupported.append("orbit_start")
        window = take(r"from\s+(\d+(?:\.\d+)?)\s*(?:s|seconds?)\s+to\s+(\d+(?:\.\d+)?)\s*(?:s|seconds?)")
        if window:
            wants["orbit_window"] = [float(window[1]), float(window[2])]
        suffix = take(rotation_word)
        rotation = orbit["rotation"] or (suffix[0] if suffix else None)
        if not turns or (orbit["rotation"] and suffix):
            unsupported.append("orbit_instruction")
        elif mirror or (not orbit["mirror"] and _separate_subjects(colors, boxes)):
            wants["pair_boxes"] = boxes
            wants["orbit"] = colors[:1] if mirror else colors
            if mirror:
                wants["mirror"] = True
            wants["turns"] = turns
            wants["rotation"] = "counterclockwise" if rotation and rotation != "clockwise" else rotation
        else:
            unsupported.append("indistinct_subjects")
    elif following or placement:
        match = following or placement
        colors = [terms[match["hue1"]], terms[match["hue2"]]]
        if not _separate_subjects(colors, _pair_boxes(match)):
            unsupported.append("indistinct_subjects")
        else:
            if following:
                wants.update(following=colors, heading=following["heading"])
            else:
                wants.update(placement=colors, position=placement["position"])
            wants["pair_boxes"] = _pair_boxes(match)
            if match["gap"]:
                wants["separation"] = float(match["gap"])/100
    elif crossing:
        colors = [terms[crossing["hue1"]], terms[crossing["hue2"]]]
        if _distinct_hues(colors):
            wants["crossing"] = colors
            wants["pair_boxes"] = _pair_boxes(crossing)
            wants["front"] = 1 if crossing["relation"] == "behind" else 0
            if crossing["route"]:
                wants["crossing_route"] = crossing["route"]
            if crossing["when"]:
                wants["crossing_time"] = float(crossing["when"])
        else:
            unsupported.append("indistinct_subjects")
    elif collision:
        groups = collision.groups()
        contacts = [(terms[color], float(t) if t else None)
                    for color, t in zip(groups[1::2], groups[2::2]) if color]
        wants["collision"] = [terms[groups[0]], *(color for color, _ in contacts)]
        if any(t is not None for _, t in contacts):
            wants["contact_times"] = [t for _, t in contacts]
        if not _distinct_hues(wants["collision"]):
            unsupported.append("indistinct_subjects")
            del wants["collision"]
    surface_pair = "beats" not in wants and any(
        k in wants for k in ("placement", "following", "orbit", "tracks", "paths"))
    if surface_pair:
        match = following or placement or orbit or pair
        for i in (1, 2):
            if match[f"finish{i}"]:
                wants[f"finish_{i}"] = match[f"finish{i}"]
    single = re.search(route, text)
    if single:
        text = text[:single.start()] + " " + text[single.end():]
        requested = read_path(single[0])
        if not requested or paths or re.search(r"\b(?:then|while|via)\b", text):
            unsupported.append("path_sequence")
        else:
            wants.update(requested)
    direction = take(r"(?:(?:moves?|slides?|rolls?) )?(?:from )?(?:left to right|right to left)|"
                     r"(?:moves?|slides?|rolls?) (?:to (?:the )?)?(?:right|left|up|down)|"
                     r"to (?:the )?(?:right|left)|rightward|leftward")
    if direction:
        wants["direction"] = direction[0].removesuffix("ward").split()[-1]
    stamp = r"\d+(?:\.\d+)?\s*(?:seconds?|s)"
    bounce = take(r"bounc(?:e|es|ing)(?: (once|twice|(?:one|two|three|[123]) times?))?"
                  rf"(?:\s+at\s+({stamp}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+){stamp})*))?")
    if bounce:
        wants["bounce"] = COUNTS.get((bounce[1] or "").split(" ")[0])
        if bounce[2]:
            stamps = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", bounce[2])]
            if len(stamps) != wants["bounce"] or not all(np.isfinite(stamps)):
                unsupported.append("bounce_timing")
            else:
                wants["bounce_times"] = stamps
    if take(r"(?:(?:progressively|gradually|successively) )?quieter(?: (?:on|with) each (?:bounce|impact))?"):
        wants["quieter"] = True
    if take(r"(?:synchroni[sz]ed )?(?:impacts?|bounce|thump)(?: sounds?| audio| sfx)?|sound on each bounce"):
        wants["impacts"] = True
    if take(r"solid|uniform|flat"):
        wants["solid"] = True
    if take(r"ball|circle|sphere"):
        wants["ball"] = True
    elif take(r"box|cube|square|block"):
        wants["box"] = True
    if "ball" in wants or "box" in wants or (surface_pair and not wants.get("mirror")):
        light = take(r"((?:(?:warm|cool|soft|hard) ){0,2})light(?:ing)? from (?:the )?(left|right)")
        if light:
            wants["light_side"] = light[2]
            for word in light[1].split():
                key = "light_cast" if word in ("warm", "cool") else "shadow_softness"
                if key in wants:
                    unsupported.append("conflicting_light")
                    wants.pop(key)
                else:
                    wants[key] = word
    color = take(palette)
    if color:
        wants["rgb"] = list(terms[color[0]])
    mixed = ("placement" in wants or "following" in wants) and sum(wants["pair_boxes"]) == 1
    if wants.get("box") or mixed:
        width = take(r"width (?:of )?(\d+(?:\.\d+)?)\s*% of (?:the )?frame width")
        if width:
            value = float(width[1])/100
            if .10 <= value <= .26 and "bounce" not in wants:
                wants["box_width"] = value
            else:
                unsupported.append("box_width")
    if wants.get("ball") or mixed:
        diameter = take(r"diameter (?:of )?(\d+(?:\.\d+)?)\s*% of (?:the )?frame width")
        if diameter:
            value = float(diameter[1])/100
            if .10 <= value <= .26:
                wants["diameter"] = value
            else:
                unsupported.append("ball_diameter")
    if mixed and ("diameter" in wants) != ("box_width" in wants):
        unsupported.append("incomplete_pair_dimensions")
    if wants.get("ball") or wants.get("box"):
        finish = take(r"matte|glossy|polished")
        if finish:
            wants["finish"] = finish[0]
    subject = "ball" in wants or "box" in wants
    if tracking:
        target = tracking[1]
        if (not subject or "rgb" not in wants or wants.get("direction") not in _TRAVEL
                or (target and (target in ("box", "cube")) != bool(wants.get("box")))
                or pan or "camera" in wants or "bounce" in wants or "path" in wants):
            unsupported.append("camera_tracking")
        else:
            wants.update(tracking=True, pan=wants["direction"])
    if "rgb" in wants and not subject and "solid" not in wants:
        unsupported.append("color_target")
    if not subject and any(k in wants for k in ("direction", "bounce", "path")):
        unsupported.append("subject_tracking")
    if subject and "solid" in wants:
        unsupported.append("multiple_targets")
    if "solid" in wants:
        take(r"frame|screen|background")
    residue = re.sub(r"\b(?:a|an|the|and|with|that|it|is|keep|make|show|please|producing)\b", " ", text)
    if re.search(r"\w", residue) or not wants:
        unsupported.append("unmeasured_prompt")
    if "placement" in wants and any(k in wants for k in ("direction", "bounce", "path", "ball", "box")):
        unsupported.append("placement_motion")
    if "named_subjects" in unsupported:
        for key in ("ball", "box", "rgb", "tracks", "paths", "placement", "following", "crossing", "collision", "camera", "orbit", "mirror"):
            wants.pop(key, None)
    if "indistinct_subjects" in unsupported or "path_sequence" in unsupported:
        # Untracked foreground motion cannot be evidence of a camera move.
        wants.pop("camera", None)
    if "pan" in wants:
        group = any(k in wants for k in ("mirror", "beats", "placement", "crossing", "collision", "face_pass"))
        group |= "following" in wants and ("diameter" in wants or "box_width" in wants)
        simple_move = ("rgb" in wants and "bounce" not in wants
                       and ("direction" in wants or "path" in wants))
        if group or (subject and not simple_move) or "indistinct_subjects" in unsupported:
            wants.pop("pan")
            unsupported.append("camera_pan")
    if wants.get("starfield") or wants.get("ocean"):
        # There is no neutral floor for measuring cast or penumbra.
        for control in ("light_cast", "shadow_softness"):
            if control in wants:
                wants.pop(control)
                unsupported.append(control)
    return wants, unsupported


def _hue_pixels(frame, hue):
    """Keep partial silhouettes for measuring occlusion, even when no disk fits."""
    chroma = frame - frame.min(axis=2, keepdims=True)
    strength = chroma.max(axis=2)
    mask = strength > 18
    y, x = np.nonzero(mask)
    if x.size < 16:
        return x[:0], y[:0]
    selected = np.max(np.abs(chroma[y, x] - strength[y, x, None] * hue), axis=1) <= strength[y, x] * .31
    if selected.any():
        # A faint reflection can share the hue but has far less chroma
        # than the object. Scale this threshold to the decoded scene.
        selected &= strength[y, x] >= .28 * np.percentile(strength[y[selected], x[selected]], 90)
    y, x = y[selected], x[selected]
    # Require a local majority to suppress codec speckle and thin outlines.
    mask.fill(False)
    mask[y, x] = True
    padded = np.pad(mask, 1)
    support = sum(padded[y + i, x + j].astype(np.uint8) for i in range(3) for j in range(3))
    return x[support >= 5], y[support >= 5]


def _ellipse_support(x, y):
    """Check whether an apparently angular patch is a tilted, filled disk."""
    if len(x) < 100:
        return False
    # Whiten the pixel coordinates. For a uniform ellipse, squared
    # distances in this coordinate system are uniform from 0 to 4.
    u, v = x - x.mean(), y - y.mean()
    xx, yy, xy = np.mean(u*u), np.mean(v*v), np.mean(u*v)
    det = xx*yy - xy*xy
    if det <= 0:
        return False
    radius2 = (yy*u*u - 2*xy*u*v + xx*v*v) / det
    center, edge, tail = np.percentile(radius2, [25, 95, 99])
    return .85 <= center <= 1.15 and 3.6 <= edge <= 4 and tail <= 4.35


def _patch(frame, pixels, *, box=False, filtered_bands=False, core_box=None, lit=False):
    """Locate a compact colored silhouette and distinguish its projected shape."""
    x, y = pixels
    if x.size < 16:
        return None
    # Reject isolated matching pixels in textured scenery, without consulting
    # the planned location. A disk's median radius is about .71 of its radius.
    distances = np.hypot(x - np.median(x), y - np.median(y))
    core = distances <= 1.85 * np.median(distances)
    x, y = x[core], y[core]
    left, top = int(x.min()), int(y.min())
    width, height = int(np.ptp(x)) + 1, int(np.ptp(y)) + 1
    fill = len(x) / (width * height)
    if not .001 <= len(x) / (frame.size // 3) <= .45:
        return None
    # Projected boxes retain colored corners beyond the inscribed ellipse,
    # including when a rotated face or specular highlight reduces coverage.
    dx = np.abs((x - left + .5) / width - .5)
    dy = np.abs((y - top + .5) / height - .5)
    corner_pixels = (dx > .36) & (dy > .36)
    corners = np.mean(corner_pixels)
    outside = np.mean(dx*dx + dy*dy > .25)
    angular = corners >= .02 and outside >= .085
    # A two-column chroma loss leaves too few corner samples on a small
    # illuminated face. Require a fuller silhouette and stronger edges.
    compact = lit and min(width, height) >= 22 and fill >= .85 and outside >= .10
    if not angular and outside >= .09 and fill >= .75 and (min(width, height) >= 24 or compact):
        # A tilted box may lose corners and one edge to chroma compression.
        # Look for a long vertical edge within three pixels of the silhouette.
        columns = np.bincount(x-left)
        edge = max(columns[:4].max(), columns[-4:].max()) >= .70*height
        # A dim face may be only partly saturated. Require a sharp rise
        # into the other face before accepting its lower fill fraction.
        angular = edge and (fill >= .78 or (corners >= .015 and np.abs(np.diff(columns)).max() >= .6*height))
    if core_box is not None:
        angular = core_box
    elif angular and outside < .14 and _ellipse_support(x, y):
        # Uneven illumination can tilt the visible hue footprint. The
        # axis-aligned bounding box alone then invents two corners.
        angular = False
    if angular and filtered_bands:
        # A band tangent to a disk can truncate one side. Require corners
        # on opposite sides of both axes before calling the result a box.
        quadrants = (x > left + width/2).astype(int) + 2 * (y > top + height/2)
        occupied = set(quadrants[corner_pixels])
        angular = {0, 3} <= occupied or {1, 2} <= occupied
    if box:
        if not (angular and fill >= .56 and .45 <= width / height <= 2.2):
            return None
        return ((left + (width-1)/2) / frame.shape[1], (top + (height-1)/2) / frame.shape[0],
                (left, top, width, height))
    max_fill = .95 if core_box is not None else .91
    if angular or not (.42 <= fill <= max_fill and .68 <= width / height <= 1.45):
        return None
    return (float(x.mean()) / frame.shape[1], float(y.mean()) / frame.shape[0],
            (left, top, width, height))


def _disk_rim(point, x, y):
    """Include a measured chroma fringe around a confirmed small core."""
    left, top, width, height = point[2]
    outer_left, outer_top = int(x.min()), int(y.min())
    outer_width, outer_height = int(np.ptp(x))+1, int(np.ptp(y))+1
    # A single 4:2:0 sample spans two pixels. A distant speck or a
    # broad low-saturation halo must not enlarge the detected ball.
    if not (width <= outer_width <= width+2 and height <= outer_height <= height+2
            and .7 <= outer_width/outer_height <= 1.3
            and .65 <= len(x)/(outer_width*outer_height) <= .89):
        return point
    for axis, start in ((x, outer_left), (y, outer_top)):
        counts = np.bincount(axis-start)
        if min(counts[0], counts[-1]) < 2 or np.any(counts == 0):
            return point
    return point[0], point[1], (outer_left, outer_top, outer_width, outer_height)


def _contrast_disk(frame, pixels):
    """Separate a saturated disk from water of similar hue or a bleeding rim."""
    x, y = pixels
    strength = np.ptp(frame[y, x], axis=1)
    peak = strength.max()
    backdrop = len(x) > frame.shape[0]*frame.shape[1]*.05
    if backdrop:
        floor = np.percentile(strength, 90)
        if peak < 1.4*floor:
            return None
        levels = [floor + f*(peak-floor) for f in (.1, .15, .2, .25, .3, .35, .4)]
    else:
        levels = [.5*peak, .55*peak, .6*peak]
    for level in levels:
        keep = strength >= level
        if keep.sum() < 64:
            break
        point = _patch(frame, (x[keep], y[keep]))
        if not point:
            continue
        # Chroma subsampling can square off a tiny disk's inner contour.
        # Require a filled, concentric core at a second, higher threshold.
        left, top, width, height = point[2]
        inner = strength >= level + .25*(peak-level)
        u = x[inner] - left - (width-1)/2
        v = y[inner] - top - (height-1)/2
        if (len(u) >= .4*width*height and abs(u.mean()) <= .12*width and abs(v.mean()) <= .12*height
                and np.count_nonzero((abs(u) <= width/4) & (abs(v) <= height/4)) >= .18*width*height):
            return point if backdrop else _disk_rim(point, x, y)
    return None


def _contact_disk(frame, pixels, neighbors):
    """Recover a clipped hue rim only beside another detected ball."""
    x, y = pixels
    if x.size < 100:
        return None
    h, w = frame.shape[:2]
    width, height = int(np.ptp(x))+1, int(np.ptp(y))+1
    if not (.7 <= width/height <= 1.3 and .65 <= x.size/(width*height) <= .89):
        return None
    cx, cy = float(x.mean()), float(y.mean())
    if not any(p and abs(p[1]*h-cy) <= .25*height
               and abs(abs(p[0]*w-cx) - (width+p[2][2])/2) <= .2*width for p in neighbors):
        return None
    # Require two filled, concentric cores in the actual frame. A
    # missing ball cannot be supplied by interpolation between frames.
    strength = np.ptp(frame[y, x], axis=1)
    for fraction in (.55, .60):
        keep = strength >= fraction*strength.max()
        u, v = x[keep], y[keep]
        if (len(u) < .6*len(x) or abs(u.mean()-cx) > .15*width or abs(v.mean()-cy) > .15*height
                or not _disk_outline(u, v)):
            return None
    return cx/w, cy/h, (int(x.min()), int(y.min()), width, height)


def _confirmed_contacts(paired, retries):
    """Require direct observations of the same ball on both sides of a retry."""
    for i, actor in retries:
        group, width = paired[i]
        point = group[actor]
        for j in (i-1, i+1):
            if j < 0 or j >= len(paired) or (j, actor) in retries:
                group[actor] = None
                break
            other = paired[j][0][actor]
            size = point[2][2]
            if (not other or abs(other[0]-point[0])*width > .5*size
                    or abs(other[1]-point[1]) > .025 or abs(other[2][2]-size) > .25*size):
                group[actor] = None
                break
    return [(group, width) for group, width in paired if all(group)]


def _strong_subject(frame, x, y, strength, box):
    upper, peak = np.percentile(strength, [90, 99])
    strong = strength >= .34 * peak
    candidate = None
    if strong.sum() < x.size / 2:
        candidate = _patch(frame, (x[strong], y[strong]), box=box)
    if not candidate and peak >= 1.4 * upper:
        # A small saturated object can share its hue with much of the
        # landscape. Separate the upper tail and require a filled center.
        strong = strength >= upper + .25 * (peak-upper)
        candidate = _patch(frame, (x[strong], y[strong]), box=box)
        if not candidate and not box:
            # A cool cast can leave a ragged blue rim around a blue disk.
            # Retry deeper in the chroma tail only for a filled ellipse.
            for fraction in (.4, .48, .7):
                strong = strength >= upper + fraction * (peak-upper)
                if strong.sum() >= 100 and _disk_outline(x[strong], y[strong]):
                    candidate = _patch(frame, (x[strong], y[strong]))
                    if candidate:
                        break
        if candidate:
            left, top, width, height = candidate[2]
            core = (abs(x-left-(width-1)/2) <= .25*width) & (abs(y-top-(height-1)/2) <= .25*height)
            if np.count_nonzero(core & strong) < .2*width*height:
                return None
    if not candidate:
        return None
    # Require a distinct boundary against the surrounding matching pixels.
    cx, cy, (_, _, width, height) = candidate
    distance = np.hypot((x - cx*frame.shape[1]) / width, (y - cy*frame.shape[0]) / height)
    inside = strength[(distance < .45) & strong]
    outside = strength[(distance > .65) & (distance < 1)]
    if inside.size and outside.size and np.median(inside) > 1.6 * np.median(outside):
        return candidate
    return None


def _brightness_subject(frame, x, y, strength, box):
    """Find a brighter or darker silhouette against similarly colored scenery."""
    rgb = frame[y, x].astype(np.float32)
    luma = .299 * rgb[:, 0] + .587 * rgb[:, 1] + .114 * rgb[:, 2]
    delta = luma - np.median(luma)
    cutoff = max(24., 4 * np.median(np.abs(delta)))
    distinct = np.abs(delta) >= cutoff
    count = np.count_nonzero(distinct)
    if count < 16 or count > .25 * len(x):
        return None
    candidate = _patch(frame, (x[distinct], y[distinct]), box=box)
    if not candidate:
        return None
    cx, cy, (_, _, width, height) = candidate
    dx = (x - cx * frame.shape[1]) / width
    dy = (y - cy * frame.shape[0]) / height
    distance = np.hypot(dx, dy)
    core = distance < .4
    ring = (distance > .72) & (distance < .95)
    if not core.any() or not ring.any() or distinct[core].mean() < .9:
        return None
    # Demand similar chroma and a consistent lightness step around the
    # silhouette. Reject stripes, open edges and hollow rings.
    ratio = np.median(strength[core]) / np.median(strength[ring])
    if not .75 <= ratio <= 1.33:
        return None
    sectors = np.floor(np.arctan2(dy[ring], dx[ring]) * 4 / np.pi).astype(int) % 8
    background = luma[ring]
    center = np.median(luma[core])
    sign = np.sign(center - np.median(background))
    for i in range(8):
        nearby = background[sectors == i]
        if len(nearby) < 3 or sign * (center - np.median(nearby)) < 24:
            return None
    return candidate


def _component_runs(x, y):
    """Label connected horizontal runs in a row-ordered hue mask."""
    if not len(x):
        return None
    # Join horizontal runs that overlap in adjacent rows. Bound the work on
    # heavily fragmented masks independently of native render resolution.
    starts = np.r_[0, 1 + np.flatnonzero((np.diff(x) != 1) | (np.diff(y) != 0))]
    if len(starts) > 2048:
        return None
    ends = np.r_[starts[1:], len(x)]
    left, right, rows = x[starts].tolist(), x[ends-1].tolist(), y[starts].tolist()
    parent = list(range(len(starts)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    prev = 0
    for i, row in enumerate(rows):
        while rows[prev] < row-1 or (rows[prev] == row-1 and right[prev] < left[i]):
            prev += 1
        j = prev
        while rows[j] == row-1 and left[j] <= right[i]:
            parent[root(i)] = root(j)
            j += 1
    labels = np.asarray([root(i) for i in range(len(starts))])
    sizes = np.bincount(labels, weights=ends-starts)
    return labels, ends-starts, sizes


def _shape_pair(frame, pixels, shapes):
    """Assign two separate silhouettes by geometry alone, before measuring motion."""
    x, y = pixels
    if x.size >= .45*frame.shape[0]*frame.shape[1]:
        # A dim backdrop can share both actors' hue. Only split off a
        # clearly more saturated upper tail of the decoded mask.
        strength = np.ptp(frame[y, x], axis=1)
        upper, peak = np.percentile(strength, [90, 99])
        if peak >= 1.4*upper:
            strong = strength >= upper + .25*(peak-upper)
            x, y = x[strong], y[strong]
    components = _component_runs(x, y)
    missing = [None, None]
    if components is None:
        return missing
    labels, lengths, sizes = components
    # Ignore only sub-resolution specks. A third plausible subject is ambiguous.
    ids = np.flatnonzero(sizes >= max(16, .001 * frame.shape[0] * frame.shape[1]))
    if len(ids) != 2:
        return missing
    pair = missing.copy()
    for label in ids:
        keep = np.repeat(labels == label, lengths)
        part = x[keep], y[keep]
        for i, box in enumerate(shapes):
            point = _patch(frame, part, box=box)
            if point:
                if pair[i]:
                    return missing
                pair[i] = point
                break
    return pair if all(pair) else missing


def _dominant_component(x, y, *, allow_single=False):
    """Separate a subject from disconnected flecks in a row-ordered hue mask."""
    components = _component_runs(x, y)
    if components is None:
        return None
    labels, lengths, sizes = components
    largest = int(sizes.argmax())
    area = sizes[largest]
    if area == len(x):
        return (x, y) if allow_single else None
    sizes[largest] = 0
    if area < max(.2 * len(x), 4 * sizes.max()):
        return None
    keep = np.repeat(labels == largest, lengths)
    return x[keep], y[keep]


def _strip_texture(frame, x, y):
    """Remove long narrow bands of matching hue while retaining supported intersections."""
    h, w = frame.shape[:2]
    rows = np.bincount(y, minlength=h) >= .85*w
    cols = np.bincount(x, minlength=w) >= .85*h
    if not (rows.any() or cols.any()) or rows.mean() > .1 or cols.mean() > .1:
        return None
    mask = np.zeros((h, w), dtype=bool)
    mask[y, x] = True
    runs = []
    for bands, pixels in ((rows, mask), (cols, mask.T)):
        boundaries = np.flatnonzero(np.diff(np.r_[False, bands, False])).reshape(-1, 2)
        runs.append(boundaries)
        for start, stop in boundaries:
            if stop-start > .06 * len(bands):
                return None
            # A stripe by itself is no evidence of an object. Keep only
            # observed pixels with matching neighbors on both sides.
            if start == 0 or stop == len(bands):
                pixels[start:stop] = False
            else:
                pixels[start:stop] &= pixels[start-1] & pixels[stop]
    # Intersecting stripes support each other even without a subject.
    # Retain intersections only with evidence outside both bands.
    for top, bottom in runs[0]:
        for left, right in runs[1]:
            if top and left and bottom < h and right < w:
                if not mask[np.ix_([top-1, bottom], [left-1, right])].any():
                    mask[top:bottom, left:right] = False
    return np.nonzero(mask)[::-1]


def _crossed_bands(frame, x, y, box, candidates=None):
    """Compare box and circle fits on pixels outside perpendicular stripes or a grid."""
    h, w = frame.shape[:2]
    rows = np.bincount(y, minlength=h) >= .85*w
    cols = np.bincount(x, minlength=w) >= .85*h
    single_cross = True
    for axis in (rows, cols):
        if not .06 < axis.mean() <= .25:
            return None
        # Exclude high-frequency textures and require a visible gap
        # between each pair of stripes.
        edges = np.flatnonzero(np.diff(np.r_[False, axis, False]))
        if len(edges) > 16 or np.any(np.diff(edges)[1::2] < 4):
            return None
        single_cross &= len(edges) == 2
    return _visible_shape(~rows[:, None] & ~cols, x, y, box,
                          cross_candidates=candidates if single_cross and not box else None)


def _parallel_stripes(rows, minimum=.06):
    if not minimum < rows.mean() <= .25:
        return False
    edges = np.flatnonzero(np.diff(np.r_[False, rows, False]))
    return 4 <= len(edges) <= 16 and np.all(np.diff(edges)[1::2] >= 4)


def _panel_axis(mask, *, broken=False, compact=False, repeated=False):
    """Find repeated parallel runs with a shared, partially visible span."""
    h, w = mask.shape
    broken = broken or repeated
    length = max(62, .36*w) if compact else .5*w
    rows = np.flatnonzero(mask.sum(axis=1) >= (.78 if broken else 1)*length)
    if not len(rows):
        return None
    edges = np.diff(np.pad(mask[rows], ((0, 0), (1, 1))).astype(np.int8), axis=1)
    indices, starts = np.nonzero(edges == 1)
    ends = np.nonzero(edges == -1)[1]
    if broken:
        # Join adjacent runs only within a scanline. Keep the original
        # mask for the coverage test and the subsequent silhouette fit.
        gaps = starts[1:] - ends[:-1]
        limit = min(10, w//16)
        joins = (indices[1:] == indices[:-1]) & (gaps <= (min(18, w//10) if repeated else limit))
        if not joins.any():
            return None
        first = np.r_[True, ~joins]
        if repeated:
            # Require a second long break in the same joined run. Keep
            # isolated gaps and separate objects from establishing a panel.
            counts = np.add.reduceat(np.r_[joins & (gaps > limit), False], np.flatnonzero(first))
            # A box between two perpendicular stripes can connect their
            # short tips. Require substantial outer runs on both sides.
            lengths = ends - starts
            tips = np.minimum(lengths[first], lengths[np.r_[~joins, True]])
        indices, starts, ends = indices[first], starts[first], ends[np.r_[~joins, True]]
    long_runs = ends-starts >= length
    if repeated:
        long_runs &= tips >= min(12, w//10)
    bands = np.zeros(h, dtype=bool)
    bands[rows[indices[long_runs]]] = True
    if not _parallel_stripes(bands, .04 if compact else .06):
        return None
    if repeated:
        evidence = np.zeros(h, dtype=bool)
        evidence[rows[indices[long_runs & (counts >= 2)]]] = True
        boundaries = np.flatnonzero(np.diff(np.r_[False, bands, False]))
        if sum(evidence[a:b].any() for a, b in boundaries.reshape(-1, 2)) < 2:
            return None
    start, end = int(np.median(starts[long_runs])), int(np.median(ends[long_runs]))
    support = mask[bands, start:end].mean(axis=1)
    if broken:
        if support.min() < .72 or np.median(support) < .78:
            return None
    elif support.min() < .95:
        # The subject can extend some runs as it enters a cropped grid.
        # Accept only a common uninterrupted core with one stable end.
        if not compact or min(np.ptp(starts[long_runs]), np.ptp(ends[long_runs])) > 2:
            return None
        start, end = int(starts[long_runs].max()), int(ends[long_runs].min())
        if end-start < length:
            return None
    return bands, start, end


def _panel_visibility(frame, x, y):
    """Exclude only the observed panel span, preserving subjects beyond its ends."""
    mask = np.zeros(frame.shape[:2], dtype=bool)
    mask[y, x] = True

    def axis(pixels):
        return (_panel_axis(pixels) or _panel_axis(pixels, broken=True)
                or _panel_axis(pixels, repeated=True))

    horizontal = axis(mask)
    vertical = horizontal and axis(mask.T)
    compact = vertical is None
    if compact:
        # A short crop can leave only two narrow stripes on the other axis.
        # Require uninterrupted spans in both directions.
        horizontal = _panel_axis(mask, compact=True)
        if horizontal is None:
            return None
        vertical = _panel_axis(mask.T, compact=True)
        if vertical is None:
            return None
        short_x = horizontal[2]-horizontal[1] < .5*mask.shape[1]
        short_y = vertical[2]-vertical[1] < .5*mask.shape[0]
        if not (short_x or short_y):
            return None
        if short_x and short_y:
            # Avoid masking a small subject as a grid. Require comparable,
            # narrow stripes with visible ends beyond the crossings.
            for bands, start, end in ((horizontal[0], *vertical[1:]), (vertical[0], *horizontal[1:])):
                edges = np.flatnonzero(np.diff(np.r_[False, bands, False]))
                widths = edges[1::2]-edges[::2]
                if (edges[0]-start < 2 or end-edges[-1] < 2 or widths.max()-widths.min() > 3
                        or widths.sum() > .35*(end-start)):
                    return None
    rows, left, right = horizontal
    cols, top, bottom = vertical
    # A subject crossing the ends can temporarily extend a short grid
    # past half the image. Keep allowing chroma bleed at those tips.
    if compact and right-left < .7*len(cols) and bottom-top < .7*len(rows):
        left, right = max(0, left-1), min(len(cols), right+1)
        top, bottom = max(0, top-1), min(len(rows), bottom+1)
    if right-left >= .85*len(cols) and bottom-top >= .85*len(rows):
        return None
    if rows[:top].any() or rows[bottom:].any() or cols[:left].any() or cols[right:].any():
        return None
    visible = np.ones_like(mask)
    visible[rows, left:right] = False
    visible[top:bottom, cols] = False
    if compact:
        # Chroma bleed can leave speckles at a stripe intersection. Keep
        # the two-pixel allowance local to the corners inside the panel.
        def fringe(axis):
            padded = np.pad(axis, 2)
            return np.logical_or.reduce([padded[i:i+len(axis)] for i in range(5)])

        corners = fringe(rows)[top:bottom, None] & fringe(cols)[None, left:right]
        visible[top:bottom, left:right] &= ~corners
    return visible


def _perspective_mask(mask, rows):
    """Fit one family of converging stripe edges from exposed scanlines."""
    h, w = mask.shape
    # Keep rows made up of separated narrow runs. Rows through a large
    # foreground silhouette should not determine the background lines.
    ys, xs = np.nonzero(np.diff(np.pad(mask, ((0, 0), (1, 1))), axis=1))
    widths = xs[1::2]-xs[::2]
    counts = np.bincount(ys[::2], minlength=h)
    counts[ys[::2][(widths < 2) | (widths > .10*w)]] = 0
    usable = (counts >= 3) & (counts <= 8)
    minimum = max(8, (h+2)//3)
    if usable.sum() < minimum:
        return None
    n = np.bincount(counts[usable]).argmax()
    keep = counts == n
    sample = np.flatnonzero(keep)
    bounds = xs[keep[ys]].reshape(-1, 2*n)
    if len(sample) < minimum:
        return None
    # Reject unrelated runs before projecting both edges through the subject.
    axis = np.column_stack((np.ones(h), np.arange(h)))
    fit = np.linalg.lstsq(axis[sample], bounds, rcond=None)[0]
    error = np.abs(axis[sample] @ fit - bounds).max(axis=1)
    good = error <= 2.5
    if good.sum() < minimum:
        # A silhouette can merge with a stripe in a handful of rows and
        # pull the least-squares fit away from otherwise consistent edges.
        # Refit the consistent rows (at least half), then recheck all rows.
        core = error <= max(2.5, np.median(error))
        fit = np.linalg.lstsq(axis[sample[core]], bounds[core], rcond=None)[0]
        good = np.abs(axis[sample] @ fit - bounds).max(axis=1) <= 2.5
    if good.sum() < minimum or np.ptp(sample[good]) < .75*h:
        return None
    fit = np.linalg.lstsq(axis[sample[good]], bounds[good], rcond=None)[0]
    limits = axis @ fit
    centers = (limits[:, ::2]+limits[:, 1::2])/2
    spacing = np.diff(centers[[0, -1]], axis=1)
    if spacing.min() < 6 or np.ptp(centers[-1]-centers[0]) < .06*w:
        return None
    # Stripes converging toward one vanishing point share a spacing ratio.
    if np.ptp(spacing[1] / spacing[0]) > .12:
        return None
    # Do not discard pixels along an extrapolated line unless the decoded
    # image supports that stripe through most of the non-horizontal rows.
    if centers.min() < 0 or centers.max() >= w:
        return None
    supported = mask[np.arange(h)[:, None], centers.astype(int)]
    required = .95 if good.sum() < .35*h else .9
    if rows.all() or np.any(supported[~rows].mean(axis=0) < required):
        return None
    xx = np.arange(w)+.5
    visible = np.ones_like(mask, dtype=bool)
    for i in range(n):
        left, right = limits[:, 2*i:2*i+2].T
        visible &= (xx < left[:, None]-1.5) | (xx > right[:, None]+1.5)
    return visible


def _perspective_grid(frame, x, y, box, candidates):
    h, w = frame.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    mask[y, x] = True
    # A slightly inclined stripe can still cover most of one scanline.
    # Test both families for convergence before assuming either is parallel.
    horizontal = np.bincount(y, minlength=h) >= .85*w
    vertical = np.bincount(x, minlength=w) >= .85*h
    columns = _perspective_mask(mask, horizontal)
    rows = _perspective_mask(mask.T, vertical)
    if columns is not None and rows is not None:
        visible = columns & rows.T
    elif columns is not None and _parallel_stripes(horizontal):
        visible = columns & ~horizontal[:, None]
    elif rows is not None and _parallel_stripes(vertical):
        visible = rows.T & ~vertical
    else:
        return None
    return _visible_shape(visible, x, y, box, candidates, allow_hidden_side=True)


# Coprime directions keep each projected line on the integer lattice.
# The two signs of the 45 degree grid describe the same pair of axes.
_GRID_SLOPES = ((1, 1),) + tuple(
    (a, sign*b) for b in range(2, 6) for a in range(1, b)
    if np.gcd(a, b) == 1 for sign in (1, -1)
)


def _diagonal_grid(frame, x, y, box, candidates=None):
    """Test perpendicular grids at several inclinations and their mirrors."""
    for a, slope in _GRID_SLOPES:
        point = _angled_bands(frame, x, y, box, a, slope, candidates)
        if point:
            return point
    return None


def _projected_grid(frame, x, y, box, candidates):
    """Estimate an orthogonal grid's orientation directly from exposed edges."""
    h, w = frame.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    mask[y, x] = True
    # Estimate the near-horizontal family from vertical transitions.
    # Subsample to bound the search, then validate both axes on all pixels.
    rows, cols = np.nonzero(mask[1:, 1:] != mask[:-1, 1:])
    if len(rows) < w:
        return None
    stride = max(1, len(rows)//800)
    u, v = cols[::stride]+1, rows[::stride]+.5
    offset = h+w

    def concentration(angle):
        radians = np.deg2rad(angle)
        a, b = np.cos(radians), np.sin(radians)
        # Half-pixel transitions at zero degrees must not alternate
        # between even bins and merge adjacent rows into a false peak.
        counts = np.bincount(np.floor(a*v-b*u+.5).astype(int)+offset)
        return counts @ counts

    coarse = max(range(-45, 46, 2), key=concentration)
    angle = max(coarse + np.arange(-1.5, 1.51, .125), key=concentration)
    if abs(angle) < .375:
        # A nearly horizontal edge may occupy just two rows. Estimate
        # its signed rise across three quarters of the frame from like transitions.
        changes = np.diff(mask.astype(np.int8), axis=0)
        run = 3*w//4
        limit = max(1, round(run*np.tan(np.deg2rad(1))))
        left = changes[limit:-limit, :-run]
        scores = []
        for rise in range(-limit, limit+1):
            right = changes[limit+rise:len(changes)-limit+rise, run:]
            counts = np.count_nonzero((left != 0) & (left == right), axis=1)
            matches = np.flatnonzero(counts >= 4)
            scores.append(counts[matches].sum() if rise and len(matches) and np.ptp(matches) >= 16 else 0)
        best = int(np.argmax(scores))
        # Chroma subsampling can leave some edges level. Require several
        # rows supporting a common direction over its mirror image.
        if scores[best] < (w-run)/2 or scores[best] <= 3*scores[-1-best]:
            return None
        angle = np.rad2deg(np.arctan((best-limit)/run))
    if abs(angle) < .25 or abs(np.tan(np.deg2rad(angle)))*(w-1) < 1.5:
        return None
    a, b = np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))
    yy, xx = np.ogrid[:h, :w]
    bands = []
    for projection in (a*xx+b*yy, a*yy-b*xx):
        bins = np.rint(projection).astype(int)+offset
        totals = np.bincount(bins.ravel())
        hits = np.bincount(bins[y, x], minlength=len(totals))
        minimum = max(16, totals.max()//4)
        valid = totals >= minimum
        lines = valid & (hits >= .8*totals)
        lines[1:-1] |= valid[1:-1] & lines[:-2] & lines[2:]
        edges = np.flatnonzero(np.diff(np.r_[False, lines, False]))
        if (not 4 <= len(edges) <= 16 or not .06 < lines[valid].mean() <= .25
                or np.any(np.diff(edges)[1::2] < 6)):
            return None
        # Exclude short corner lines that could clip the end of a stripe.
        reliable = totals >= minimum+10
        if abs(angle) < 2:
            _exclude_grid_tips(reliable, edges, hits, totals)
        bands.append((bins, lines, reliable))

    def exposed(margin):
        kernel = np.ones(2*margin+1, dtype=int)
        visible = np.ones_like(mask)
        for bins, lines, valid in bands:
            visible &= (valid & (np.convolve(lines, kernel, "same") == 0))[bins]
        return visible

    if box and abs(angle) < 2 and candidates is not None:
        pending = []
        point = _fit_grid(frame, x, y, box, pending, exposed, projected=True)
        square = _shallow_square(exposed(2), mask)
        if point:
            # Two parallel stripes can extend the filled bounds along
            # one axis. Use the tighter square if the centers agree.
            if square:
                size = point[2][2:]
                delta = np.abs(np.subtract(point[:2], square[:2])) * (w, h)
                if max(size) > 1.15*min(size) and max(delta) <= 3:
                    return square[:3]
            return point
        candidates.extend([square] if square else pending)
        return None
    return _fit_grid(frame, x, y, box, candidates, exposed, projected=True)


def _exclude_grid_tips(reliable, edges, hits, totals):
    """Exclude a clipped stripe tip only where the observed pitch predicts one."""
    starts, stops = edges[::2], edges[1::2]
    widths = stops - starts
    centers = (starts + stops - 1)/2
    pitch = np.median(np.diff(centers))
    width = np.median(widths)
    if pitch < 4*width or np.any(abs(np.diff(centers)-pitch) > 3):
        return
    indices = np.flatnonzero(reliable)
    if len(indices) < 4:
        return
    first, last = indices[[0, -1]]
    for end, direction, center in ((first, -1, centers[0]), (last, 1, centers[-1])):
        distance = (center + direction*pitch - end)*direction
        if (0 <= distance <= width/2 + 2 and hits[end] >= max(16, .25*totals[end])):
            reliable[end] = False
            if distance <= width/2 + 1 and hits[end-direction] >= 16:
                reliable[end-direction] = False


def _shallow_square(visible, mask):
    """Measure a filled square between almost parallel sides for track confirmation."""
    y, x = np.nonzero(visible & mask)
    if len(x) < 100:
        return None

    def bounds(coords):
        counts = np.bincount(coords)
        start, last = np.flatnonzero(counts >= .25*counts.max())[[0, -1]]
        return int(start), int(last+1)

    left, right = bounds(x)
    top, bottom = bounds(y)
    if min(right-left, bottom-top) < 24:
        return None
    # First include fully filled rows and columns adjacent to the
    # exclusion margin. Continue only along the shorter axis.
    for step in range(9):
        width, height = right-left, bottom-top
        if step < 3 or width < height:
            if left and mask[top:bottom, left-1].all():
                left -= 1
            if right < mask.shape[1] and mask[top:bottom, right].all():
                right += 1
        if step < 3 or height < width:
            if top and mask[top-1, left:right].all():
                top -= 1
            if bottom < mask.shape[0] and mask[bottom, left:right].all():
                bottom += 1
        # If all four sides still grow together, the stripes can fill
        # the entire border. Stop at the two-pixel exclusion margin.
        if step == 2 and right-left == width+2 and bottom-top == height+2:
            left, top, right, bottom = left+1, top+1, right-1, bottom-1
            break
        if (width, height) == (right-left, bottom-top):
            break
    width, height = right-left, bottom-top
    region = np.s_[top:bottom, left:right]
    if (min(width, height) < .9*max(width, height) or mask[region].mean() < .995
            or len(x) < .5*width*height or visible[region].sum() > 1.02*len(x)):
        return None
    inside = (x >= left) & (x < right) & (y >= top) & (y < bottom)
    if inside.mean() < .995:
        return None
    cx, cy = (left+right-1)/2, (top+bottom-1)/2
    if (np.hypot(x[inside]-cx, y[inside]-cy) > .52*max(width, height)).sum() < .01*width*height:
        return None
    return (cx/mask.shape[1], cy/mask.shape[0], (left, top, width, height), "shallow")


@lru_cache(maxsize=32)
def _line_lengths(span, steps, a, b):
    """Count lattice points on a*u + b*v = i for coprime positive a,b."""
    indices = np.arange(a*(span-1) + b*(steps-1) + 1)
    # The span bounds v. Only one residue class gives integral u.
    first = np.maximum(0, (indices-a*(span-1)-1)//b + 1)
    last = np.minimum(steps-1, indices//b)
    if a > 1:
        first += (indices*pow(b, -1, a) - first) % a
    lengths = np.maximum(0, 1 + (last-first)//a)
    lengths.setflags(write=False)
    return lengths


def _angled_bands(frame, x, y, box, a, slope, candidates=None):
    h, w = frame.shape[:2]
    k = abs(slope)
    v = y if slope > 0 else h-1-y
    bands = []
    for coords, span, steps in ((a*x+k*v, w, h), (k*x+a*(h-1-v), h, w)):
        lengths = _line_lengths(span, steps, a, k)
        reliable = lengths >= max(16, lengths.max()//4)
        if a > 1:
            # Lengths can alternate at the cutoff. Drop isolated corner lines.
            reliable[1:-1] &= reliable[:-2] | reliable[2:]
        if k >= 4:
            # Around each corner the number of lattice points can alternate
            # across the cutoff. Keep only the contiguous interior.
            middle = len(lengths)//2
            reliable[:middle] = np.logical_and.accumulate(reliable[:middle][::-1])[::-1]
            reliable[middle:] = np.logical_and.accumulate(reliable[middle:])
        if not reliable.any():
            return None
        counts = np.bincount(coords, minlength=len(lengths))
        lines = reliable & (counts >= .8*lengths)
        if k >= 4:
            # Multiple lattice lines fit inside one pixel. Join fragments
            # separated by less than a pixel on the dominant axis.
            for step in range(2, k+1):
                pair = lines[:-step] & lines[step:]
                for offset in range(1, step):
                    lines[offset:offset-step] |= pair
        elif k == 3:
            # At these angles chroma subsampling can split a band near
            # its edge. Bridge just one missing line between strong ones.
            lines[1:-1] |= reliable[1:-1] & lines[:-2] & lines[2:]
        if not .06 < lines[reliable].mean() <= .25:
            return None
        edges = np.flatnonzero(np.diff(np.r_[False, lines, False]))
        if not 4 <= len(edges) <= 16 or np.any(np.diff(edges)[1::2] < 6):
            return None
        # Near a corner the reliable region can start or end in a stripe.
        # Include a fringe for chroma bleed from that clipped band.
        reliable &= lengths >= max(16, lengths.max()//4) + 3
        bands.append((lines, reliable))
    yy, xx = np.ogrid[:h, :w]
    if slope < 0:
        yy = h-1-yy

    def exposed(margin):
        kernel = np.ones(2*margin+1, dtype=int)
        first, second = [valid & (np.convolve(lines, kernel, "same") == 0) for lines, valid in bands]
        return first[a*xx+k*yy] & second[k*xx+a*(h-1-yy)]

    return _fit_grid(frame, x, y, box, candidates, exposed, k, a)


def _fit_grid(frame, x, y, box, candidates, exposed, k=1, a=1, *, projected=False):
    """Compare shapes outside a grid at k projection bins per pixel."""
    dense = projected or k >= 4

    def measure(mask, rectangle, pending=None):
        return _visible_shape(mask, x, y, rectangle, pending, dense=dense, allow_hidden_side=projected)

    visible = exposed(2 if projected else 2*k+1)
    # With densely spaced projected lines the fringe can turn a curved
    # contour into a false straight edge. Keep a strong but ambiguous fit
    # from the clean interior for temporal confirmation in either direction.
    initial = [] if dense else None
    point = measure(visible, box, initial)
    if point or visible[y, x].sum() < 100:
        return point
    opposite = [] if dense else None
    if measure(visible, not box, opposite) or opposite:
        return None

    # A broad stripe can leave too little arc to distinguish the shapes.
    # Recover edge detail, skipping weak compression fringes.
    # Keep every original observation, including contradictory pixels.
    strength = np.ptp(frame[y, x], axis=1)
    median = np.median(strength)
    # On 45-degree stripes, chroma bleed can overwhelm the fit. Retry
    # with stronger edge pixels, then exclude the nearest line as well.
    margins = ((1, .65), (1, .9), (2, .9)) if k == 1 else ((1, .9),)
    if k == 3:
        # On the 3:2 grid a single line of clearance can turn chroma
        # spill into a false straight edge. Keep at least two lines clear.
        margins = ((2 if a == 2 else 1, .9), (3, .9), (5, .9))
    if k >= 4:
        margins = ((k, .9), (k//2, .9), (2*k-1, .9), (1, .95), (1, .8))
    if projected:
        margins = ((1, .9), (1, .8), (0, .95))
    provisional = initial or []
    for margin, cutoff in margins:
        near = exposed(margin)
        near[y, x] &= strength >= cutoff*median
        near |= visible
        point = measure(near, box, provisional)
        if point:
            return point
        if measure(near, not box):
            if initial:
                break
            return None
    if candidates is not None and dense and box and not provisional:
        for margin in ((1, 0) if projected else (k, k//2, 1)):
            near = exposed(margin)
            near[y, x] &= strength >= .9*median
            square = _grid_square(near | visible, x, y)
            if square:
                provisional.append(square)
    if candidates is not None:
        # Multiple measurements of the same stripes count as one candidate.
        if dense and len(provisional) >= 3:
            # Prefer a measured extent close to the median when a stripe
            # clips a side. Never extrapolate a larger hidden rectangle.
            sizes = np.array([point[2][2:] for point in provisional])
            deviations = abs(sizes - np.median(sizes, axis=0)).sum(axis=1)
            candidates.append(provisional[np.argmin(deviations)])
        else:
            candidates.extend(provisional[:1])
    return None


def _filled_edges(mask, left, top, width, height):
    """Recover full rows and columns cut off by the stripe exclusion margin."""
    right, bottom = left+width, top+height
    for _ in range(min(width, height)//5):
        grow_left = left > 0 and mask[top:bottom, left-1].all()
        grow_right = right < mask.shape[1] and mask[top:bottom, right].all()
        grow_top = top > 0 and mask[top-1, left:right].all()
        grow_bottom = bottom < mask.shape[0] and mask[bottom, left:right].all()
        if not (grow_left or grow_right or grow_top or grow_bottom):
            break
        left -= int(grow_left)
        right += int(grow_right)
        top -= int(grow_top)
        bottom += int(grow_bottom)
    return left, top, right-left, bottom-top


def _grid_square(visible, x, y):
    """Measure an exposed square when stripes obscure most edge transitions."""
    h, w = visible.shape
    exposed = visible[y, x]
    if exposed.sum() < 100:
        return None
    u, v = x[exposed], y[exposed]
    left, top = int(u.min()), int(v.min())
    width, height = int(u.max())-left+1, int(v.max())-top+1
    if min(width, height) < 24 or min(width, height) < .9*max(width, height):
        return None
    area = width*height
    region = np.s_[top:top+height, left:left+width]
    if len(u) < .35*area or len(u) < .98*visible[region].sum():
        return None
    mask = np.zeros_like(visible)
    mask[y, x] = True
    if mask[region].sum() < .995*area:
        return None
    cx, cy = left+(width-1)/2, top+(height-1)/2
    corners = np.hypot(u-cx, v-cy) > .52*max(width, height)
    if corners.sum() < .01*area:
        return None
    return (float(cx/w), float(cy/h), (left, top, width, height))


def _opposing_edges(edges, along, start, length, span):
    """Count distinct exposed positions near each of two opposite sides."""
    return all(len(np.unique(along[abs(edges-pos) <= 1])) >= .65*span
               for pos in (start-1, start+length-1))


def _visible_shape(visible, x, y, box, candidates=None, *, allow_hidden_side=False, dense=False, panel=False,
                   cross_candidates=None):
    """Compare a disk and rectangle using only pixels outside detected stripes."""
    h, w = visible.shape
    exposed = visible[y, x]
    if exposed.sum() < 100:
        return None
    u, v = x[exposed], y[exposed]
    # A few compression artifacts just across a stripe can extend the
    # rectangle by the stripe's entire width. Trim sparse edges for the
    # box estimate only. Both scores still count every exposed pixel.
    def extent(coords):
        counts = np.bincount(coords)
        start, end = np.flatnonzero(counts >= .25*counts.max())[[0, -1]]
        if counts[start:end+1].sum() < .99*len(coords):
            start, end = coords.min(), coords.max()
        return int(start), int(end-start+1)

    left, width = extent(u)
    top, height = extent(v)
    # One arc can be hidden entirely, leaving a narrow circular segment.
    # Constrain the exposed aspect ratio only for a rectangular candidate.
    if min(width, height) < 16 or (box and not .5 <= width/height <= 2):
        return None
    mask = np.zeros((h, w), dtype=bool)
    mask[y, x] = True
    # Every exposed boundary lies halfway between unlike neighboring pixels.
    # Discard transitions into a stripe, even when the stripe contains holes.
    a, b = np.nonzero((mask[:, 1:] != mask[:, :-1]) & visible[:, 1:] & visible[:, :-1])
    c, d = np.nonzero((mask[1:] != mask[:-1]) & visible[1:] & visible[:-1])
    if min(len(a), len(c)) < 8:
        # Grid stripes can hide both vertical or horizontal sides.
        # Prefer two opposing straight edges and compare against the circle.
        if not (allow_hidden_side and box):
            return None
        sides = (c, d, top, height, width) if len(a) < 8 else (b, a, left, width, height)
        if not _opposing_edges(*sides):
            # A compact panel can cover three sides. A single exposed
            # side must be straight across most of a filled square with
            # visible corners. Never infer a shape from a closed grid cell.
            edges, along, start, length, span = sides
            if panel and any(len(np.unique(along[edges == pos])) >= .8*span for pos in (start-1, start+length-1)):
                return _grid_square(visible, x, y)
            return None
    px, py = np.r_[b+.5, d], np.r_[a, c+.5]
    design = np.column_stack((2*px, 2*py, np.ones_like(px)))
    cx, cy, offset = np.linalg.lstsq(design, px**2 + py**2, rcond=None)[0]
    radius = np.sqrt(max(0., offset + cx**2 + cy**2))
    yy, xx = np.ogrid[:h, :w]
    circle = (xx-cx)**2 + (yy-cy)**2 <= radius**2
    rect = (xx >= left) & (xx < left+width) & (yy >= top) & (yy < top+height)

    def score(candidate):
        return np.count_nonzero(candidate[v, u]) / (len(u) + np.count_nonzero(candidate & visible & ~mask))

    square_fit, disk_fit = score(rect), score(circle)
    # Short grid segments can also hide most of an arc. Refine
    # disk centers against the same pixels even when testing a box.
    refine = (dense and disk_fit >= .95) or (allow_hidden_side and disk_fit >= .90)
    if refine and square_fit < disk_fit < .98:
        # A single exposed arc can bias the algebraic center. Compare nearby
        # centers against all exposed pixels, keeping the measured median
        # distance to the contour as the radius for each trial.
        origin_x, origin_y = cx, cy
        for dx in (-2, -1, 0, 1, 2):
            for dy in (-2, -1, 0, 1, 2):
                tx, ty = origin_x + dx, origin_y + dy
                r = np.median(np.hypot(px-tx, py-ty))
                trial = (xx-tx)**2 + (yy-ty)**2 <= r**2
                quality = score(trial)
                if quality > disk_fit:
                    cx, cy, radius, circle, disk_fit = tx, ty, r, trial, quality
    fit, other = (square_fit, disk_fit) if box else (disk_fit, square_fit)
    uncertain = fit < other + .08
    edge_candidate = False
    curved = panel and not box and fit >= .96
    if uncertain and (curved or (dense and fit >= .98)) and fit > other and len(px) >= 20:
        # A stripe can hide most of the pixels that distinguish the fits.
        # Compare exposed transitions with the corresponding rectangle
        # side and with the fitted radius, in sampled pixels.
        vertical = np.minimum(abs(b-(left-1)), abs(b-(left+width-1)))
        horizontal = np.minimum(abs(c-(top-1)), abs(c-(top+height-1)))
        rect_error = np.mean(np.r_[vertical, horizontal])
        radial = abs(np.hypot(px-cx, py-cy)-radius)
        disk_error = np.mean(radial)
        error, rival = (rect_error, disk_error) if box else (disk_error, rect_error)
        if curved:
            # Opposite bands may hide the top and bottom of a disk. Require
            # exposed arcs on both sides of its center, with clear curvature
            # even when the remaining area fits a rectangle almost as well.
            spans = min(cx-px.min(), px.max()-cx, cy-py.min(), py.max()-cy) >= radius/3
            if spans and error <= .5 and rival >= 1.5 and np.mean(radial <= 1) >= .9:
                uncertain = False
        elif error <= .5 and rival >= .75 and rival >= 2*error:
            if rival >= 2:
                uncertain = False
            else:
                # Weaker edge evidence still needs adjacent clear frames.
                edge_candidate = True
    if uncertain and not edge_candidate and (fit < .95 or fit < other + .02):
        return None
    if uncertain and allow_hidden_side and box:
        # A hidden side shortens the exposed bounds. Even a near-perfect
        # rectangle can then share much of its exposed area with a disk.
        # Compare both fits against the actual transitions outside stripes.
        straight = (_opposing_edges(b, a, left, width, height)
                    or _opposing_edges(c, d, top, height, width))
        if straight:
            horizontal = np.minimum(abs(b-(left-1)), abs(b-(left+width-1)))
            vertical = np.minimum(abs(c-(top-1)), abs(c-(top+height-1)))
            rect_support = np.mean(np.r_[horizontal, vertical] <= 1)
            disk_support = np.mean(abs(np.hypot(px-cx, py-cy)-radius) <= 1.5)
            if rect_support >= .9 and disk_support <= .6:
                uncertain = False
    if uncertain and candidates is None:
        return None
    if fit < (.90 if box else .85):
        return None
    if box:
        bounds = (left, top, width, height)
        cx, cy = left+(width-1)/2, top+(height-1)/2
    else:
        bounds = (round(cx-radius), round(cy-radius), round(2*radius), round(2*radius))
        if cx-radius < 0 or cy-radius < 0 or cx+radius >= w or cy+radius >= h:
            return None
    shape = rect if box else circle
    area = shape.sum()
    if not mask[round(cy), round(cx)] or np.count_nonzero(shape & ~mask) > .05*area:
        return None
    if len(u) < .18*area:
        # At the crossing only small arcs remain. Require measured curvature
        # on opposite sides and a stronger fit before checking nearby frames.
        if (cross_candidates is not None and len(u) >= .10*area and fit >= .90 and fit >= other + .15
                and max(np.ptp(px), np.ptp(py)) >= 1.6*radius
                and np.mean(abs(np.hypot(px-cx, py-cy)-radius) <= 1) >= .90):
            cross_candidates.append((float(cx/w), float(cy/h), bounds, "cross"))
        return None
    if dense and box and not uncertain:
        bounds = _filled_edges(mask, *bounds)
        left, top, width, height = bounds
        cx, cy = left+(width-1)/2, top+(height-1)/2
    point = (float(cx/w), float(cy/h), bounds)
    if uncertain:
        candidates.append(point)
        return None
    return point


def _band_subject(frame, x, y, box):
    """Measure the visible ends of a silhouette straddling one broad stripe."""
    h, w = frame.shape[:2]
    for vertical, u, v, width, height in ((False, x, y, w, h), (True, y, x, h, w)):
        counts = np.bincount(v, minlength=height)
        band = np.flatnonzero(counts >= .85*width)
        if not .06*height < len(band) <= .25*height or np.any(np.diff(band) != 1):
            continue
        first, last = np.flatnonzero(counts)[[0, -1]]
        length = last-first+1
        if min(band[0]-first, last-band[-1]) < max(4, .15*length):
            continue
        # Neither end may have gaps or split into several components.
        rows = np.r_[first:band[0], band[-1]+1:last+1]
        left, right = np.full(height, width), np.full(height, -1)
        np.minimum.at(left, v, u)
        np.maximum.at(right, v, u)
        spans = right[rows]-left[rows]+1
        if np.any(spans < 2) or np.any(counts[rows] < .95*spans):
            continue
        centers = (left[rows]+right[rows])/2
        center = np.median(centers)
        # A box has constant chord length. A disk narrows toward both
        # ends. Fit both models without counting the stripe as evidence.
        t = (rows-first+.5)/length
        chord = 2*np.sqrt(t*(1-t))
        diameter = np.dot(spans, chord)/np.dot(chord, chord)
        side = np.mean(spans)
        round_error = np.mean(abs(spans-diameter*chord))/diameter
        square_error = np.mean(abs(spans-side))/side
        if box:
            if square_error > .08 or square_error + .06 > round_error:
                continue
            diameter = side
        elif round_error > .11 or round_error + .06 > square_error:
            continue
        if not .68 <= diameter/length <= 1.45 or np.max(abs(centers-center)) > .1*diameter:
            continue
        start = round(center-(diameter-1)/2)
        end = start + round(diameter)
        if start < 0 or end > width:
            continue
        # The two ends must join through actual matching pixels.
        bridge = (v >= band[0]) & (v <= band[-1]) & (abs(u-center) <= .25*diameter)
        if np.any(np.bincount(v[bridge], minlength=height)[band] < .4*diameter):
            continue
        rect = (int(first), start, int(length), end-start) if vertical else (start, int(first), end-start, int(length))
        a, b, bw, bh = rect
        return ((a+(bw-1)/2)/w, (b+(bh-1)/2)/h, rect)
    return None


def _square_counts(mask, side):
    """Count matching pixels in each full square in linear time."""
    sums = np.pad(mask, ((1, 0), (1, 0))).cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
    return sums[side:, side:] - sums[:-side, side:] - sums[side:, :-side] + sums[:-side, :-side]


def _thick_subject(frame, x, y, box):
    """Remove thin connected curves by opening the hue mask with a square."""
    h, w = frame.shape[:2]
    side = max(7, 2 * round(.035 * min(h, w)) + 1)
    if min(h, w) < 2 * side or len(x) < 3 * side**2:
        return None
    mask = np.zeros((h, w), dtype=bool)
    mask[y, x] = True
    full = _square_counts(mask, side) == side**2
    if not full.any():
        return None
    core = _dominant_component(*np.nonzero(full)[::-1], allow_single=True)
    if core is None:
        return None
    u, v = core
    if min(np.ptp(u), np.ptp(v)) < side:
        return None
    if not np.any((u == round(u.mean())) & (v == round(v.mean()))):
        return None
    # Restoring squares can flatten a disk's rim. Measure the core before
    # restoration. Axis-aligned boxes have extra mass along both diagonals
    # (negative fourth angular harmonic), disks have no preferred angle.
    dx = (u - u.mean()) / u.std()
    dy = (v - v.mean()) / v.std()
    diagonal = np.mean(np.cos(4 * np.arctan2(dy, dx)))
    full.fill(False)
    full[v, u] = True
    # Restore the union of the fully observed squares. No missing pixels
    # are filled in, even at a junction of two lines.
    opened = _square_counts(np.pad(full, side - 1), side) > 0
    if not .2 * len(x) <= opened.sum() <= .8 * len(x):
        return None
    return _patch(frame, np.nonzero(opened)[::-1], box=box, core_box=diagonal < -.06)


def _disk_outline(x, y):
    """Allow small codec artifacts on a large disk's rim."""
    if _ellipse_support(x, y):
        return True
    width, height = int(np.ptp(x))+1, int(np.ptp(y))+1
    if min(width, height) < 24:
        return False
    mask = np.zeros((height, width), dtype=bool)
    mask[y-y.min(), x-x.min()] = True
    smooth = _square_counts(np.pad(mask, 2), 5) >= 13
    return (np.count_nonzero(mask != smooth) <= .05*len(x)
            and _ellipse_support(*np.nonzero(smooth)[::-1]))


def _subject_patch(frame, pixels, *, box=False, candidates=None):
    x, y = pixels
    if x.size < 16:
        return None
    coverage = x.size / (frame.shape[0] * frame.shape[1])
    if .06 <= coverage <= .45:
        # A cropped grid plus another subject can resemble a single large
        # disk. Once the panel is established, require evidence outside it.
        visible = _panel_visibility(frame, x, y)
        if visible is not None:
            return _visible_shape(visible, x, y, box, candidates, allow_hidden_side=True, panel=True)
    # Remove detached flecks before estimating bounds. Even a plausible
    # box can have an edge pulled sideways by unrelated window lights.
    component = _dominant_component(x, y) if coverage < .06 else None
    point = _patch(frame, component or pixels, box=box)
    if point:
        return point
    filtered = _strip_texture(frame, x, y) if coverage < .2 else None
    if filtered is not None:
        x, y = filtered
        point = _patch(frame, filtered, box=box, filtered_bands=True)
        if point or len(x) < 16:
            return point
    elif coverage >= .06:
        if coverage <= .35:
            point = _band_subject(frame, x, y, box)
            if point:
                return point
        if coverage <= .45:
            point = (_crossed_bands(frame, x, y, box, candidates) or _diagonal_grid(frame, x, y, box, candidates)
                     or _perspective_grid(frame, x, y, box, candidates)
                     or (not candidates and _projected_grid(frame, x, y, box, candidates)))
            if point:
                return point
        strength = np.ptp(frame[y, x], axis=1)
        point = (_strong_subject(frame, x, y, strength, box)
                 or _brightness_subject(frame, x, y, strength, box))
        if point or coverage >= .2:
            return point
    if filtered is not None or coverage >= .06:
        component = _dominant_component(x, y)
        if component is not None:
            point = _patch(frame, component, box=box, filtered_bands=filtered is not None)
            if point:
                return point
    elif component is None and len(x) >= 100 and not box:
        # Weak, similarly tinted lights can obscure a stronger disk. Require
        # a compact, filled ellipse after removing low-chroma pixels.
        strength = np.ptp(frame[y, x], axis=1)
        # In dark scenes the relative cutoff can fall below the mask's
        # floor. Trim progressively below the median to separate lights.
        *levels, peak = np.percentile(strength, [25, 35, 45, 99])
        for cutoff in dict.fromkeys(min(40, max(q, .34 * peak)) for q in levels):
            strong = strength >= cutoff
            if not .35 <= strong.mean() <= .85:
                continue
            disk = _dominant_component(x[strong], y[strong], allow_single=True)
            if disk is not None and len(disk[0]) >= .35 * len(x) and _disk_outline(*disk):
                point = _patch(frame, disk)
                if point:
                    return point
    return _thick_subject(frame, x, y, box)


def _saturated_subject(frame, pixels, box):
    """Separate a dark subject from a lightly tinted field or compressed rim."""
    x, y = pixels
    if x.size < 100:
        return None
    rgb = frame[y, x]
    # The hue mask already excludes neutral pixels. Normalize the channel
    # spread by local brightness so dim surfaces can retain their color.
    saturation = np.ptp(rgb, axis=1) / rgb.max(axis=1)
    outer = saturation >= .22
    if outer.all() or outer.sum() < 100 or outer.sum() > .15*frame.shape[0]*frame.shape[1]:
        return None
    if np.median(saturation[outer]) < .45:
        return None
    # Require a stable silhouette across two cutoffs. A few saturated
    # highlights inside an unrelated object cannot stand in for it.
    inner = saturation >= .30
    if inner.sum() < .7*outer.sum():
        return None
    candidate = _patch(frame, (x[outer], y[outer]), box=box)
    core = _patch(frame, (x[inner], y[inner]), box=box)
    if not candidate or not core:
        return None
    left, top, width, height = candidate[2]
    if min(width, height) < 20:
        return None
    cx, cy = left+(width-1)/2, top+(height-1)/2
    if abs(core[0]*frame.shape[1]-cx) > .12*width or abs(core[1]*frame.shape[0]-cy) > .12*height:
        return None
    inside = (abs(x-cx) <= width/2) & (abs(y-cy) <= height/2)
    center = (abs(x-cx) <= .25*width) & (abs(y-cy) <= .25*height)
    if (inside & outer).sum() < .98*outer.sum() or (center & inner).sum() < .18*width*height:
        return None
    return candidate


def _single_subject(frame, hue, *, box=False, candidates=None):
    pixels = _hue_pixels(frame, hue)
    return _subject_patch(frame, pixels, box=box, candidates=candidates) or _saturated_subject(frame, pixels, box)


def _consistent_grid_run(before, pending, after, shape):
    """Require measured centers and sizes to agree with both confident observations."""
    start, end = np.array(before[:2]), np.array(after[:2])
    size = np.array(before[2][2:])
    if pending and all(p[3:] == ("shallow",) for p in pending):
        # Entry and exit can obscure different edges. Require a common
        # scale consistent with both extremes on each axis.
        sizes = np.array([p[2][2:] for p in (before, *pending, after)])
        size = (sizes.min(axis=0) + sizes.max(axis=0))/2
    tolerance = np.maximum(2., size*.08)
    if np.any(np.abs(size-before[2][2:]) > tolerance) or np.any(np.abs(size-after[2][2:]) > tolerance):
        return False
    for i, candidate in enumerate(pending, 1):
        expected = start + (end-start)*i/(len(pending)+1)
        error = np.abs(candidate[:2]-expected)*shape[1::-1]
        if np.any(error > tolerance) or np.any(np.abs(size-candidate[2][2:]) > tolerance):
            return False
    return True


def _consistent_grid_edge(anchors, pending, shape):
    """Check up to three measured edge frames against four consecutive clear ones."""
    if len(anchors) != 4 or not all(anchors) or not 1 <= len(pending) <= 3:
        return False
    # Work from the clear part of the track toward the clip boundary.
    points = [*anchors, *pending]
    sizes = np.array([p[2][2:] for p in points])
    size = np.median(sizes[:4], axis=0)
    tolerance = np.maximum(2., size*.08)
    if np.any(np.abs(sizes-size) > tolerance):
        return False
    centers = np.array([p[:2] for p in points])*shape[1::-1]
    time = np.arange(len(points)) - 1.5
    # Centering the four anchor times makes the mean the fitted intercept.
    velocity = time[:4] @ centers[:4] / (time[:4] @ time[:4])
    expected = centers[:4].mean(axis=0) + time[:, None]*velocity
    return bool(np.all(np.abs(centers-expected) <= tolerance))


def _grid_track(observations, shape, measurements):
    """Only promote actual candidate measurements. Never fill missing positions."""
    points = [point for point, _ in observations]
    accepted = points.copy()
    confirmed = []
    i = 0
    while i < len(points):
        if points[i] or not observations[i][1]:
            i += 1
            continue
        start = i
        while i < len(points) and not points[i] and observations[i][1]:
            i += 1
        if i-start > 8:
            continue
        run = [candidate for _, candidate in observations[start:i]]
        # Small arcs at a wide crossing need independent observations on
        # both sides. Only these stronger fits qualify beyond four frames.
        crosses = sum(p[3:] == ("cross",) for p in run)
        if crosses and (not start or i == len(points)):
            continue
        shallow = len(run) <= 6 and all(p[3:] == ("shallow",) for p in run)
        if len(run) > 4 and crosses != len(run) and not shallow:
            continue
        if start == 0:
            valid = _consistent_grid_edge(points[i:i+4][::-1], run[::-1], shape)
        elif i == len(points):
            valid = _consistent_grid_edge(points[max(0, start-4):start], run, shape)
        else:
            valid = (points[start-1] and points[i]
                     and _consistent_grid_run(points[start-1], run, points[i], shape))
        if valid:
            accepted[start:i] = run
            confirmed.extend(range(start, i))
    if confirmed:
        measurements["gridFrames"] = confirmed
    return [p[:2] for p in accepted if p]


def _travel_limits(progress, intervals, evidence):
    """Bound backward drift and ignore abrupt jumps when measuring shared travel."""
    furthest = np.maximum.accumulate(progress)
    reverse = furthest - progress
    steps = np.maximum(0., np.diff(progress))
    # A box emerging from a matching stripe can shift its visible
    # center by nearly 6% of the frame in a single measurement.
    limit = max(1/16, 3 * progress[-1] / max(1, intervals))
    if steps.size:
        evidence.update(backtrack=round(float(reverse.max()), 4), backtrackFrame=int(reverse.argmax()),
                        largestStep=round(float(steps.max()), 4), stepFrame=int(steps.argmax())+1,
                        stepLimit=round(float(limit), 4))
    jumps = steps > limit
    return reverse.max() <= .025 and not jumps.any(), np.where(jumps, 0., np.diff(furthest))


def _pair_travel(progress, index, wants, duration, fps, report):
    start, end = _path_intervals(wants, duration)[index]
    intervals = min(end*fps, len(progress)-1) - start*fps
    evidence = {}
    if report is not None:
        report.setdefault("pairTravel", {})[str(index+1)] = evidence
    ok, advances = _travel_limits(progress, intervals, evidence)
    return progress[-1] >= .10 and ok, advances


def _hold_drift(xy, index, cut):
    anchor = xy[0] if index else xy[-1]
    waiting = xy[:int(np.floor(cut))+1] if index else xy[int(np.ceil(cut)):]
    return float(np.linalg.norm(waiting-anchor, axis=1).max())


def _single_travel(centers, drift, wants, report, check):
    """Measure directed progress in scene coordinates throughout the clip."""
    direction = wants["direction"]
    axis, sign = _TRAVEL[direction]
    if not centers or ("pan" in wants and (len(drift) != len(centers)-1 or None in drift)):
        check("direction", None)
        return
    positions = np.array([point[axis] for point in centers], dtype=float)
    screen = positions[-1] - positions[0]
    if "pan" in wants and axis == _TRAVEL[wants["pan"]][0]:
        positions[1:] += drift
    progress = sign * (positions - positions[0])
    observed = round(float(screen), 3)
    if "pan" in wants:
        observed = {"screen": observed, "relativeToScene": round(float(sign * progress[-1]), 3)}
    ok = progress[-1] >= .10
    # A requested vertical bounce intentionally reverses on this axis.
    # Its contacts are checked separately. Horizontal travel still applies.
    if len(centers) >= 2 and not (axis == 1 and "bounce" in wants):
        report["travel"] = {}
        continuous, _ = _travel_limits(progress, len(progress)-1, report["travel"])
        ok = ok and continuous
    check("direction", ok, observed, direction)


def _contacts(centers, height):
    """Detect a downward excursion followed by a rebound, with 4% height hysteresis."""
    hits = []
    low = peak = 0
    for i, (_, y) in enumerate(centers):
        if y > centers[peak][1]:
            peak = i
        if centers[peak][1] - y >= .04:
            if centers[peak][1] - centers[low][1] >= .04:
                # Compression can move the deepest sample by a pixel. Use
                # the middle of a short, nearly level contact, with ties
                # going to the earlier sample. No audio or cue times enter.
                first = last = peak
                while first > max(low, peak-2) and (centers[peak][1]-centers[first-1][1])*height <= 1:
                    first -= 1
                while last < min(i-1, peak+2) and (centers[peak][1]-centers[last+1][1])*height <= 1:
                    last += 1
                hits.append((first+last)//2)
            low = peak = i
        elif y < centers[low][1]:
            low = i
    return hits


def _background(frame, first, boxes, measurements, index, excluded=None):
    def outside(divisor):
        keep = ~excluded if excluded is not None else np.ones(frame.shape[:2], dtype=bool)
        for box in boxes:
            if box:
                x, y, w, h = box
                dx, dy = max(2, w//divisor), max(2, h//divisor)
                keep[max(0, y-dy):y+h+dy, max(0, x-dx):x+w+dx] = False
        return keep

    # Preserve a textured core far from the subjects. A smaller margin
    # can recover samples when foreground motion occupies most of the frame.
    core = outside(3)
    fraction = core.mean()
    if fraction < .1 or np.max(first[core].std(axis=0)) < 6:
        return None
    if fraction >= .25:
        return float(np.abs(frame - first)[core].mean())
    expanded = outside(8)
    if expanded.mean() < .25 or np.max(first[expanded].std(axis=0)) < 6:
        return None
    stats = measurements.setdefault("backgroundRecovery", {"frames": 0, "minCore": 1., "minCoverage": 1.})
    stats["frames"] += 1
    if round(float(fraction), 4) < stats["minCore"]:
        stats.update(minCore=round(float(fraction), 4), minCoreFrame=index)
    stats["minCoverage"] = min(stats["minCoverage"], round(float(expanded.mean()), 4))
    # Extra samples must never dilute drift already visible in the core.
    delta = np.abs(frame - first)
    return float(max(delta[core].mean(), delta[expanded].mean()))


def _shadow_width(frame, box, side, *, angular=False, neighbor=None):
    """Measure width at half depth. NaN marks a tracked neighbor covering the strip."""
    left, top, width, height = box
    inner, outer = (.05, .18) if angular else (.14, .26)
    near, far = max(2, round(inner*height)), round(outer*height)
    # A small box can leave only five columns in the profile. Give the
    # median a wider floor sample to resist individual compression blocks.
    if angular:
        available = left if side == "right" else frame.shape[1]-left-width
        far = max(far, min(near+8, round(.25*height), available))
    a, b = (left-far, left-near) if side == "right" else (left+width+near, left+width+far)
    start, stop = top+round(.42*height), top+round(1.55*height)
    if height < 20 or a < 0 or b > frame.shape[1] or stop > frame.shape[0]:
        return None
    if neighbor:
        x, y, w, h = neighbor
        if a < x+w and b > x and start < y+h and stop > y:
            # A glancing overlap can leave enough independent columns for
            # the median. Never sample pixels inside the neighboring box.
            keep_left, keep_right = x-a, b-(x+w)
            if max(keep_left, keep_right) < max(4, .75*(b-a)):
                return np.nan
            if keep_left > keep_right:
                b = x
            else:
                a = x+w
    profile = np.median(frame[start:stop, a:b].mean(axis=2), axis=1)
    end = max(2, round(.08*height))
    baseline = np.linspace(np.median(profile[:end]), np.median(profile[-end:]), len(profile))
    depth = baseline - profile
    peak = int(np.argmax(depth))
    if depth[peak] < 10 or not .72*height < start+peak-top < 1.25*height:
        return 0.
    active = np.flatnonzero(depth >= .5*depth[peak])
    if active[0] == 0 or active[-1] == len(profile)-1 or np.any(np.diff(active) > 1):
        return 0.
    # Interpolate each crossing to reduce quantization on small shadows.
    first, last = active[0], active[-1]
    half = .5*depth[peak]
    before = (depth[first]-half) / (depth[first]-depth[first-1])
    after = (depth[last]-half) / (depth[last]-depth[last+1])
    return (last-first+before+after)/max(width, height)


def _light_cast(frame, box, *others):
    """Estimate the red-blue balance of midtone scenery around a tracked subject."""
    h, w = frame.shape[:2]
    left, top, width, height = box
    # Sample the field on a coarse grid, skipping the subject and saturated patches.
    rgb = frame[::4, ::4].astype(np.float32)
    y, x = np.ogrid[:h:4, :w:4]
    outside = (x < left) | (x >= left+width) | (y < top) | (y >= top+height)
    for bx, by, bw, bh in others:
        outside &= (x < bx) | (x >= bx+bw) | (y < by) | (y >= by+bh)
    level = rgb.mean(axis=2)
    red, green, blue = rgb.transpose(2, 0, 1)
    valid = (outside & (level >= 32) & (level <= 225) & (np.ptp(rgb, axis=2) <= .26*level)
             & (abs(green - (red+blue)/2) <= 5))
    balance = (red-blue) / np.maximum(level, 1)
    medians = []
    for half in (x < w/2, x >= w/2):
        for band in (y < h/2, y >= h/2):
            patch = balance[valid & half & band]
            if patch.size < max(12, level.size // 16):
                return None
            medians.append(np.median(patch))
    return medians


def _check_lighting(measurements, wants, visible, fps, frames, check):
    if "shadow_softness" in wants:
        widths = measurements["shadow_softness"]
        if not visible or len(widths) != frames:
            check("shadow_softness", None)
        else:
            softness = wants["shadow_softness"]
            shapes = wants.get("pair_boxes", [bool(wants.get("box"))])
            bounds = []
            # Never credit a hidden strip. A measured mismatch on the other
            # subject still rules out a joint match in the same frame.
            # None indicates a clipped or undersized strip. Such a shot
            # cannot pass, but usable frames can still disprove the request.
            clipped = np.array([[value is None for value in row] for row in widths])
            samples = np.asarray(widths, dtype=float)
            hidden = np.isnan(samples) & ~clipped
            matches = np.ones(frames, dtype=bool)
            possible = matches.copy()
            for angular, values in zip(shapes, samples.T):
                cutoff = .20 if angular else .26
                lower, upper = (.08, cutoff) if softness == "hard" else (cutoff, .5)
                hit = (values >= lower) & (values < upper)
                matches &= hit
                possible &= hit | np.isnan(values)
                bounds.append(f"[{lower}, {upper})")
            start, count, size = _weakest_window(matches, fps, frames)
            verdict = count >= .8*size and not clipped.any()
            if not verdict and (hidden.any() or clipped.any()):
                # If even counting every unknown as correct cannot rescue a
                # window, report that window as direct evidence of failure.
                worst, best, length = _weakest_window(possible, fps, frames)
                if best >= .8*length:
                    verdict = None
                else:
                    start, size = worst, length
                    count = int(matches[start:start+size].sum())
            ratios = [round(float(np.nanmedian(col)), 4) if np.isfinite(col).any() else None for col in samples.T]
            check("shadow_softness", verdict,
                  {"startFrame": start, "matches": count, "frames": size,
                   "obscuredFrames": int(hidden[start:start+size].any(axis=1).sum()),
                   "clippedOrSmallFrames": int(clipped.any(axis=1).sum()),
                   "medianWidthRatio": ratios[0] if len(ratios) == 1 else ratios},
                  f"{softness} shadow width in {' and '.join(bounds)} of subject size in >= 80% of each window")
    if "light_cast" in wants:
        casts = measurements["light_cast"]
        if visible and len(casts) == frames and all(c is not None for c in casts):
            values = np.asarray(casts)
            tone = wants["light_cast"]
            matches = values >= .035 if tone == "warm" else values <= -.115
            start, hits_cast, size = _weakest_window(matches.sum(axis=1) >= 3, fps, frames)
            check("light_cast", hits_cast >= .8*size,
                  {"startFrame": start, "matches": hits_cast, "frames": size,
                   "medianRedMinusBlueRatio": round(float(np.median(values)), 4)},
                  f"{tone} in at least three quadrants in >= 80% of each window")
        else:
            check("light_cast", None)
    if "light_side" in wants:
        contrast = measurements["light_side"]
        if not visible or len(contrast) != frames or any(None in row for row in contrast):
            check("light_side", None)
            return
        side = wants["light_side"]
        sign = 1 if side == "right" else -1
        values = np.asarray(contrast)
        # Require the requested light on every subject in the same frames.
        start, matches, size = _weakest_window((sign*values >= 12).all(axis=1), fps, frames)
        medians = np.median(values, axis=0).round(3).tolist()
        check("light_side", matches >= .8*size,
              {"startFrame": start, "matches": matches, "frames": size,
               "medianRightMinusLeft": medians[0] if len(medians) == 1 else medians},
              f"{side} brighter by >= 12 in >= 80% of each window")


def _lit_box(frame, pixels):
    """Exclude tinted floor reflections only when two chroma cutoffs agree on the box."""
    x, y = pixels
    if len(x) < 100:
        return None
    strength = np.ptp(frame[y, x], axis=1)
    peak = np.percentile(strength, 99)

    def locate(fraction, minimum):
        keep = strength >= fraction*peak
        if keep.mean() < minimum:
            return None
        return _patch(frame, (x[keep], y[keep]), box=True, lit=True)

    core = locate(.44, .70)
    if not core:
        return None
    left, top, width, height = core[2]

    def agrees(point):
        if not point:
            return False
        # Compare all four edges, including the ends of the dim face.
        dx, dy, dw, dh = np.subtract(point[2], core[2])
        return max(abs(dx), abs(dy), abs(dx+dw), abs(dy+dh)) <= 3

    if np.mean(strength >= .44*peak) >= .8:
        outer = locate(.34, .8)
        if agrees(outer):
            return outer
        # The original hue mask can preserve small corners lost under
        # stronger cutoffs. Still require agreement with the 44% core.
        if 22 <= min(width, height) <= 26:
            outer = _patch(frame, pixels, box=True, lit=True)
            if agrees(outer):
                return outer
    # A small face can pick up a substantial reflection below it.
    # Reject distant or lateral blobs before discounting that reflection.
    if (22 <= min(width, height) <= 26 and x.min() >= left-3 and x.max() < left+width+3
            and y.min() >= top-3 and y.max() < top+1.6*height and agrees(locate(.54, .70))):
        return core
    return None


def _ball_spans(frame, hue, box):
    """Measure the dim lower rim when compression shortens the hue mask."""
    left, top, width, height = box
    if width-height < 4 or height < .85*width:
        return width, height
    # Require a continuous dark extension of the central fifth. A brighter
    # floor reflection or a detached patch cannot extend the diameter.
    end = top+height
    strip = frame[end-2:end+round(.06*width), left+2*width//5:left+3*width//5]
    limit = np.median(strip[:2].max(axis=2)) + 5
    for row in strip[2:]:
        chroma = row - row.min(axis=1, keepdims=True)
        strength = chroma.max(axis=1)
        matches = np.max(abs(chroma-strength[:, None]*hue), axis=1) <= .31*strength
        if np.mean(matches & (strength > 18) & (row.max(axis=1) <= limit)) < .7:
            break
        height += 1
    return width, height


def _box_light_contrast(frame, box):
    """Measure a brightness step between two visible faces of a box."""
    left, top, width, height = box
    # Chroma subsampling can trim a nominal 24-pixel face by two pixels
    # on either axis. At 22 we still have seven rows and two-column strips.
    if min(width, height) < 22:
        return None
    # Stay below the top face and away from the silhouette and floor.
    rgb = frame[top+2*height//5:top+7*height//10, left:left+width].astype(np.float32)
    # Approximate the diffuse component on a saturated dielectric.
    # Neutral reflections add similar energy to all three linear channels.
    crop = (rgb.max(axis=2)**2.2 - rgb.min(axis=2)**2.2)**(1/2.2)
    # Keep the sampling strip inside a narrow face even when the hue
    # mask misses its outermost pixels at low resolution.
    margin = 2 if width < 40 else round(.08*width)
    a = np.median(crop[:, margin:2*margin], axis=1)
    b = np.median(crop[:, -2*margin:-margin], axis=1)
    contrast = float(np.median(b-a))
    # Require a common interior edge across rows. A smooth gradient can
    # have equal end-to-end contrast without any change of face.
    span = max(2, round(.12*width))
    profile = crop[:, margin:-margin]
    steps = profile[:, span:] - profile[:, :-span]
    if np.max(np.median(np.sign(contrast)*steps, axis=0)) < .6*abs(contrast):
        return 0.
    return contrast


def _light_contrast(frame, box):
    """Median right-minus-left brightness at mirrored points inside the disk."""
    left, top, width, height = box
    if min(width, height) < 16:
        return None
    # Stay inside the silhouette. Use the brightest channel to retain
    # shading on saturated blue and red surfaces. Ignore isolated glints.
    crop = frame[top + height//5:top + 3*height//5, left:left + width].max(axis=2)
    inner = slice(width//6, 2*width//5)
    return float(np.median(np.subtract(crop[:, ::-1][:, inner], crop[:, inner], dtype=np.int16)))


def _box_surface_sample(frame, box):
    """Measure a sustained neutral highlight between darker parts of the broad face."""
    contrast = _box_light_contrast(frame, box)
    if contrast is None:
        return None
    left, top, width, height = box
    face = frame[top+2*height//5:top+7*height//10, left:left+width]
    profile = np.median(face.min(axis=2), axis=0)
    # Allow the reflection to shift. Require a bright patch, not one
    # column or the brightness step where two faces meet.
    core = profile[round(.45*width):round(.78*width)]
    peak = np.max(np.minimum(core[:-1], core[1:]))
    flanks = (profile[round(.34*width):round(.45*width)], profile[round(.78*width):round(.88*width)])
    lift = peak - max(np.median(strip) for strip in flanks)
    return float(max(0, lift)), abs(contrast)


def _surface_sample(frame, box):
    """Measure broad shading and bright neutral highlights inside a colored disk."""
    left, top, width, height = box
    if min(width, height) < 16:
        return None
    y, x = np.ogrid[:height, :width]
    core = ((x+.5)/width-.5)**2 + ((y+.5)/height-.5)**2 < .39**2
    pixels = frame[top:top+height, left:left+width][core]
    # A white glint lifts even the weakest channel. Compare percentiles
    # instead of letting a single bright codec artifact decide the finish.
    lift = np.ptp(np.percentile(pixels.min(axis=1), [75, 99]))
    shading = np.ptp(np.percentile(pixels.max(axis=1), [10, 90]))
    return float(lift), float(shading)


def _check_finish(samples, finish, fps, frames, check, key="finish", *, angular=False):
    if len(samples) != frames or None in samples:
        check(key, None)
        return
    matte = finish == "matte"
    minimum = 12 if angular else 24
    matches = [shade >= minimum and (lift <= 20 if matte else lift >= 40) for lift, shade in samples]
    start, hits, size = _weakest_window(matches, fps, frames)
    lift, shade = np.median(samples, axis=0)
    check(key, hits >= .8*size,
          {"startFrame": start, "matches": hits, "frames": size,
           "medianHighlightLift": round(float(lift), 2), "medianShading": round(float(shade), 2)},
          f"{finish} highlight lift {'<= 20' if matte else '>= 40'} and shading >= {minimum} in >= 80% of each window")


def _field_metrics(native, previous, rgb):
    """Scan every decoded pixel for solid color and adjacent-frame change."""
    # Bound the signed difference buffer even at 4K. Channels must match
    # together at the same pixel. Widen before subtracting unsigned bytes.
    hits = delta = 0
    rows = max(1, 65536 // native.shape[1])
    for top in range(0, len(native), rows):
        block = native[top:top+rows]
        if rgb is not None:
            valid = np.ones(block.shape[:2], dtype=bool)
            for channel, value in enumerate(rgb):
                valid &= block[..., channel] >= value - 8
                valid &= block[..., channel] <= value + 8
            hits += np.count_nonzero(valid)
        if previous is not None:
            diff = np.subtract(block, previous[top:top+rows], dtype=np.int16)
            delta += int(np.abs(diff, out=diff).sum())
    return float(hits / (native.shape[0] * native.shape[1])), delta / native.size


def _wipe_fields(native, direction, before, after):
    """Infer the front from the strongest channel, then test spatial order in RGB."""
    vertical = direction in ("up", "down")
    channel = int(np.abs(np.subtract(before, after)).argmax())
    profile = native[..., channel].mean(axis=1 if vertical else 0)
    front = int(np.count_nonzero(abs(profile-after[channel]) < abs(profile-before[channel])))
    bands = native if vertical else native.transpose(1, 0, 2)
    if direction in ("left", "up"):
        bands = bands[::-1]
    # Allow chroma bleed at the measured seam only, never on a full-field hold.
    margin = 2 if 0 < front < len(profile) else 0
    incoming = bands[:max(0, front-margin)]
    outgoing = bands[front+margin:]
    hits = sum(len(region)*_field_metrics(region, None, rgb)[0]
               for region, rgb in ((incoming, after), (outgoing, before)) if len(region))
    return front, len(profile), hits / max(1, len(incoming)+len(outgoing))


def _video_timing(clock, frames, fps, check):
    """Return the measured rate only when frame indices represent playback times."""
    if clock is None:
        check("video_timing", None, None, "ffprobe presentation timestamps")
        return None
    if clock.packets != frames or abs(clock.rate-fps) > .01:
        check("video_timing", False, {"packets": clock.packets, "fps": clock.rate}, {"frames": frames, "fps": fps})
        return None
    check("video_timing", clock.continuous,
          {"frame": clock.worst_frame, "errorFrames": round(clock.error_frames, 5)},
          "within 0.1 frame of constant cadence from time zero")
    return clock.rate if clock.continuous else None


def _video(path, wants):
    # Avoid silently duplicating or dropping frames to enforce a constant rate.
    reader = imageio_ffmpeg.read_frames(str(path), input_params=["-xerror"],
                                       output_params=["-map", "0:v:0", "-fps_mode", "passthrough"])
    rgb = np.asarray(wants.get("rgb", [0, 0, 0]), dtype=float)
    hue = (rgb - rgb.min()) / max(1., np.ptp(rgb))
    track = (wants.get("ball") or wants.get("box")) and np.ptp(rgb) >= 32
    observations, drift, paired = [], [], []
    retries = set()
    metrics = ("light_side", "light_cast", "shadow_softness", "finish", "finish_1", "finish_2", "diameter", "box_width")
    measurements = {key: [] for key in metrics if key in wants}
    hues = []
    colors = next((wants[k] for k in ("collision", "tracks", "paths", "placement", "following", "crossing", "orbit", "face_pass") if k in wants), [])
    # Keep prompt indices even when two nonadjacent subjects share a mask.
    groups = {}
    for i, color in enumerate(colors):
        groups.setdefault(tuple(color), []).append(i)
    face = None
    for color in groups:
        target = np.asarray(color)
        hues.append((target - target.min()) / np.ptp(target))
    change, coverage, frames = 0., 1., 0
    field_rgb = rgb if wants.get("solid") and "rgb" in wants else None
    last_raw = None
    if field_rgb is not None or wants.get("still"):
        measurements["fullFrame"] = {"pixelStride": 1}
    previous = None
    last_disk = None
    previous_marks, setting_pairs = None, []
    anchor_offset = 0.
    first_water = last_water = None
    first_particles = current_particles = None
    ridge_history = deque()
    try:
        meta = next(reader)
        fps = meta["fps"]
        w, h = meta["size"]
        if not 1 <= fps <= MAX_FPS or w * h > 4096 * 2160:
            raise ValueError("unsupported video format")
        step = max(1, (max(w, h) + 319) // 320)
        for raw in reader:
            if frames >= (MAX_SECONDS + 1) * fps:
                raise ValueError("video too long")
            native = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
            if wants.get("skyline") and min(h, w) >= 120:
                setting_pairs.append(lit_skyline(native))
            frame = native[::step, ::step].astype(np.int16)
            if "color_edit" in wants or "color_sequence" in wants:
                # Keep scalar evidence until we know the exact presentation rate.
                if raw != last_raw:
                    mean = native.mean(axis=(0, 1))
                    if "wipe" in wants:
                        front, extent, fraction = _wipe_fields(native, wants["wipe"], *wants["color_edit"][:2])
                        measurements["wipe_extent"] = extent
                    else:
                        fraction, _ = _field_metrics(native, None, np.rint(mean))
                    if "sequence_wipes" not in wants:
                        coverage = min(coverage, fraction)
                if "sequence_wipes" in wants:
                    measurements.setdefault("uniformity", []).append(fraction)
                    edits = wants["color_sequence"]
                    for i, direction in enumerate(wants["sequence_wipes"]):
                        if not direction:
                            continue
                        # Include both adjacent holds and allow for rounded decoder fps.
                        lo = sum(edits[i-1][2:]) if i else 0
                        hi = edits[i+1][2] if i+1 < len(edits) else float("inf")
                        if lo*(fps-.01) <= frames <= hi*(fps+.01):
                            samples = measurements.setdefault("fronts", {}).setdefault(i, {})
                            if raw == last_raw and frames-1 in samples:
                                samples[frames] = samples[frames-1]
                            else:
                                samples[frames] = _wipe_fields(native, direction, *edits[i][:2])
                if "wipe" in wants:
                    measurements.setdefault("wipe_fronts", []).append(front)
                measurements.setdefault("field_colors", []).append(mean)
                last_raw = raw
            if "fullFrame" in measurements:
                # Identical frames preserve coverage and contribute zero change.
                if raw != last_raw:
                    prior = (np.frombuffer(last_raw, np.uint8).reshape(native.shape)
                             if last_raw is not None and wants.get("still") else None)
                    fraction, delta = _field_metrics(native, prior, field_rgb)
                    if field_rgb is not None and (not frames or fraction < coverage):
                        coverage = fraction
                        measurements["fullFrame"]["lowestCoverageFrame"] = frames
                    if delta > change:
                        change = delta
                        measurements["fullFrame"]["largestChangeFrame"] = frames
                    del prior
                last_raw = raw
            candidates = []
            point = _single_subject(frame, hue, box=wants.get("box", False), candidates=candidates) if track else None
            if (track and not point and not candidates and wants.get("box")
                    and ("light_side" in wants or "finish" in wants)):
                point = _lit_box(frame, _hue_pixels(frame, hue))
            # Measure background and lighting now. A provisional box can
            # only contribute to a passing delivery after the run is confirmed.
            candidate = candidates[0] if candidates and len(candidates) == 1 else None
            region = point or candidate
            box = region[2] if region else None
            if "box_width" in measurements and box:
                measurements["box_width"].append(box[2]/frame.shape[1])
            if "diameter" in measurements and box:
                spans = _ball_spans(frame, hue, box) if any(k in wants for k in ("bounce", "starfield", "ocean")) else box[2:]
                measurements["diameter"].append([size/frame.shape[1] for size in spans])
            if "shadow_softness" in measurements and track:
                width = _shadow_width(frame, box, wants["light_side"], angular=bool(wants.get("box"))) if box else None
                measurements["shadow_softness"].append([width])
            if "light_cast" in measurements and track:
                measurements["light_cast"].append(_light_cast(frame, box) if box else None)
            if "light_side" in measurements and track:
                contrast_fn = _box_light_contrast if wants.get("box") else _light_contrast
                measurements["light_side"].append([contrast_fn(frame, box) if box else None])
            if "finish" in measurements:
                sample = _box_surface_sample if wants.get("box") else _surface_sample
                measurements["finish"].append(sample(frame, box) if box else None)
            pair_boxes = []
            if hues:
                pixels = [_hue_pixels(frame, c) for c in hues]
                shapes = wants.get("pair_boxes", [False]*len(colors))
                if wants.get("mirror") and last_disk:
                    # A bright reflected image shares the source hue. Exclude
                    # the tracked stationary mirror from the outer silhouette.
                    left, top, size, _ = last_disk[2]
                    x, y = pixels[0]
                    outer = (x-left-size/2)**2 + (y-top-size/2)**2 > (size/2)**2
                    pixels[0] = x[outer], y[outer]
                    # Compression can leave disconnected colored specks just
                    # beyond the rim. Keep the outer silhouette intact.
                    if outer.sum() >= 16:
                        main = _dominant_component(*pixels[0])
                        if main is not None and len(main[0]) >= .95 * outer.sum():
                            pixels[0] = main
                # Depth checks need unmodified area counts for partial silhouettes.
                contrast = (wants.get("tracks") or wants.get("paths") or wants.get("following") or wants.get("placement")
                            or (wants.get("orbit") and not wants.get("mirror")))
                locate = _subject_patch if contrast else _patch
                pair = [None]*len(colors)
                for indices, mask in zip(groups.values(), pixels):
                    if len(indices) == 1:
                        i = indices[0]
                        if shapes[i] and "light_side" in wants:
                            pair[i] = _lit_box(frame, mask)
                        if pair[i] is None:
                            pair[i] = locate(frame, mask, box=shapes[i])
                        if (pair[i] is None and wants.get("collision") and wants.get("ocean")
                                and len(mask[0]) >= 64):
                            pair[i] = _contrast_disk(frame, mask)
                            if pair[i] and len(mask[0]) <= frame.shape[0]*frame.shape[1]*.05:
                                retries.add((frames, i))
                        if pair[i] is None and wants.get("collision") and len(mask[0]) > frame.shape[0]*frame.shape[1]*.1:
                            # A cool backdrop can share a disk's hue. Require
                            # an independently visible high-chroma silhouette.
                            x, y = mask
                            pair[i] = _strong_subject(frame, x, y, np.ptp(frame[y, x], axis=1), False)
                    else:
                        i, j = indices
                        pair[i], pair[j] = _shape_pair(frame, mask, [shapes[i], shapes[j]])
                if wants.get("collision") and pair.count(None) == 1:
                    i = pair.index(None)
                    pair[i] = _contact_disk(frame, pixels[i], pair[max(0, i-1):i+2])
                    if pair[i]:
                        retries.add((frames, i))
                if wants.get("mirror"):
                    # Keep tracking after a missed sample so counts reflect
                    # actual detections. Limit full-frame searches on blanks.
                    search = last_disk is not None or frames % 12 == 0
                    disk = neutral_disk(frame, pair[0], last_disk, box=shapes[0]) if pair[0] and search else None
                    if disk is not None:
                        last_disk = disk
                    pair.append(disk)
                pair_boxes = [p[2] for p in pair if p]
                if "light_side" in measurements and len(pair) == 2 and all(pair):
                    if "shadow_softness" in measurements:
                        measurements["shadow_softness"].append([
                            _shadow_width(frame, bounds, wants["light_side"], angular=angular,
                                          neighbor=pair_boxes[1-i])
                            for i, (angular, bounds) in enumerate(zip(shapes, pair_boxes))
                        ])
                    if "light_cast" in measurements:
                        measurements["light_cast"].append(_light_cast(frame, *pair_boxes))
                    if "light_side" in measurements:
                        measurements["light_side"].append([
                            (_box_light_contrast if angular else _light_contrast)(frame, bounds)
                            for angular, bounds in zip(shapes, pair_boxes)
                        ])
                # Keep prompt indices even if one silhouette is missing.
                for i, point in enumerate(pair, 1):
                    if f"finish_{i}" in measurements:
                        sample = _box_surface_sample if shapes[i-1] else _surface_sample
                        measurements[f"finish_{i}"].append(sample(frame, point[2]) if point else None)
                if wants.get("face_pass"):
                    if not frames:
                        face = neutral_face(frame, pair[0])
                    sample = face_sample(pixels[0], face)
                    paired.append((sample, face))
                    if face and sample[0] is not None:
                        left, right, y0, r = face
                        pair_boxes = [(left-r, y0-2*r, right-left+r, 4*r),
                                      (round(sample[0])-r, y0-r, 2*r, 2*r)]
                elif wants.get("crossing"):
                    paired.append((pair, [len(x) for x, _ in pixels]))
                elif wants.get("paths"):
                    # Preserve the other track if one subject is obscured.
                    paired.append((pair, None))
                elif (wants.get("placement") or wants.get("following")) and all(pair):
                    extent = frame.shape[0] if wants.get("heading") in ("up", "down") else frame.shape[1]
                    paired.append((pair, frame.shape[1::-1] if wants.get("placement") else extent))
                    for is_box, bounds in zip(shapes, pair_boxes):
                        if is_box and "box_width" in measurements:
                            measurements["box_width"].append(bounds[2]/frame.shape[1])
                        if not is_box and "diameter" in measurements:
                            measurements["diameter"].append([span/frame.shape[1] for span in bounds[2:]])
                elif wants.get("collision"):
                    paired.append((pair, frame.shape[1]))
                elif all(pair):
                    evidence = (aligned_reflection(native, step, pair[0], disk, hues[0])
                                if wants.get("mirror") else frame.shape[1])
                    paired.append((pair, evidence))
            if wants.get("weather") and 12 <= fps <= 60 and 120 <= h <= 1080:
                if wants.get("camera"):
                    current_particles = np.zeros(frame.shape[:2], dtype=bool)
                marks = particles(native, wants["weather"], boxes=[box] if box else pair_boxes, step=step,
                                  excluded=current_particles)
                if not frames:
                    first_particles = current_particles
                if previous_marks is not None:
                    setting_pairs.append(falling(previous_marks, marks, native.shape, fps, wants["weather"]))
                previous_marks = marks
            elif wants.get("starfield") and min(h, w) >= 120:
                marks = star_centers(native, boxes=[box] if box else pair_boxes, sample_step=step)
                # Vote along the travel axis so the inferred shift is
                # measured in frame heights for vertical tracking.
                if marks is not None and wants.get("pan") in ("up", "down"):
                    marks = marks.T
                if frames and wants.get("pan"):
                    offset = star_pan_offset(previous_marks, marks)
                    drift.append(None if offset is None else anchor_offset + offset)
                    setting_pairs.append(offset is not None)
                    # A tracking shot can cross most of the frame. Re-anchor
                    # while enough stars are still visible in both views.
                    if wants.get("tracking") and offset is not None and abs(offset) >= .09:
                        anchor_offset += offset
                        previous_marks = marks
                elif frames:
                    setting_pairs.append(persistent_stars(previous_marks, marks))
                if not frames or not (wants.get("camera") or wants.get("pan")):
                    previous_marks = marks
            if wants.get("ocean") and min(frame.shape[:2]) >= 90:
                view = water_view(frame, [box] if box else pair_boxes)
                if frames:
                    setting_pairs.append(wave_motion(last_water, view))
                    if wants.get("camera"):
                        drift.append(sky_drift(first_water, view))
                else:
                    first_water = view
                last_water = view
            if track:
                observations.append((point, candidate))
            if previous is None:
                first, first_box, first_pair = frame, box, pair_boxes
            else:
                if wants.get("camera") and not wants.get("ocean"):
                    boxes = (first_box, box, *first_pair, *pair_boxes)
                    excluded = first_particles | current_particles if first_particles is not None else None
                    drift.append(_background(frame, first, boxes, measurements, frames, excluded))
                elif wants.get("pan") and not wants.get("starfield"):
                    drift.append(pan_offset(first, frame, [first_box] if first_box else first_pair,
                                            [box] if box else pair_boxes))
            if wants.get("mountain_range") and min(h, w) >= 120:
                paired_pan = wants.get("pan") and len(pair_boxes) == 2 and any(
                    k in wants for k in ("paths", "tracks", "following", "orbit"))
                flanks = {} if paired_pan else None
                samples = {} if paired_pan else None
                fh, fw = frame.shape[:2]
                bounds = [(x/fw, y/fh, bw/fw, bh/fh) for x, y, bw, bh in ([box] if box else pair_boxes)]
                peaks = ridge_peaks(native, flanks=flanks, samples=samples, boxes=bounds)
                seen = len(peaks) >= 3
                if paired_pan:
                    shift = drift[-1] if drift else 0.
                    while ridge_history and frames - ridge_history[0][0] > fps/2:
                        ridge_history.popleft()
                    if seen and shift is not None:
                        ridge_history.append((frames, peaks, shift, samples))
                    elif shift is not None and any(covered_peak(reference, peaks, shift-offset, bounds, prior, flanks)
                                                   for _, reference, offset, prior in ridge_history):
                        measurements["covered_frames"] = measurements.get("covered_frames", 0) + 1
                        seen = True
                setting_pairs.append(seen)
            previous = frame
            frames += 1
    finally:
        reader.close()
    if not frames:
        raise ValueError("no frames")
    if wants.get("collision"):
        paired = _confirmed_contacts(paired, retries)
    if wants.get("face_pass"):
        paired[-1] = (paired[-1][0], neutral_face(previous, pair[0]))
    measurements["sampleHeight"] = previous.shape[0]
    centers = _grid_track(observations, previous.shape, measurements)
    return frames, fps, centers, coverage, change, drift, track, step, paired, setting_pairs, measurements


def _placement(paired, frames, wants, check):
    """Check both decoded silhouettes throughout the requested static arrangement."""
    check("two_subjects", len(paired) == frames, len(paired), frames)
    if len(paired) != frames:
        check("relative_position", None)
        return
    relation = wants["position"]
    axis = 1 if relation in ("above", "below") else 0
    sign = 1 if relation in ("above", "left of") else -1
    centers = np.array([[point[:2] for point in pair] for pair, _ in paired])
    gap = sign*(centers[:, 1, axis]-centers[:, 0, axis])
    radii = np.array([sum(p[2][axis+2] for p in pair)/(2*size[axis]) for pair, size in paired])
    check("relative_position", np.all(gap > radii), round(float(gap.min()), 4), relation)
    drift = float(np.ptp(centers, axis=0).max())
    check("position_hold", drift <= .025, round(drift, 4), "center drift <= 2.5% on each axis")
    if "separation" in wants:
        check("position_spacing", np.max(abs(gap-wants["separation"])) <= .025,
              [round(float(v), 4) for v in (gap.min(), gap.max())], wants["separation"])


def _following(paired, frames, wants, check, drift=()):
    """Measure shared axial travel, actor order and spacing in every decoded frame."""
    check("two_subjects", len(paired) == frames, len(paired), frames)
    if len(paired) != frames or frames < 6:
        check("follow_motion", None)
        return
    centers = np.array([[point[:2] for point in pair] for pair, _ in paired], dtype=float)
    screen = centers[-1] - centers[0]
    if wants.get("pan"):
        if len(drift) != frames-1 or None in drift:
            check("follow_motion", None)
            return
        centers[1:, :, 0] += np.asarray(drift)[:, None]
    x = centers[:, :, 0]
    heading = wants["heading"] or ("left" if x[-1, 1] < x[0, 1] else "right")
    axis, sign = _TRAVEL[heading]
    along = sign*centers[:, :, axis]
    progress = along - along[0]
    moving = all(track[-1] >= .1 and _travel_limits(track, frames-1, {})[0] for track in progress.T)
    level = np.ptp(centers[:, :, 1-axis]) <= .05
    observed = np.round(progress[-1], 4).tolist()
    if wants.get("pan"):
        observed = {"screen": np.round(screen[:, axis], 4).tolist(),
                    "relativeToScene": np.round(sign*progress[-1], 4).tolist()}
    check("follow_motion", moving and level, observed, heading)
    gap = along[:, 1]-along[:, 0]
    radii = np.array([sum(point[2][2+axis] for point in pair)/(2*extent) for pair, extent in paired])
    check("follow_order", np.all(gap > radii), round(float(gap.min()), 4), "follower trails without overlap")
    requested = wants.get("separation")
    stable = np.ptp(gap) <= .035
    if requested is not None:
        stable = stable and np.max(abs(gap-requested)) <= .025
    check("follow_spacing", stable, [round(float(v), 4) for v in (gap.min(), gap.max())],
          requested if requested is not None else "steady center spacing")


def _crossing_continuity(paired, front, fraction, axis, minimum, check):
    """Test the exposed tracks and require one continuous loss of rear area."""
    rear = fraction[:, 1-front]
    # On either approach to maximum cover, area should only decrease.
    # Allow fluctuations from the codec and the changing visible outline.
    recovery = max(float(np.max(side - np.minimum.accumulate(side)))
                   for side in (rear[:minimum+1], rear[minimum:][::-1]))
    anchor = np.array(paired[0][0][1][:2])
    target_drift = lateral = 0.
    track = []
    for n, (pair, _) in enumerate(paired):
        # A clipped silhouette shifts its apparent center. Apply the same
        # exposed-area threshold as the timing fit to the rear actor.
        for actor, point in enumerate(pair):
            if actor != front and 0 < n < len(paired)-1 and rear[n] < .95:
                continue
            if not point:
                # At a shared edge compression can spoil a single foreground
                # outline. Require intact area and both neighboring detections.
                if (actor == front and rear[n] < .90 and .90 <= fraction[n, front] <= 1.10
                        and 0 < n < len(paired)-1 and paired[n-1][0][front] and paired[n+1][0][front]):
                    continue
                check("crossing_continuity", False, {"frame": n, "missingActor": actor+1},
                      "visible subject tracked outside cover")
                return
            if actor == 1:
                target_drift = max(target_drift, float(np.linalg.norm(point[:2]-anchor)))
            else:
                lateral = max(lateral, abs(float(point[1-axis]-anchor[1-axis])))
                track.append((n, point[axis]))
    times, positions = np.asarray(track).T
    sign = 1 if positions[-1] > positions[0] else -1
    progress = sign*(positions-positions[0])
    reverse = float(np.max(np.maximum.accumulate(progress)-progress))
    # The speed may change at alignment. Bound steps on each side using
    # the observed travel to the target and the number of elapsed frames.
    distances = abs(positions[[0, -1]]-anchor[axis])
    durations = np.maximum(1, [minimum, len(paired)-1-minimum])
    limits = np.maximum(1/16, 3*distances/durations)
    steps = np.diff(progress)/np.diff(times)
    limit = np.where(times[1:] <= minimum, limits[0], limits[1])
    ok = (target_drift < .035 and lateral <= .06 and reverse <= .025
          and recovery <= .22 and np.all(steps <= limit))
    check("crossing_continuity", ok,
          {"targetDrift": round(target_drift, 4), "lateralDrift": round(lateral, 4),
           "backtrack": round(reverse, 4), "areaRecovery": round(recovery, 4),
           "largestStep": round(float(steps.max()), 4)},
          "fixed target, steady travel and one interval of cover")


def _crossing(paired, front, check, boxes, *, timed=False, route=None):
    """Check a pass by measuring the disappearance and return of the rear hue."""
    if len(paired) < 12:
        check("occlusion", None)
        return
    start, end = paired[0][0], paired[-1][0]
    visible = all(start + end)
    check("separate_endpoints", visible)
    if not visible:
        return
    stationary = np.array(start[1][:2])
    change = np.linalg.norm(np.array(end[1][:2]) - stationary)
    axis = int(route in ("top to bottom", "bottom to top"))
    offsets = [pair[0][axis] - stationary[axis] for pair in (start, end)]
    if route:
        sign = -1 if route in ("right to left", "bottom to top") else 1
        check("crossing_direction", sign*offsets[0] <= -.1 and sign*offsets[1] >= .1,
              [round(d, 3) for d in offsets], route)
    crossed = min(offsets) <= -.1 and max(offsets) >= .1 and change < .035
    check("changes_sides", crossed, [round(x, 3) for x in offsets], "opposite sides of fixed target")
    areas = np.array([counts for _, counts in paired], dtype=float)
    baseline = np.mean(areas[[0, -1]], axis=0)
    fraction = areas / baseline
    rear = fraction[:, 1-front]
    i = int(np.argmin(rear))
    _crossing_continuity(paired, front, fraction, axis, i, check)
    # A smaller disk can leave the corners of a larger box visible even at
    # perfect alignment. Require loss of at least 80% of the disk footprint
    # in this case, bounded below by 40% of the rear area.
    required = .62
    if boxes[1-front] and not boxes[front]:
        required = min(required, max(.4, .8 * baseline[front] / baseline[1-front]))
    # A full silhouette occupies a larger fraction of the shorter image axis.
    near = [(n, pair[0][axis] - stationary[axis]) for n, (pair, _) in enumerate(paired) if all(pair)
            and abs(pair[0][axis] - stationary[axis]) < (.28 if axis else .16)
            and abs(pair[0][1-axis] - stationary[1-axis]) < .06]
    approach = (any(n < i and dx * offsets[0] > 0 for n, dx in near)
                and any(n > i and dx * offsets[1] > 0 for n, dx in near))
    partial = (rear > .15) & (rear < .88)
    gradual = partial[:i].any() and partial[i+1:].any()
    foreground = paired[i][0][front]
    centered = foreground is not None and np.linalg.norm(np.array(foreground[:2]) - stationary) < .05
    overlap = 1 - rear[i] > required and fraction[:, front].min() > .65 and centered and approach and gradual
    check("occlusion", overlap, {"frame": i, "rearFraction": round(float(rear[i]), 3),
                                 "minimumFrontFraction": round(float(fraction[:, front].min()), 3),
                                 "partialBeforeAndAfter": bool(gradual)},
          f"rear loss above {required:.1%}, foreground above 65% at the crossing")
    if not timed or not overlap:
        return None
    # A smaller mover can vanish for several frames. Estimate alignment
    # from fully exposed motion on each side, independently of the prompt.
    estimates = []
    for side in (range(i), range(len(paired)-1, i, -1)):
        points = []
        for n in side:
            mover = paired[n][0][0]
            if not mover:
                break
            distance = mover[axis]-stationary[axis]
            target = paired[n][0][1]
            if target and .90 <= rear[n] < .95:
                # Weather can briefly reduce the rear hue before the
                # silhouettes meet. Keep measured centers only while
                # their decoded bounds still have a clear gap.
                a, b = sorted((mover[2], target[2]), key=lambda rect: rect[axis])
                if b[axis] - (a[axis] + a[axis+2]) >= 2:
                    points.append((n, distance))
                    continue
            if rear[n] < .95:
                # On the short axis a box can cover most of the approach.
                # A foreground mover remains visible during overlap. Use its
                # intact silhouette until it reaches the central region.
                if not axis or front != 0 or fraction[n, front] < .90 or abs(distance) < .04:
                    break
            points.append((n, distance))
        if len(points) < 3:
            return None
        t, x = np.asarray(points).T
        speed, offset = np.polyfit(t, x, 1)
        if abs(speed) < 1e-6 or np.max(abs(x-(speed*t+offset))) > .015:
            return None
        estimates.append(round(float(-offset/speed), 2))
    return estimates, rear, required


def _beat_times(wants, duration):
    count = len(wants["handoffs"]) + 1
    return [0., *(duration*i/count if t is None else t for i, t in enumerate(wants["handoffs"], 1)), duration]


def _sequence_tracks(paired, fps, duration, wants, check):
    """Fit independent travel distances to the requested windows, keeping idle actors fixed."""
    times = np.asarray(_beat_times(wants, duration)) * fps
    if np.min(np.diff(times)) < 3 - 1e-6 or abs(len(paired) - duration*fps) > .5:
        check("motion_timing", None)
        return
    frames = np.arange(len(paired))
    ramps, shared = [], []
    for window, (a, b) in enumerate(zip(times, times[1:])):
        ramps.append(np.clip((frames-a)/(b-a), 0., 1.))
        moves = [beat for beat, w in zip(wants["beats"], wants["windows"]) if w == window]
        if len(moves) < 2:
            continue
        # Count only new forward progress shared by every participant.
        # Exclude frame intervals straddling a cut or belonging to another beat.
        samples = paired[int(np.ceil(a-1e-6)):int(np.floor(b+1e-6))+1]
        advances = []
        for who, direction in moves:
            axis, sign = _TRAVEL[direction]
            positions = [pair[who][axis]*sign for pair, _ in samples]
            advances.append(np.diff(np.maximum.accumulate(positions)))
        shared.append(float(np.minimum.reduce(advances).sum()))
    if shared:
        check("concurrent_travel", min(shared) >= .08, [round(v, 4) for v in shared],
              ">= 8% shared advance in each concurrent window")
    errors = []
    for actor in range(len(wants["tracks"])):
        xy = np.asarray([pair[actor][:2] for pair, _ in paired])
        active = [i for i, (who, _) in enumerate(wants["beats"]) if who == actor]
        # Each column rises only during its own beat. A constant offset lets
        # the file choose the starting position independently of the planner.
        distances, residuals = {}, []
        for axis in (0, 1):
            steps = [i for i in active if _TRAVEL[wants["beats"][i][1]][0] == axis]
            if not steps:
                residuals.append(np.ptp(xy[:, axis]))
                continue
            design = np.column_stack([np.ones(len(frames)), *(ramps[wants["windows"][i]] for i in steps)])
            fit = np.linalg.lstsq(design, xy[:, axis], rcond=None)[0]
            distances.update(zip(steps, fit[1:]))
            residuals.append(np.max(np.abs(design @ fit - xy[:, axis])))
        directions = [wants["beats"][i][1] for i in active]
        ok = all(distances[i] * _TRAVEL[d][1] >= .1 for i, d in zip(active, directions))
        check(f"direction_{actor+1}", ok, [round(float(distances[i]), 4) for i in active], directions)
        errors.append(max(residuals))
    check("motion_timing", max(errors) <= .035, [round(float(e), 4) for e in errors],
          {"handoffFrames": times[1:-1].round(3).tolist(), "maxError": .035})


def _tracks(paired, frames, fps, duration, wants, check, drift=(), report=None):
    """Measure travel windows in prompt order from decoded centers."""
    visibility = "two_subjects" if len(wants["tracks"]) == 2 else "group_visibility"
    check(visibility, len(paired) == frames, len(paired), frames)
    if len(paired) != frames:
        return
    if "beats" in wants:
        return _sequence_tracks(paired, fps, duration, wants, check)
    if wants.get("pan") and (len(drift) != frames-1 or None in drift):
        for key in ("direction_1", "direction_2", "motion_timing"):
            check(key, None)
        return
    windows, advances, positions = [], [], []
    for index, direction in enumerate(wants["directions"]):
        axis, sign = _TRAVEL[direction]
        xy = np.array([pair[index][:2] for pair, _ in paired], dtype=float)
        screen = xy[-1, axis] - xy[0, axis]
        if wants.get("pan"):
            xy[1:, 0] += drift
        positions.append(xy)
        x = xy[:, axis]
        dx = x[-1] - x[0]
        progress = (x - x[0]) * sign
        ok, forward = _pair_travel(progress, index, wants, duration, fps, report)
        advances.append(forward)
        observed = round(float(dx), 3)
        if wants.get("pan"):
            observed = {"screen": round(float(screen), 3), "relativeToScene": observed}
        check(f"direction_{index+1}", ok, observed, direction)
        start = np.flatnonzero(abs(x - x[0]) > .01)
        end = np.flatnonzero(abs(x - x[-1]) > .01)
        if start.size and end.size:
            windows.append((int(start[0]), int(end[-1]) + 1))
    boundary = wants["boundary"] if wants["boundary"] is not None else duration / 2
    if (frames < 6 or frames != round(duration*fps)
            or (not wants["parallel"] and min(boundary, duration - boundary) * fps < 3)):
        check("motion_timing", None)
        return
    if wants["parallel"]:
        # Both must actually travel in a common interval, not just span it.
        joint = np.minimum(*advances).sum()
        check("motion_timing", joint >= .08, round(float(joint), 3), "concurrent travel >= 8% per axis")
    else:
        tolerance = max(1.5, .025 * frames)
        holds = [_hold_drift(xy, i, boundary*fps) for i, xy in enumerate(positions)]
        if report is not None:
            for i, distance in enumerate(holds, 1):
                report["pairTravel"][str(i)]["holdDrift"] = round(distance, 4)
        matched = (max(holds) <= .025 and len(windows) == 2 and windows[0][0] < windows[0][1] <= windows[1][0] < windows[1][1]
                   and all(abs(t - boundary * fps) <= tolerance for t in (windows[0][1], windows[1][0])))
        check("motion_timing", matched, windows, {"handoffFrame": round(boundary * fps, 2),
                                                "toleranceFrames": tolerance})


def _orbit(paired, frames, fps, duration, wants, check, camera_offsets=()):
    """Measure winding about a stationary disk, including reversals and radial drift."""
    check("two_subjects", len(paired) == frames, len(paired), frames)
    if wants.get("mirror"):
        matches = sum(int(hit) for _, hit in paired)
        check("moving_reflection", matches >= .8 * frames, matches, "aligned hue in at least 80% of frames")
    if len(paired) != frames:
        return
    turns = wants["turns"]
    window = wants.get("orbit_window")
    active = frames
    if window:
        start, end = window
        active = (end-start)*fps
        if not 0 <= start < end <= duration or active + 1e-8 < 8*turns:
            check("orbit_timing", None, window, "within shot with at least eight frames per turn")
            return
    if frames < 8 * turns:
        check("orbit_turns", None)
        return
    positions = np.array([[p[:2] for p in pair] for pair, _ in paired])
    center = positions[:, 1]
    # The radius and winding are translation invariant. Only the anchor
    # needs independent background measurements to test scene stability.
    displacement = center - center[0]
    if wants.get("pan") and (len(camera_offsets) != frames-1 or None in camera_offsets):
        check("orbit_center", None)
    else:
        screen = np.linalg.norm(displacement, axis=1).max()
        if wants.get("pan"):
            displacement[1:, 0] += camera_offsets
        drift = np.linalg.norm(displacement, axis=1).max()
        observed = round(float(drift), 3)
        if wants.get("pan"):
            observed = {"screen": round(float(screen), 3), "relativeToScene": observed}
        check("orbit_center", drift <= .035, observed, "drift <= 3.5%")
    delta = positions[:, 0] - center
    radii = np.linalg.norm(delta, axis=1)
    spread = np.ptp(radii)
    check("orbit_radius", radii.min() >= .1 and spread <= .05,
          round(float(spread), 3), "radius >= 10%, variation <= 5% in frame coordinates")
    if "orbit_distance" in wants:
        target = wants["orbit_distance"]
        errors = abs(radii-target)
        check("orbit_distance", errors.max() <= .02,
              {"min": round(float(radii.min()), 4), "max": round(float(radii.max()), 4),
               "worstFrame": int(errors.argmax())}, target)
    angles = np.unwrap(np.arctan2(delta[:, 1], delta[:, 0])) / (2 * np.pi)
    if "orbit_start" in wants:
        target = wants["orbit_start"]
        observed = float(angles[0] * 360) % 360
        error = abs((observed - target + 180) % 360 - 180)
        check("orbit_start", error <= 5 if radii[0] >= .1 else None,
              {"degrees": round(observed, 3) % 360, "errorDegrees": round(error, 3)}, target)
    winding = float(angles[-1] - angles[0])
    steps = np.diff(angles)
    # The last sample precedes the loop endpoint by one frame.
    complete = abs(abs(winding) - turns) <= turns / active + .04
    if window:
        # Measure angular progress on the decoded clock, including both holds.
        # Direction is scored separately, so use the observed winding sign.
        progress = (angles - angles[0]) * (-1 if winding < 0 else 1)
        expected = turns * np.clip((np.arange(frames)/fps-start)/(end-start), 0., 1.)
        error = np.abs(progress-expected) * 360
        check("orbit_timing", error.max() <= 9,
              {"worstFrame": int(error.argmax()), "maxErrorDegrees": round(float(error.max()), 3)}, window)
    steady = np.abs(steps).max() < .2 and np.abs(steps).sum() - abs(winding) < .08
    check("orbit_turns", complete and steady, round(abs(winding), 3), turns)
    if wants["rotation"]:
        direction = "clockwise" if winding > 0 else "counterclockwise"
        check("orbit_direction", direction == wants["rotation"], direction, wants["rotation"])


def _chain_contacts(paired, frames, check, count=3):
    """Infer every contact from decoded gaps and check the ordered motion intervals."""
    visibility = {2: "two_subjects", 3: "three_subjects"}.get(count, "group_visibility")
    check(visibility, len(paired) == frames, len(paired), frames)
    if len(paired) != frames or frames < 3*count:
        check("motion_transfer", None)
        return []
    x = np.array([[p[0] for p in group] for group, _ in paired])
    y = np.array([[p[1] for p in group] for group, _ in paired])
    radii = np.array([[p[2][2]/(2*width) for p in group] for group, width in paired])
    sign = np.sign(x[0, 1]-x[0, 0])
    # Radius estimates can flicker by a pixel at contact. Use each
    # ball's median size so timing depends only on tracked centers.
    sizes = np.median(radii, axis=0)
    gaps = sign*np.diff(x, axis=1) - sizes[:-1] - sizes[1:]
    hits = []
    for gap in gaps.T:
        i = int(gap.argmin())
        # Resolve subpixel ties by checking the approach and separation
        # on both sides. Keep contact distances on the original samples.
        if 2 < i < frames-3:
            smooth = np.convolve(gap[i-3:i+4], [1, 2, 3, 2, 1], "valid")
            candidate = i-1 + int(smooth.argmin())
            if (gap[candidate]-gap[i])*paired[i][1] <= .5:
                i = candidate
        hits.append(i)
    closest = [float(gaps[t, i]) for i, t in enumerate(hits)]
    aligned = np.ptp(y) <= .05
    measured = [round(g, 4) for g in closest]
    check("contact", aligned and all(abs(g) <= .025 for g in closest),
          measured[0] if count == 2 else measured, "aligned contacts within 2.5% of frame width")
    edges = [0, *hits, frames-1]
    transfer = True
    speeds = []
    for i, (start, end) in enumerate(zip(edges, edges[1:])):
        if end-start < 2:
            transfer = False
            continue
        track = sign*x[:, i]
        run = track[start:end+1]
        deviation = np.max(np.abs(run-np.linspace(run[0], run[-1], len(run))))
        speeds.append((run[-1]-run[0])/(end-start))
        if (deviation > .025 or run[-1]-run[0] <= min(.1, .30/count) or np.ptp(track[:start+1]) > .035
                or np.ptp(track[end:]) > .035):
            transfer = False
    # Equal masses should transfer speed as well as direction. Leave
    # room for frame rounding and subpixel uncertainty at each contact.
    transfer = transfer and min(speeds) >= .65*max(speeds)
    check("motion_transfer", transfer, hits[0] if count == 2 else hits,
          "ordered linear travel at comparable speeds with stationary holds")
    return hits


def _audio(path, *, channels=1):
    # Preserve any initial audio offset. Never infer silence from a missing stream.
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror",
               "-i", str(path), "-map", "0:a:0", "-t", str(MAX_SECONDS + 1),
               "-af", f"aresample={RATE}:first_pts=0"]
    if channels == 1:
        command.extend(["-ac", "1"])
    command.extend(["-f", "s16le", "-"])
    decoded = subprocess.run(command, capture_output=True, timeout=30, check=True)
    samples = np.frombuffer(decoded.stdout, dtype="<i2")
    if channels > 1:
        samples = samples.reshape(-1, channels)
    else:
        samples = samples.astype(float)
    if len(samples) < RATE // 100:
        raise ValueError("no audio samples")
    block = RATE // 100
    blocks = samples[:len(samples) // block * block].reshape(-1, block, channels)
    # Detect onsets independently so a loud speaker cannot raise the
    # threshold on a quiet one. Widen before squaring in bounded chunks.
    power = np.concatenate([np.square(blocks[i:i+100], dtype=float).mean(axis=1)
                            for i in range(0, len(blocks), 100)])
    # Treat the missing part of a final short block as silence without
    # padding the samples used for duration and registry measurements.
    tail = samples[len(blocks)*block:].reshape(-1, channels)
    if tail.size:
        power = np.vstack((power, np.square(tail, dtype=float).sum(axis=0) / block))
    threshold = np.maximum(100**2, power.max(axis=0) * .01)
    active = np.flatnonzero((power > threshold).any(axis=1))
    # Count simultaneous hits once, retaining energy from every channel.
    power = power.mean(axis=1)
    events = np.split(active, np.flatnonzero(np.diff(active) > 5) + 1) if active.size else []
    return samples, [float(e[0]) / 100 for e in events], [float(power[e].sum()) for e in events]


def _sound_continuity(samples, fps, frames, wants, check):
    """Find uninterrupted digital silence in the requested channel routes."""
    times = wants.get("sound_times", [])
    if not all(0 < t < frames/fps for t in times):
        return
    cuts = [round(round(t*fps)*RATE/fps) for t in times]
    stop = round(frames*RATE/fps)
    if any(a >= b for a, b in zip([0, *cuts], [*cuts, stop])):
        return  # The phase checks report unsupported timing.
    pcm = samples[:stop]
    if pcm.ndim == 1:
        pcm = pcm[:, None]
    active = (pcm > 1) | (pcm < -1)
    if "stereo" in wants:
        routes = {"left": active[:, 0], "right": active[:, 1]}
    elif "sound_sides" in wants:
        routed = np.zeros(len(active), dtype=bool)
        for start, end, side in zip([0, *cuts], [*cuts, stop], wants["sound_sides"]):
            routed[start:end] = active[start:end, int(side == "right")]
        routes = {"assigned": routed}
    else:
        routes = {wants.get("isolated", "any"): active.any(axis=1)}

    longest = start_sample = 0
    route = None
    for name, signal in routes.items():
        # Active sentinels include leading and trailing silence in the search.
        edges = np.flatnonzero(np.diff(np.r_[True, signal, True]))
        if edges.size:
            runs = edges[1::2] - edges[::2]
            i = int(runs.argmax())
            if runs[i] > longest:
                longest, start_sample, route = int(runs[i]), int(edges[2*i]), name
    phase = 1 + int(np.searchsorted(cuts, start_sample + longest//2, side="right"))
    check("sound_continuity", longest < RATE//10,
          {"startSample": start_sample, "silentSamples": longest, "sampleRate": RATE,
           "route": route, "phase": phase},
          "less than 100 ms of consecutive silence on each requested route")


def _measured_bins(samples, fps, frames):
    if samples.ndim == 2:
        return np.stack([_measured_bins(channel, fps, frames) for channel in samples.T], axis=1)
    measured = []
    for i in range(frames):
        x = samples[round(i * RATE / fps):round((i + 1) * RATE / fps)]
        if not has_cell_signal(x):
            # Keep the time slot but make it impossible to match any registered cell.
            measured.append((-1,) * len(SOUND_V2_FIELDS))
            continue
        m = measure_audio_frame(x, RATE)
        measured.append(sound_v2_bins(m["amplitude"], m["peak_hz"], m["spectral_flatness"],
                                      m["attack_ratio"], m["zcr"]))
    return np.asarray(measured)


def _prefix_scores(masks):
    """Best joint hits for each prefix, assigning at least one frame to each phase."""
    scores = np.full((len(masks)+1, masks.shape[1]+1), -np.inf)
    scores[0, 0] = 0
    for i, matches in enumerate(masks):
        counts = np.r_[0, np.cumsum(matches)]
        # A phase from j to k adds counts[k] - counts[j]. Keep the best
        # earlier split as k advances so the search is linear per phase.
        scores[i+1, 1:] = counts[1:] + np.maximum.accumulate((scores[i] - counts)[:-1])
    return scores


def _switch_ranges(masks):
    """All optimal boundaries in order, with no requested timestamps as input."""
    forward = _prefix_scores(masks)
    backward = _prefix_scores(masks[::-1, ::-1])[::-1, ::-1]
    for i in range(1, len(masks)):
        candidates = np.flatnonzero(forward[i] + backward[i] == forward[-1, -1])
        yield int(candidates[0]), int(candidates[-1])


def _weakest_window(matches, fps, frames):
    """Keep the original balanced groups and catch losses across their boundaries."""
    counts = np.r_[0, np.cumsum(matches, dtype=np.int64)]
    groups = max(1, round(frames / fps))
    size, extra = divmod(len(matches), groups)
    indices = np.arange(groups + 1)
    edges = indices * size + np.minimum(indices, extra)
    fractions = np.diff(counts[edges]) / np.diff(edges)
    worst = int(fractions.argmin())
    start, end = map(int, edges[worst:worst+2])
    # Prefix sums test every start frame without materializing a window matrix.
    width = min(len(matches), round(fps))
    hits = counts[width:] - counts[:-width]
    offset = int(hits.argmin())
    if hits[offset] / width < fractions[worst]:
        start, end = offset, offset + width
    return start, int(counts[end] - counts[start]), end - start


def _sound_request(wants):
    """Identify the cells being scored in prompt order, without storing alias text."""
    def ordinal(cell):
        return sound_v2_ordinal(tuple(cell[k] for k in SOUND_V2_FIELDS))

    if "stereo" in wants:
        return {"stereo": [ordinal(pair[side]) for pair in wants["stereo"] for side in ("left", "right")]}
    if "mono_mix" in wants:
        return {"mono_mix": [ordinal(cell) for cell in wants["mono_mix"]]}
    if "sound_cells" in wants:
        cells = [ordinal(cell) for cell in wants["sound_cells"]]
    elif "acoustics" in wants:
        cells = [ordinal(wants["acoustics"])]
    else:
        return None
    if "isolated" in wants:
        return {"isolated": cells, "sides": wants.get("sound_sides", [wants["isolated"]]*len(cells))}
    return {"sequence" if "sound_cells" in wants else "single_sound": cells}


def _sound_edges(frames, fps, wants, check):
    times = [0., *wants["sound_times"], frames / fps]
    if any(a >= b for a, b in zip(times, times[1:])):
        check("sound_sequence", None)
        return
    edges = [round(t * fps) for t in times]
    if len(edges) > 2 and min(np.diff(edges)) < 4:
        check("sound_sequence", None, edges, "at least four frames per sound")
        return
    return edges


def _channel_matches(measured, bins):
    """Keep frame, channel and field axes separate until all five fields match."""
    if measured.ndim == 2:
        measured = measured[:, None, :]
    return measured == [bins[key] for key in SOUND_V2_FIELDS]


def _sound_sequence(measured, fps, wants, check, report):
    edges = _sound_edges(len(measured), fps, wants, check)
    if edges is None:
        return
    masks = []
    for i, (bins, start, end) in enumerate(zip(wants["sound_cells"], edges, edges[1:])):
        by_channel = _channel_matches(measured, bins).all(axis=2)
        if "sound_sides" in wants:
            channel = int(wants["sound_sides"][i] == "right")
            by_channel = by_channel[:, channel:channel+1]
        if by_channel.shape[1] > 1:
            report.setdefault("soundChannelMatches", []).append(by_channel[start:end].sum(axis=0).tolist())
        match = by_channel.any(axis=1)
        masks.append(match)
        _, hits, length = _weakest_window(match[start:end], fps, end - start)
        lowest = hits / length
        check(f"sound_phase_{i+1}", lowest > .5, round(lowest, 3),
              "all five bins in > 50% of each roughly one-second window in this phase")
    for i, (low, high) in enumerate(_switch_ranges(np.asarray(masks)), 1):
        key = "sound_switch" if len(masks) == 2 else f"sound_switch_{i}"
        cut = edges[i]
        check(key, low >= cut - 1 and high <= cut + 1,
              [low, high], {"frame": cut, "tolerance": 1})


def _stereo_cells(samples, fps, frames, wants, check):
    """Score channel assignment and simultaneous five-bin matches on decoded PCM."""
    edges = _sound_edges(frames, fps, wants, check)
    if edges is None:
        return
    phases = wants["stereo"]
    joint = np.ones(frames, dtype=bool)
    for i, side in enumerate(("left", "right")):
        bins = _measured_bins(samples[:, i], fps, frames)
        masks, cuts = [], []
        for j, (cells, start, end) in enumerate(zip(phases, edges, edges[1:])):
            matches = (bins == [cells[side][key] for key in SOUND_V2_FIELDS]).all(axis=1)
            _, hits, length = _weakest_window(matches[start:end], fps, end-start)
            suffix = f"_{j+1}" if len(phases) > 1 else ""
            check("sound_" + side + suffix, hits / length > .5, round(hits / length, 3),
                  "all five bins in > 50% of each window on this channel")
            joint[start:end] &= matches[start:end]
            if not j or phases[j-1][side] != cells[side]:
                masks.append(matches)
                cuts.append(j)
        # Infer each side's changes independently so one accurate channel
        # cannot hide an early or late switch on the other.
        for j, (low, high) in zip(cuts[1:], _switch_ranges(np.asarray(masks))):
            check(f"sound_{side}_switch_{j}", low >= edges[j]-1 and high <= edges[j]+1,
                  [low, high], {"frame": edges[j], "tolerance": 1})
    for j, (start, end) in enumerate(zip(edges, edges[1:])):
        offset, hits, length = _weakest_window(joint[start:end], fps, end-start)
        suffix = f"_{j+1}" if len(phases) > 1 else ""
        check("sound_overlap" + suffix, hits / length > .5,
              {"startFrame": start + offset, "matches": hits, "frames": length},
              "both requested cells in the same frames in > 50% of each window")


def _tone_intervals(cells):
    """Split shared octaves by the crossing-rate bounds of a pure tone."""
    edges = (0., *SOUND_V2_ZCR_EDGES, 1.)
    groups = {i: group for group in shared_tone_groups(cells) or () for i in group}
    for i, cell in enumerate(cells):
        band, zcr = cell["band"], cell["zcr"]
        low, high = SOUND_V2_BAND_EDGES[band-1:band+1]
        if sum(c["band"] == band for c in cells) > 1:
            # Two zero crossings per period. Derive the limits from the
            # requested cells without using the synthesizer's carriers.
            low = max(low, edges[zcr] * RATE / 2)
            high = min(high, edges[zcr+1] * RATE / 2)
            if i in groups:
                group = groups[i]
                rank = sum(cells[j]["amp"] < cell["amp"] for j in group)
                boundaries = np.linspace(low, high, len(group)+1)
                low, high = map(float, boundaries[rank:rank+2])
        yield low, high


def _tonal(power):
    """Require most energy in at most two peaks, allowing for gated tones."""
    return power.size >= 2 and power.any() and np.partition(power, -2)[-2:].sum() >= .6 * power.sum()


def _local_pair(samples, refined, strongest):
    """Fit two sinusoids jointly so a single off-bin carrier cannot support both."""
    phase = (2*np.pi/RATE)*np.arange(samples.size)[:, None]*refined
    design = np.column_stack((np.sin(phase), np.cos(phase)))
    coefficients = np.linalg.lstsq(design, samples, rcond=None)[0].reshape(2, 2)
    # Convert squared amplitudes to the same units as raw FFT power.
    powers = np.sum(coefficients**2, axis=0)*(samples.size/2)**2
    return bool(np.all(powers >= .08*max(strongest, powers.max())))


def _resolved_peaks(power, frequencies, intervals):
    """Require distinct peaks across every partition of a shared interval."""
    peaks = []
    for low, high in intervals:
        indices = np.flatnonzero((frequencies >= low) & (frequencies < high))
        if not indices.size:
            return False
        i = indices[np.argmax(power[indices])]
        if not (power[i-1] < power[i] >= power[i+1] and power[i] >= .01 * power.max()):
            return False
        peaks.append(i)
    return bool(np.all(np.diff(sorted(peaks)) >= 3))


def _competing_tone(chunk, frequencies, intervals, *, local=None, current=None, shared=()):
    """Detect unresolved pairs or competing peaks in a requested interval."""
    power = np.abs(np.fft.rfft(chunk * np.hanning(chunk.size)))**2
    if any(not _resolved_peaks(power, frequencies, group) for group in shared):
        return True
    # Find peaks before splitting into intervals. A neighboring carrier's
    # skirt at a band boundary is not itself a second peak.
    peaks = np.flatnonzero((power[1:-1] > power[:-2]) & (power[1:-1] >= power[2:])) + 1
    hz = frequencies[peaks]
    for low, high in intervals:
        region = peaks[(hz >= low) & (hz < high)]
        if region.size < 2:
            continue
        main = region[np.argmax(power[region])]
        # Adjacent bins can describe a single off-bin tone or its envelope.
        separation = abs(region-main)
        if local is None:
            other = region[separation >= 3]
            if np.any(power[other] >= .12*power[main]):
                return True
        else:
            # Two frames resolve peaks two to three local bins apart.
            # Four frames also resolve peaks one bin apart and recover
            # peaks split between two bins of the two-frame spectrum.
            local_hz, local_power = local
            four_frames = current is not None
            other = region[(separation >= 4) & (separation < (12 if four_frames else 6))]
            for peak in other[power[other] >= .12*power[main]]:
                # A peak in a two-frame FFT can sit halfway between
                # single-frame bins. Estimate its sub-bin position from
                # the Hann lobe before rounding to the local spectrum.
                bins = np.array([main, peak])
                left, center, right = np.sqrt(power[bins + np.arange(-1, 2)[:, None]])
                offset = 2*(right-left) / (left + 2*center + right)
                refined = frequencies[bins] + np.clip(offset, -.5, .5)*frequencies[1]
                indices = np.rint(refined / local_hz[1]).astype(int)
                if indices[0] == indices[1]:
                    continue
                inside = (local_hz >= low) & (local_hz < high)
                if np.any(indices >= local_hz.size) or not inside[indices].all():
                    continue
                if four_frames:
                    # A changing amplitude envelope produces sidebands on
                    # both sides of a carrier. Require an asymmetric peak.
                    mirror = 2*main-peak
                    if not 0 <= mirror < len(power) or power[peak] <= 2*power[mirror]:
                        continue
                strongest = local_power[inside].max()
                if not strongest:
                    continue
                # Near a half-bin boundary the evidence can be divided
                # between neighbors. Recheck only the current frame.
                if four_frames and np.max(abs(refined/local_hz[1]-indices)) >= .35:
                    if np.all((refined >= low) & (refined < high)) and _local_pair(current, refined, strongest):
                        return True
                elif np.all(local_power[indices] >= .08*strongest):
                    return True
    return False


def _layer_continuity(present, fps, check):
    """Look for sustained loss of a single carrier across scoring windows."""
    longest = start = 0
    layer = None
    for index, active in enumerate(present, 1):
        edges = np.flatnonzero(np.diff(np.r_[True, active, True]))
        if edges.size:
            lengths = edges[1::2] - edges[::2]
            i = int(lengths.argmax())
            if lengths[i] > longest:
                longest, start, layer = int(lengths[i]), int(edges[2*i]), index
    check("sound_layer_continuity", longest * 10 < fps,
          {"layer": layer, "startFrame": start, "frames": longest, "durationMs": round(1000*longest/fps, 2)},
          "less than 100 ms of consecutive frames below 25% of each layer's minimum RMS")


def _mono_layers(path, samples, fps, frames, cells, check, *, channels=None):
    """Check separated carriers and any requested noise floor in the mono delivery."""
    try:
        if channels is None:
            channels = inspect_audio(path, MAX_SECONDS + 1).channels
    except (ValueError, OSError, subprocess.SubprocessError):
        check("mono_channels", None)
        return
    check("mono_channels", channels == 1, channels, 1)
    if channels != 1:
        return
    noisy = broadband_mix(cells)
    intervals = list(_tone_intervals(cells))
    shared = [[intervals[i] for i in group] for group in shared_tone_groups(cells) or ()]
    if noisy:
        # Gaps between clean octaves still carry the broadband layer.
        tones = [span for span, cell in zip(intervals, cells) if not cell["flat"]]

        def retain_floor(hz):
            keep = np.ones(hz.shape, dtype=bool)
            for low, high in tones:
                keep &= (hz < low) | (hz >= high)
            return keep
    if any((high - low) * min(2, frames) < 6 * fps for low, high in intervals):
        check("sound_mix", None, fps, "at least six frequency bins per tone interval within two frames")
        return
    # Strong attacks and decays can generate asymmetric sidebands one
    # video-frame frequency apart even for a single clean carrier.
    balanced = [span for span, cell in zip(intervals, cells) if cell["attack"] in (1, 2)]
    matches = np.zeros((len(cells), frames), dtype=bool)
    present = np.zeros_like(matches)
    # Equal gains are part of the mono prompt contract. Use only the
    # requested octave or subinterval, even for a broadband carrier.
    floors = [(sound_v2_amp_range(c["amp"])[0]*32768 / (4*len(cells)))**2 for c in cells]
    coverage = np.zeros(frames)
    isolated_tones = np.zeros(frames, dtype=bool)
    for i in range(frames):
        chunk = samples[round(i*RATE/fps):round((i+1)*RATE/fps)]
        if not chunk.size:
            continue
        spectrum = np.fft.rfft(chunk)
        frequencies = np.fft.rfftfreq(chunk.size, 1/RATE)
        power = np.abs(spectrum)**2
        # Parseval's identity. Requested intervals are disjoint and exclude
        # DC and Nyquist, so each selected bin also has a negative mirror.
        total = chunk.size * np.dot(chunk, chunk)
        if not total:
            continue
        isolated_tones[i] = not _competing_tone(chunk, frequencies, intervals, shared=shared)
        context = None
        pair_hz = None
        if frames >= 2 and chunk.size >= 2:
            start = min(i, frames-2)
            pair = samples[round(start*RATE/fps):round((start+2)*RATE/fps)]
            if pair.size > chunk.size:
                pair_hz = np.fft.rfftfreq(pair.size, 1/RATE)
                if isolated_tones[i] and _competing_tone(pair, pair_hz, intervals, local=(frequencies, power)):
                    isolated_tones[i] = False
        if balanced and isolated_tones[i] and frames >= 4:
            start = max(0, min(i-1, frames-4))
            span = samples[round(start*RATE/fps):round((start+4)*RATE/fps)]
            if span.size > 3*chunk.size:
                hz = np.fft.rfftfreq(span.size, 1/RATE)
                isolated_tones[i] = not _competing_tone(
                    span, hz, balanced, local=(frequencies, power), current=chunk)
        for j, (cell, (low, high)) in enumerate(zip(cells, intervals)):
            selected = (frequencies >= low) & (frequencies < high)
            band_power = power[selected]
            energy = 2 * band_power.sum()
            coverage[i] += energy / total
            present[j, i] = energy >= floors[j] * chunk.size**2
            if high - low < 6 * fps:
                # Check concentration on two adjacent frames at higher
                # frequency resolution. Keep layer measurements local so
                # adjacent audio cannot fill a gap.
                if context is None:
                    if pair_hz is None:
                        continue
                    context = pair_hz, np.abs(np.fft.rfft(pair))**2
                hz, energy = context
                band = energy[(hz >= low) & (hz < high)]
                if band.size < 6 or not _tonal(band):
                    continue
            elif selected.sum() < 6:
                continue
            # A bandpass alone would artificially suppress flatness.
            if not _tonal(band_power):
                continue
            if noisy and cell["flat"]:
                # Retain the broadband floor when measuring the noisy layer.
                # Exclude only the clean tone intervals.
                selected = retain_floor(frequencies)
            isolated = np.where(selected, spectrum, 0)
            recovered = np.fft.irfft(isolated, n=chunk.size) * len(cells)
            m = measure_audio_frame(recovered, RATE)
            if noisy and cell["flat"]:
                # Exclude masked intervals from both means. Artificial
                # zeros in a band stop would collapse the geometric mean.
                if chunk.size > FFT_MAX:
                    hz = np.fft.rfftfreq(FFT_MAX, 1/RATE)
                    retained = retain_floor(hz)
                    magnitudes = np.abs(np.fft.rfft(recovered[:FFT_MAX])[retained])
                else:
                    magnitudes = np.abs(spectrum[selected])
                m["spectral_flatness"] = float(np.exp(np.log(magnitudes + 1e-12).mean())
                                               / (magnitudes.mean() + 1e-12))
            bins = sound_v2_bins(m["amplitude"], m["peak_hz"], m["spectral_flatness"], m["attack_ratio"], m["zcr"])
            matches[j, i] = bins == tuple(cell[k] for k in SOUND_V2_FIELDS)
    _layer_continuity(present, fps, check)
    explained = coverage >= .9
    start, hits, size = _weakest_window(explained, fps, frames)
    check("sound_band_coverage", hits >= .8 * size,
          {"startFrame": start, "matches": hits, "frames": size,
           "medianFraction": round(float(np.median(coverage[start:start+size])), 4)},
          "requested intervals carry >= 90% of energy in >= 80% of each window")
    keys = [f"sound_layer_{i+1}" for i in range(len(cells))]
    spans = [2 if high - low < 6 * fps else 1 for low, high in intervals]
    start, hits, size = _weakest_window(isolated_tones, fps, frames)
    check("sound_tone_isolation", hits >= .8 * size,
          {"startFrame": start, "matches": hits, "frames": size},
          "distinct peaks without competition in >= 80% of each window" if shared else
          "no competing peaks inside requested intervals in >= 80% of each window")
    joint = matches.all(axis=0) & explained & isolated_tones
    for key, mask, span in zip([*keys, "sound_mix"], (*matches, joint), [*spans, max(spans)]):
        start, hits, size = _weakest_window(mask, fps, frames)
        check(key, hits / size > .5, {"startFrame": start, "matches": hits, "frames": size,
                                     "tonalityFrames": span},
              ("isolated tones and >= 90% energy coverage" if key == "sound_mix" else "layer matches")
              + " in > 50% of every window")


def _acoustics(samples, fps, frames, bins, check, report):
    target = [bins[key] for key in SOUND_V2_FIELDS]
    matches = _channel_matches(_measured_bins(samples, fps, frames), bins)
    for i, field in enumerate(SOUND_V2_FIELDS):
        fraction = float(matches[:, :, i].any(axis=1).mean())
        check("sound_" + field, fraction > .5, round(fraction, 3), {"bin": target[i], "fraction": "> 0.5"})
    by_channel = matches.all(axis=2)
    if by_channel.shape[1] > 1:
        report["soundChannelMatches"] = [by_channel.sum(axis=0).tolist()]
    joint = by_channel.any(axis=1)
    fraction = float(joint.mean())
    check("sound_cell", fraction > .5, round(fraction, 3), "all five bins in > 50% of frames")
    # Keep the whole-clip score for comparison, but expose local dropouts.
    start, hits, length = _weakest_window(joint, fps, frames)
    check("sound_window", hits / length > .5,
          {"startFrame": start, "matches": hits, "frames": length},
          "all five bins in > 50% of frames in each roughly one-second window")


def _requested_times(wants, end, start=0.):
    """Reconstruct clip-relative timing using only percentages and times from the brief."""
    count = len(wants["path"])
    anchors = [(i, t) for i, t in enumerate(wants.get("arrivals", []), 1) if t is not None]
    indices, times = zip((0, start), *anchors, (count-1, end))
    if not np.all(np.diff(times) > 0):
        return None
    return np.interp(np.arange(count), indices, times)


def _path_intervals(wants, duration):
    if wants["parallel"]:
        return [(0., duration), (0., duration)]
    cut = duration / 2 if wants["boundary"] is None else wants["boundary"]
    return [(0., cut), (cut, duration)]


def _curve_positions(points, times, samples):
    """Evaluate a piecewise cubic directly from the requested points and timestamps."""
    spans = np.diff(times)[:, None]
    slopes = np.diff(points, axis=0) / spans
    velocity = np.zeros_like(points, dtype=float)
    left, right = slopes[:-1], slopes[1:]
    fraction = spans[1:] / (spans[:-1] + spans[1:])
    divisor = (1 + fraction)*right + (2 - fraction)*left
    np.divide(3*left*right, divisor, out=velocity[1:-1], where=left*right > 0)
    segment = np.clip(np.searchsorted(times, samples) - 1, 0, len(spans)-1)
    dt = spans[segment]
    u = np.clip((samples - times[segment])[:, None] / dt, 0., 1.)
    a, b = velocity[segment], velocity[segment+1]
    delta = points[segment+1] - points[segment]
    return (points[segment] + delta*u*u*(3-2*u)
            + dt*u*(1-u)*((1-u)*a - u*b))


def _route_request(wants, fps, duration):
    """Describe path checks in prompt order using the decoded presentation clock."""
    paired = "paths" in wants
    colors = wants["paths"] if paired else [wants["rgb"]]
    request = {"colors": [list(rgb) for rgb in colors],
               "boxes": list(wants["pair_boxes"]) if paired else [bool(wants.get("box"))],
               "routes": []}
    setting = next((k for k in ("starfield", "ocean", "skyline", "mountain_range") if wants.get(k)), None)
    if setting or wants.get("weather"):
        request["setting"] = setting or wants["weather"]
    if wants.get("pan"):
        request["pan"] = wants["pan"]
    intervals = _path_intervals(wants, duration) if paired else [(0., duration)]
    if paired:
        request["parallel"] = wants["parallel"]
        if wants["boundary"] is not None:
            request["frame"] = round(wants["boundary"]*fps, 6)
    for route, (start, end) in zip(wants["routes"] if paired else [wants], intervals):
        if "path" not in route:
            request["routes"].append({"direction": route["direction"]})
            continue
        target = {"path": [[round(x*100, 6), round(y*100, 6)] for x, y in route["path"]]}
        if route.get("curve"):
            target["curve"] = True
        if "arrivals" in route:
            times = _requested_times(route, end, start)
            if times is None:
                return None
            target["viaFrames"] = [round(float(t)*fps, 6) for t in times[1:-1]]
        request["routes"].append(target)
    return request


def _check_path(key, route, centers, frames, fps, start, end, check):
    times = _requested_times(route, end, start)
    minimum = 6 if route.get("curve") else 3
    if len(centers) != frames or times is None or np.min(np.diff(times)) * fps < minimum - 1e-6:
        check(key, None)
        return
    # Interpolation holds the endpoint outside the subject's active interval.
    samples = np.arange(frames) / fps
    points = np.array(route["path"])
    straight = np.column_stack([np.interp(samples, times, axis) for axis in points.T])
    expected = _curve_positions(points, times, samples) if route.get("curve") else straight
    measured = np.asarray(centers)
    errors = np.linalg.norm(measured - expected, axis=1)
    worst = int(errors.argmax())
    evidence = {"maxError": round(float(errors[worst]), 4), "frame": worst}
    passed = errors[worst] <= .045
    requirement = "position error <= 0.045 in normalized frame coordinates"
    if route.get("curve"):
        # A short route can fit inside the position tolerance even if it
        # was rendered as a polyline. Require evidence between waypoints.
        separation = np.linalg.norm(expected - straight, axis=1)
        informative = separation >= .02
        if informative.sum() < 3:
            check(key, None if passed else False, evidence, "at least three distinguishable curve samples")
            return
        closer = errors[informative] < np.linalg.norm(measured - straight, axis=1)[informative]
        evidence["closerToCurve"] = round(float(closer.mean()), 3)
        passed = passed and closer.mean() >= .8
        requirement += " and >= 80% of distinguishable samples closer to the curve"
    check(key, passed, evidence, requirement)
    return expected


def _paired_paths(wants, paired, frames, fps, duration, check, camera_offsets=(), report=None):
    """Check each path independently, including a direction-only partner."""
    routes = wants["routes"]
    positions = [[pair[i][:2] for pair, _ in paired if pair[i]] for i in range(2)]
    mover = next((i for i, r in enumerate(routes) if "direction" in r), None)
    expected = None
    for i, (start, end) in enumerate(_path_intervals(wants, duration)):
        if i == mover:
            continue
        key = f"waypoints_{i+1}"
        if not 0 <= start < end <= duration:
            check(key, None)
            continue
        expected = _check_path(key, routes[i], positions[i], frames, fps, start, end, check)
    if mover is None:
        return
    direction = routes[mover]["direction"]
    key = f"direction_{mover+1}"
    if (len(positions[mover]) != frames or frames < 6 or frames != round(duration*fps)
            or (wants.get("pan") and (len(camera_offsets) != frames-1 or None in camera_offsets))):
        check(key, None)
        check("motion_timing", None)
        return
    axis, sign = _TRAVEL[direction]
    xy = np.asarray(positions[mover], dtype=float)
    screen = xy[-1, axis] - xy[0, axis]
    if wants.get("pan"):
        # Measure the direction-only actor in the scenery's coordinates,
        # including horizontal drift during a vertical actor's waiting time.
        xy[1:, 0] += camera_offsets
    delta = xy[:, axis] - xy[0, axis]
    progress = delta * sign
    ok, forward = _pair_travel(progress, mover, wants, duration, fps, report)
    observed = round(float(delta[-1]), 3)
    if wants.get("pan"):
        observed = {"screen": round(float(screen), 3), "relativeToScene": observed}
    check(key, ok, observed, direction)
    if expected is None:
        check("motion_timing", None)
    elif wants["parallel"]:
        # Credit only motion along the requested path, capped by the
        # expected step so jitter during a hold cannot imply overlap.
        steps = np.diff(expected, axis=0)
        length = np.linalg.norm(steps, axis=1)
        measured = np.diff(positions[1-mover], axis=0)
        advance = (steps * measured).sum(axis=1) / np.maximum(length, 1e-9)
        joint = np.minimum(forward, np.clip(advance, 0, length)).sum()
        check("motion_timing", joint >= .08, round(float(joint), 3), "concurrent travel >= 8%")
    else:
        cut = (duration/2 if wants["boundary"] is None else wants["boundary"]) * fps
        if min(cut, duration*fps-cut) < 3:
            check("motion_timing", None)
            return
        # The path check already covers its actor's waiting interval.
        # Require the other actor to hold both coordinates until its turn.
        anchor = xy[0] if mover else xy[-1]
        moved = np.flatnonzero(abs(xy[:, axis]-anchor[axis]) > .01)
        edge = int(moved[0] if mover else moved[-1]+1) if moved.size else None
        drift = _hold_drift(xy, mover, cut)
        check("motion_timing", edge is not None and abs(edge-cut) <= max(1.5, .025*frames) and drift <= .025,
              {"frame": edge, "holdDrift": round(drift, 4)}, {"handoffFrame": round(cut, 2), "maxHoldDrift": .025})


def _check_color_edit_timing(means, times, fps, start, length, check, offset=0):
    """Measure endpoint holds independently of the requested RGB ramp."""
    # Decoding a constant field can introduce small fluctuations in the frame mean.
    changed = np.flatnonzero(np.abs(means-means[0]).max(axis=1) > .75)
    unfinished = np.flatnonzero(np.abs(means-means[-1]).max(axis=1) > .75)
    first = offset + int(changed[0]) if changed.size else None
    last = offset + int(unfinished[-1]) if unfinished.size else None
    observed = {"firstChangedFrame": first, "lastUnfinishedFrame": last}
    if not length:
        cut = offset + int(np.searchsorted(times, start))
        check("color_edit_timing", first == cut and last == cut-1, observed, {"cutFrame": cut})
        return

    # A slow ramp can stay quantized to an endpoint for several extra frames.
    # This can shorten a visible dissolve but cannot extend it past either hold.
    contrast = float(np.abs(means[-1]-means[0]).max())
    slack = 1 + 4*length*fps/max(contrast, 1)
    begin, end = start*fps, (start+length)*fps
    ok = (first is not None and last is not None and first <= last
          and first > begin+1e-6 and last < end-1e-6
          and first-1-begin <= slack and end-last-1 <= slack)
    check("color_edit_timing", ok, observed,
          {"startFrame": begin, "endFrame": end, "inwardToleranceFrames": round(slack, 3)})


def _check_color_sequence(means, fps, edits, check, directions, measurements):
    """Require a decoded hold between edits and measure both sides of every cue."""
    times = np.arange(len(means))/fps
    expected = np.tile(np.asarray(edits[0][0], dtype=float), (len(times), 1))
    cues = []
    uniform = np.ones(len(times), dtype=bool)
    spatial = 1.
    offset = 0
    for i, (before, after, start, length) in enumerate(edits):
        stop = int(np.searchsorted(times, edits[i+1][2])) if i+1 < len(edits) else len(times)
        end = int(np.searchsorted(times, start+length))
        if end >= stop or (length and length*fps < 3):
            check("color_sequence", None, i+1, "visible holds and at least three intervals per dissolve or wipe")
            return
        mix = np.clip((times-start)/length, 0, 1) if length else (times >= start).astype(float)
        expected += mix[:, None]*(np.asarray(after)-before)

        def record(key, passed, observed, target):
            cues.append({"passed": bool(passed), **observed})

        if directions and directions[i]:
            samples = measurements.get("fronts", {}).get(i, {})
            if any(frame not in samples for frame in range(offset, stop)):
                check("color_sequence_timing", None, i+1, "complete wipe samples")
                return
            fronts, extents, fractions = np.asarray([samples[j] for j in range(offset, stop)]).T
            spatial = min(spatial, float(fractions.min()))
            uniform[(times > start) & (times < start+length)] = False
            error = abs(fronts - mix[offset:stop]*extents)
            cues.append({"passed": bool(error.max() <= 2), "direction": directions[i],
                         "worstFrame": offset+int(error.argmax()), "maxPixelError": round(float(error.max()), 3)})
        else:
            _check_color_edit_timing(means[offset:stop], times[offset:stop], fps, start, length, record, offset)
        offset = end
    error = np.abs(means-expected).max(axis=1)
    if directions:
        coverage = float(np.asarray(measurements["uniformity"])[uniform].min())
        check("field_uniformity", coverage >= .99, round(coverage, 4), "99% uniform outside wipes")
        check("wipe_fields", spatial >= .99, round(spatial, 4),
              "99% within 8 levels of the ordered colors outside the seam")
    check("color_sequence", error.max() <= 8,
          {"worstFrame": int(error.argmax()), "maxError": round(float(error.max()), 3)},
          {"colors": [edits[0][0], *(edit[1] for edit in edits)], "edits": [list(edit[2:]) for edit in edits],
           **({"directions": directions} if directions else {})})
    check("color_sequence_timing", all(c["passed"] for c in cues), cues, "all cues match")


def verify_output(path: Path, prompt: str, duration: float, *, bindings=(), plan_id=None):
    """Return JSON-safe evidence. A partial or unreadable clip can never earn an overall pass."""
    checks = {}
    report = {"version": VERSION, "planId": plan_id, "checks": checks}

    def check(key, ok, observed=None, expected=None):
        status = "unsupported" if ok is None else "pass" if ok else "fail"
        checks[key] = {"status": status, "observed": observed, "expected": expected}

    def finish():
        statuses = {item["status"] for item in checks.values()}
        report["status"] = "fail" if "fail" in statuses else "unsupported" if "unsupported" in statuses else "pass"
        return report

    if duration > MAX_SECONDS:
        check("duration_limit", None, duration, MAX_SECONDS)
        return finish()
    wants, unsupported = _requirements(prompt, bindings)
    sound = _sound_request(wants)
    if sound:
        report["soundRequest"] = sound
    # Keep the measured request separate from observed values. A passed
    # lighting check alone doesn't say which light or subject was tested.
    controls = {k: wants[k] for k in ("finish", "finish_1", "finish_2", "light_side", "light_cast", "shadow_softness")
                if k in wants}
    backdrop = next((k for k in ("weather", "starfield", "ocean") if wants.get(k)), None)
    if backdrop:
        setting = wants.get("weather", "ocean" if backdrop == "ocean" else "space")
        request = {"setting": setting, "rgb": wants.get("rgb"),
                   "box": bool(wants.get("box")), "direction": wants.get("direction")}
        if backdrop == "ocean" or (backdrop == "starfield" and wants.get("pan")):
            if wants.get("pan"):
                request["pan"] = wants["pan"]
            if wants.get("tracking"):
                request["tracking"] = True
            for kind in ("tracks", "paths", "following", "orbit", "placement", "crossing", "collision"):
                if kind in wants:
                    request.update(group=kind, colors=[list(c) for c in wants[kind]],
                                   boxes=wants.get("pair_boxes", [False]*len(wants[kind])))
                    break
        report[backdrop + "Request"] = request
    if "bounce" in wants and wants.get("ball") and "rgb" in wants:
        report["bounceRequest"] = {
            "rgb": wants["rgb"], "count": wants["bounce"], "direction": wants.get("direction"),
            "impact": bool(wants.get("impacts") or wants.get("quieter")),
            "quieter": bool(wants.get("quieter")), "silence": bool(wants.get("silence")),
        }
    if controls:
        colors = next((wants[k] for k in ("placement", "following", "orbit", "tracks", "paths") if k in wants),
                      [wants["rgb"]] if "rgb" in wants else [])
        boxes = wants.get("pair_boxes", [bool(wants.get("box"))])
        report["appearanceRequest"] = {"controls": controls, "colors": [list(c) for c in colors],
                                       "boxes": list(boxes)}
    for reason in unsupported:
        check(reason, None)
    # Check the presentation geometry before FFmpeg tries to apply it.
    # Keep the same packet bound as the decoder plus one for overflow.
    try:
        clock = inspect_video(path, PROBE_FRAMES)
    except VideoGeometryError as exc:
        check("video_geometry", None, exc.observed, "progressive square pixels with an axis-aligned display transform")
        return finish()
    except MultipleStreamsError as exc:
        check("video_streams", None, exc.count, 1)
        return finish()
    except ValueError:
        # Still distinguish unreadable media from unavailable timing data.
        clock = None
    try:
        (frames, fps, centers, coverage, change, drift, track, step, paired,
         setting_pairs, measurements) = _video(path, wants)
    except (ValueError, RuntimeError, OSError, StopIteration):
        check("video_decode", False)
        return finish()
    report.update(frames=frames, fps=fps, pixelStride=step)
    if "gridFrames" in measurements:
        report["gridFrames"] = measurements["gridFrames"]
    if "fullFrame" in measurements:
        report["fullFrame"] = measurements["fullFrame"]
    if "backgroundRecovery" in measurements:
        report["backgroundRecovery"] = measurements["backgroundRecovery"]
    measured_rate = _video_timing(clock, frames, fps, check)
    # The decoder's display rate is rounded. Preserve the rational stream rate
    # when converting audio sample boundaries and requested event times.
    fps = report["fps"] = measured_rate or fps
    check("video_frames", frames == round(duration * fps), frames, round(duration * fps))
    if measured_rate is None:
        return finish()
    for kind in ("crossing", "collision"):
        if kind in wants:
            colors = wants[kind]
            request = {"group": kind, "colors": [list(c) for c in colors],
                       "boxes": list(wants.get("pair_boxes", [False]*len(colors))),
                       "fixed": bool(wants.get("camera")), "weather": wants.get("weather"),
                       "ocean": bool(wants.get("ocean")), "silence": bool(wants.get("silence"))}
            if kind == "crossing":
                request.update(front=wants["front"], crossingRoute=wants.get("crossing_route"))
                if "crossing_time" in wants:
                    request["crossingFrame"] = round(wants["crossing_time"]*fps, 4)
            else:
                request.update(impact=bool(wants.get("impacts") or wants.get("quieter")),
                               quieter=bool(wants.get("quieter")))
                if "contact_times" in wants:
                    request["contacts"] = [round(t*fps) if t is not None else None for t in wants["contact_times"]]
            report["interactionRequest"] = request
    if "tracks" in wants and "beats" in wants:
        report["beatRequest"] = {
            "colors": [list(color) for color in wants["tracks"]], "boxes": list(wants["pair_boxes"]),
            "beats": [list(beat) for beat in wants["beats"]], "windows": list(wants["windows"]),
        }
    elif "tracks" in wants:
        report["trackRequest"] = {
            "colors": [list(color) for color in wants["tracks"]], "boxes": list(wants["pair_boxes"]),
            "directions": wants["directions"], "parallel": wants["parallel"],
            "pan": wants.get("pan"), "weather": wants.get("weather"),
        }
    if "paths" in wants or ("path" in wants and "rgb" in wants):
        request = _route_request(wants, fps, duration)
        if request:
            report["routeRequest"] = request
    if wants.get("skyline") or wants.get("mountain_range"):
        key = "skyline" if wants.get("skyline") else "mountain_range"
        evidence = "stepped roofs and distributed lit windows" if key == "skyline" else "three sloping peaks"
        if len(setting_pairs) >= 6:
            start, hits, size = _weakest_window(setting_pairs, fps, frames)
            observed = {"startFrame": start, "matches": hits, "frames": size}
            if "covered_frames" in measurements:
                observed["coveredPeakFramesInClip"] = measurements["covered_frames"]
                evidence = "three peaks including at most one temporarily covered peak"
            check(key, hits/size >= .8, observed, evidence + " in >= 80% of each window")
        else:
            check(key, None)
    if wants.get("ocean"):
        if len(setting_pairs) < max(5, round(frames/fps)):
            check("ocean", None)
        else:
            start, hits, size = _weakest_window(setting_pairs, fps, frames)
            check("ocean", hits >= .8*size, {"startFrame": start, "matches": hits, "frames": size},
                  "daylight horizon and moving ripples in >= 80% of comparisons per window")
    if wants.get("weather") or wants.get("starfield"):
        stars = wants.get("starfield")
        key = "starfield" if stars else "falling_" + wants["weather"]
        evidence = "persistent point lights" if stars else "falling particles"
        windows = max(1, round(frames / fps))
        if len(setting_pairs) >= max(5, windows):
            _, hits, length = _weakest_window(setting_pairs, fps, frames)
            lowest = hits / length
            check(key, lowest >= .6, round(lowest, 3),
                  evidence + " in >= 60% of comparisons in each roughly one-second window")
        else:
            check(key, None)
    if "color_sequence" in wants:
        directions = wants.get("sequence_wipes")
        _check_color_sequence(np.asarray(measurements["field_colors"]), fps, wants["color_sequence"], check,
                              directions, measurements)
        if not directions:
            check("field_uniformity", coverage >= .99, round(coverage, 4), "99% within 8 levels of each frame mean")
    if "color_edit" in wants:
        before, after, start, length = wants["color_edit"]
        times = np.arange(frames) / fps
        if not 0 < start <= start+length <= times[-1] or (length and length*fps < 3):
            check("color_edit", None, None, "visible endpoints and at least three intervals for a dissolve or wipe")
        else:
            mix = np.clip((times-start)/length, 0, 1) if length else (times >= start).astype(float)
            expected = np.asarray(before) + mix[:, None]*(np.asarray(after)-before)
            means = np.asarray(measurements["field_colors"])
            if "wipe" in wants:
                distance = np.abs(np.asarray(measurements["wipe_fronts"])-mix*measurements["wipe_extent"])
                check("color_edit_timing", distance.max() <= 2,
                      {"worstFrame": int(distance.argmax()), "maxPixelError": round(float(distance.max()), 3)},
                      {"direction": wants["wipe"], "tolerancePixels": 2})
            else:
                _check_color_edit_timing(means, times, fps, start, length, check)
            error = np.abs(means-expected).max(axis=1)
            check("color_edit", error.max() <= 8,
                  {"worstFrame": int(error.argmax()), "maxError": round(float(error.max()), 3)},
                  {"from": before, "to": after, "start": start, "duration": length})
        if "wipe" in wants:
            check("wipe_fields", coverage >= .99, round(coverage, 4),
                  "99% within 8 levels of the ordered colors outside the seam")
        else:
            check("field_uniformity", coverage >= .99, round(coverage, 4), "99% within 8 levels of each frame mean")
    if wants.get("solid"):
        check("solid_rgb", coverage >= .99 if "rgb" in wants else None,
              round(coverage, 4) if "rgb" in wants else None, wants.get("rgb"))
    if wants.get("still"):
        check("stillness", change < 1 if frames > 1 else None, round(change, 3), "max adjacent mean < 1")
    visible_pairs = sum(all(pair) for pair, _ in paired) if wants.get("paths") else len(paired)
    if wants.get("pan"):
        if (((wants.get("ball") or wants.get("box")) and len(centers) != frames)
                or (any(k in wants for k in ("paths", "tracks", "following", "orbit")) and visible_pairs != frames)):
            check("camera_pan", None)
        else:
            check_pan(drift, wants["pan"], check)
        if wants.get("tracking"):
            if checks["camera_pan"]["status"] == "unsupported":
                check("camera_tracking", None)
            else:
                error = np.abs(np.asarray(centers) - .5).max(axis=1)
                check("camera_tracking", checks["camera_pan"]["status"] == "pass" and error.max() <= .035,
                      {"maxOffset": round(float(error.max()), 4), "worstFrame": int(error.argmax())},
                      "subject within 3.5% of center on both axes throughout camera travel")
    if wants.get("camera"):
        # A missed actor leaves foreground motion in the background mask.
        single_missing = (wants.get("box") or wants.get("ball")) and len(centers) != frames
        pair_missing = any(k in wants for k in ("orbit", "tracks", "paths", "placement", "following", "collision")) and visible_pairs != frames
        score = None
        if not (single_missing or pair_missing):
            # A missing measurement prevents a pass but cannot erase
            # an observed background change elsewhere in the clip.
            worst = max((d for d in drift if d is not None), default=None)
            if worst is not None and (worst > 5 or None not in drift):
                score = worst
                report["backgroundPeakFrame"] = drift.index(worst) + 1
        check("fixed_background", score <= 5 if score is not None else None,
              round(score, 3) if score is not None else None, "mean drift <= 5")
    hits = []
    if wants.get("face_pass"):
        check_face_pass([sample for sample, _ in paired], paired[0][1], paired[-1][1], check)
    if wants.get("orbit"):
        _orbit(paired, frames, fps, duration, wants, check, drift)
    if wants.get("placement"):
        _placement(paired, frames, wants, check)
    if wants.get("following"):
        _following(paired, frames, wants, check, drift)
    if wants.get("crossing"):
        timed = "crossing_time" in wants
        evidence = _crossing(paired, wants["front"], check, wants["pair_boxes"], timed=timed,
                             route=wants.get("crossing_route"))
        if timed:
            when = wants["crossing_time"]
            target = when*fps if 0 < when < duration else None
            if evidence is None or target is None or not 0 < round(target) < frames:
                check("crossing_timing", None)
            else:
                estimates, rear, required = evidence
                covered = any(1-rear[i] > required for i in range(frames) if abs(i-target) <= 1)
                check("crossing_timing", covered and all(abs(i-target) <= 1 for i in estimates),
                      {"alignmentFrames": estimates, "covered": covered}, round(target, 4))
    if wants.get("tracks"):
        _tracks(paired, frames, fps, duration, wants, check, drift, report)
    if wants.get("paths"):
        check("two_subjects", visible_pairs == frames, visible_pairs, frames)
        _paired_paths(wants, paired, frames, fps, duration, check, drift, report)
    if wants.get("collision"):
        count = len(wants["collision"])
        hits = _chain_contacts(paired, frames, check, count)
        report["contactFrames"] = hits
        if "contact_times" in wants:
            targets = [round(min(t, duration)*fps) if t is not None else None
                       for t in wants["contact_times"]]
            anchors = [0, *(t for t in targets if t is not None), frames]
            if not hits or anchors[-2] >= round(duration*fps) or any(a >= b for a, b in zip(anchors, anchors[1:])):
                check("contact_timing", None, hits, targets)
            else:
                check("contact_timing", all(t is None or abs(i-t) <= 1 for i, t in zip(hits, targets)),
                      hits, targets)
    if wants.get("ball") or wants.get("box"):
        visible = len(centers) == frames if track else None
        check("box_hue_shape" if wants.get("box") else "ball_hue_shape", visible, len(centers), frames)
    if "light_side" in wants and "ball" not in wants and "box" not in wants:
        _check_lighting(measurements, wants, visible_pairs == frames, fps, frames, check)
    for i, key in enumerate(("finish_1", "finish_2")):
        if key in wants:
            _check_finish(measurements[key], wants[key], fps, frames, check, key, angular=wants["pair_boxes"][i])
    if "box_width" in wants or "diameter" in wants:
        if wants.get("placement") or wants.get("following"):
            visible = len(paired) == frames
        if "box_width" in wants:
            widths = np.asarray(measurements["box_width"])
            if visible and len(widths) == frames:
                error = abs(widths-wants["box_width"])
                check("box_width", error.max() <= .015,
                      {"min": round(float(widths.min()), 4), "max": round(float(widths.max()), 4),
                       "worstFrame": int(error.argmax())}, wants["box_width"])
            else:
                check("box_width", None)
        if "diameter" in wants:
            sizes = np.asarray(measurements["diameter"])
            if visible and len(sizes) == frames:
                error = abs(sizes-wants["diameter"])
                # Compression can trim the dim rim on one axis. Bound
                # both individual spans and their per-frame mean.
                close = abs(sizes.mean(axis=1)-wants["diameter"]) <= .015
                check("diameter", error.max() <= .02 and close.all(),
                      {"min": round(float(sizes.min()), 4), "max": round(float(sizes.max()), 4),
                       "worstFrame": int(error.argmax()//2)}, wants["diameter"])
            else:
                check("diameter", None)
    if wants.get("ball") or wants.get("box"):
        if "finish" in wants:
            _check_finish(measurements["finish"], wants["finish"], fps, frames, check, angular=wants.get("box"))
        _check_lighting(measurements, wants, visible, fps, frames, check)
        if visible:
            hits = _contacts(centers, measurements["sampleHeight"])
        if "path" in wants:
            _check_path("waypoints", wants, centers, frames, fps, 0., duration, check)
        if "direction" in wants:
            _single_travel(centers if visible else None, drift, wants, report, check)
        if "bounce" in wants:
            count = wants["bounce"]
            check("bounces", (len(hits) == count if count else bool(hits)) if visible else None,
                  len(hits) if visible else None, count or "at least one")
            report["contactFrames"] = hits[:12]
            if "bounce_times" in wants:
                targets = [round(min(duration, t)*fps) for t in wants["bounce_times"]]
                anchors = [0, *targets, frames]
                if not visible or any(b-a < 3 for a, b in zip(anchors, anchors[1:])):
                    check("bounce_timing", None, hits[:12], targets)
                else:
                    timely = len(hits) == len(targets) and all(abs(t-i) <= 1 for t, i in zip(targets, hits))
                    check("bounce_timing", timely, hits[:12], targets)
    try:
        clock = inspect_audio(path, MAX_SECONDS + 1)
        channels = clock.channels
        if not 1 <= channels <= 8:
            check("audio_channels", None, channels, "one to eight channels")
            return finish()
        report["audioChannels"] = channels
        check("audio_timing", clock.continuous,
              {"block": clock.worst_block, "errorSamples": round(clock.error_samples, 3), "rate": clock.rate},
              "within one source sample of continuous playback")
        if not clock.continuous:
            return finish()
        samples, onsets, energies = _audio(path, channels=channels)
    except MultipleStreamsError as exc:
        check("audio_streams", None, exc.count, 1)
        return finish()
    except (FileNotFoundError, KeyError, ZeroDivisionError):
        check("audio_timing", None, None, "ffprobe decoded audio timestamps")
        return finish()
    except (ValueError, OSError, subprocess.SubprocessError):
        check("audio_decode", False)
        return finish()
    check("audio_duration", abs(len(samples) / RATE - duration) <= max(.05, 1 / fps),
          round(len(samples) / RATE, 3), duration)
    if wants.get("silence"):
        peak = max(abs(int(samples.min())), abs(int(samples.max())))
        check("silence", peak <= 1, peak, "peak <= 1 in every channel")
    selected = samples
    if "isolated" in wants:
        side = wants["isolated"]
        check("stereo_channels", channels == 2, channels, 2)
        selected = None
        if channels == 2 and "sound_sides" in wants:
            edges = _sound_edges(frames, fps, wants, check)
            if edges:
                selected = samples
                sides = wants["sound_sides"]
                peaks = []
                for i, (start, end) in enumerate(zip(edges, edges[1:])):
                    # Allow one frame of codec spill on each side of a channel cut.
                    start += int(i > 0 and sides[i-1] != sides[i])
                    end -= int(i+1 < len(sides) and sides[i+1] != sides[i])
                    stop = round(end*RATE/fps) if end < frames else len(samples)
                    quiet = samples[round(start*RATE/fps):stop, int(sides[i] == "left")]
                    peaks.append(max(abs(int(quiet.min())), abs(int(quiet.max()))) if quiet.size else None)
                check("channel_isolation", None not in peaks and max(peaks) <= 1, peaks,
                      "peak <= 1 on the inactive side outside one frame of each channel cut")
        elif channels == 2:
            index = 0 if side == "left" else 1
            selected = samples[:, index]
            other = samples[:, 1-index]
            peak = max(abs(int(other.min())), abs(int(other.max())))
            check("channel_isolation", peak <= 1, peak, f"peak <= 1 outside the {side} channel")
    if selected is not None and ("acoustics" in wants or "sound_cells" in wants
                                 or "mono_mix" in wants or ("stereo" in wants and channels == 2)):
        _sound_continuity(selected, fps, frames, wants, check)
    if selected is not None and "acoustics" in wants:
        _acoustics(selected, fps, frames, wants["acoustics"], check, report)
    if selected is not None and "sound_cells" in wants:
        _sound_sequence(_measured_bins(selected, fps, frames), fps, wants, check, report)
    if "stereo" in wants:
        check("stereo_channels", channels == 2, channels, 2)
        if channels == 2:
            _stereo_cells(samples, fps, frames, wants, check)
        else:
            check("sound_overlap", False, channels, "two delivered channels")
    if "mono_mix" in wants:
        _mono_layers(path, samples, fps, frames, wants["mono_mix"], check, channels=channels)
    if wants.get("impacts") or wants.get("quieter"):
        report["onsetSeconds"] = onsets[:12]
        check("audible_impacts", bool(onsets) and (not hits or len(onsets) == len(hits)),
              len(onsets), len(hits) or "at least one")
        offsets = [round(abs(t * fps - f), 3) for t, f in zip(onsets, hits)]
        check("impact_sync", (len(onsets) == len(hits) and max(offsets, default=2) <= 1)
              if hits else None, offsets[:12], "within 1 frame")
        if wants.get("quieter"):
            check("decreasing_energy", len(energies) >= 2 and all(a > b for a, b in zip(energies, energies[1:])),
                  [round(x / max(energies), 6) for x in energies[:12]], "strictly decreasing")
    return finish()


def verify_render(path, plan, prompt, duration):
    """Keep verification errors visible without losing an otherwise playable render."""
    try:
        return verify_output(path, prompt, duration, bindings=plan.bindings if plan else (),
                             plan_id=plan.plan_id if plan else None)
    except Exception:
        logging.getLogger(__name__).exception("Output verification unavailable")
        return {"version": VERSION, "planId": plan.plan_id if plan else None, "status": "error", "checks": {}}


def header_value(report):
    """Bound the HTTP projection. Detailed reports stay available to Python callers."""
    value = json.dumps(report, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    if len(value) > 4096:
        value = json.dumps({**report, "checks": {k: {"status": v["status"]} for k, v in report["checks"].items()}})
    return value
