"""Directed primitive subjects with independent identities and a common time axis."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .scene_graph import LayerKeyframe, SceneLayer

_OBJECT = re.compile(r"\b(ball|circle|sphere|cube|box|square|block)\b", re.I)
_LABEL = re.compile(r'["“]([A-Za-z][A-Za-z0-9_-]{0,31})["”]')
_NAMING = re.compile(r"\s+(?:named|called)\s+", re.I)
_RELATION = re.compile(
    r"\b(hits?|strikes?|collides? with|bumps? into|passes? behind|passes? in front of|"
    r"orbits?|follows?|left of|right of|above|below)\b", re.I)
_TURNS = re.compile(r"(?<!\w)(once|twice|(?:one|two|three|four|five|six|[-\d.]+) (?:times?|turns?))\b", re.I)
_MOVE = re.compile(r"\b(?:move[sd]?|rolls?|slides?|travels?|goes|drifts?|bounces?)\s+"
                   r"(?:(?:from )?(?:left|right) to |to |to the )?(left|right|up|down)\b", re.I)
_BOUNCE = re.compile(r"\bbounc(?:e|es|ing)\s+(once|twice|(?:one|two|three|[1-3]) times?)\b", re.I)
_COUNT = {"once": 1, "twice": 2, "one": 1, "two": 2, "three": 3, "1": 1, "2": 2, "3": 3}
_ORBIT_COUNT = {**_COUNT, "four": 4, "five": 5, "six": 6, "4": 4, "5": 5, "6": 6}
_RADIUS = .058
_SPACING = re.compile(r"\bwith cent(?:er|re)s\s+(-?\d+(?:\.\d+)?)\s*% apart\b", re.I)
_PATH_START = re.compile(r"\b(moves?|slides?|travels?|curves?)\s+from\s*(?=\()", re.I)
_PERCENT = r"(\d{1,3}(?:\.\d+)?)\s*%"
_POINT = re.compile(rf"\(\s*{_PERCENT}\s*,\s*{_PERCENT}\s*\)")
_LINK = re.compile(r"\s*,?\s*(via|to)\b\s*", re.I)
_ARRIVAL = re.compile(r"\s+at\s+(\d+(?:\.\d+)?)\s*(?:s|seconds?)\b", re.I)


def _waypoints(text):
    """Read a screen-space path. The first and last points are mandatory."""
    match = _PATH_START.search(text)
    if not match:
        return None
    points, arrivals = [], {}
    pos, final = match.end(), False
    while len(points) < 12:
        point = _POINT.match(text, pos)
        if not point:
            break
        x, y = (float(value) / 100 for value in point.groups())
        if max(x, y) > 1:
            break
        points.append((x, y))
        pos = point.end()
        if re.match(r"\s+at\b", text[pos:], re.I):
            arrival = _ARRIVAL.match(text, pos)
            if not arrival or final or len(points) == 1:
                raise ValueError("Only intermediate via points can specify an arrival time in seconds.")
            arrivals[len(points)-1] = float(arrival[1])
            pos = arrival.end()
        link = _LINK.match(text, pos)
        if final:
            if not link:
                curved = match[1].lower().startswith("curve")
                if curved and len(points) < 3:
                    raise ValueError("A curve needs at least one intermediate via point.")
                return points, arrivals, curved
            break
        if not link:
            break
        pos, final = link.end(), link[1].lower() == "to"
    raise ValueError("Use 2–12 points from (x%, y%) via optional points to (x%, y%), each within 0–100%.")


def _path_times(count, arrivals, start, end):
    """Use absolute clip times and divide each unanchored interval evenly."""
    times = [start]
    for index, arrival in [*arrivals.items(), (count - 1, end)]:
        previous = times[-1]
        if not previous < arrival <= end:
            raise ValueError("Waypoint times must increase inside the action interval.")
        legs = index - len(times) + 1
        times.extend(previous + (arrival - previous) * i / legs for i in range(1, legs))
        times.append(arrival)
    return times


def _curve_controls(points, times):
    """Convert time-weighted monotone Hermite tangents to cubic Bézier controls."""
    velocities = [(0., 0.)]
    for i in range(1, len(points)-1):
        before, after = times[i] - times[i-1], times[i+1] - times[i]
        w1, w2 = 2*after + before, after + 2*before
        velocity = []
        for a, b, c in zip(points[i-1], points[i], points[i+1]):
            left, right = (b-a) / before, (c-b) / after
            # A hold or reversal flattens just this component of velocity.
            velocity.append((w1+w2) / (w1/left + w2/right) if left*right > 0 else 0.)
        velocities.append(tuple(velocity))
    velocities.append((0., 0.))
    for i, (start, end) in enumerate(zip(times, times[1:])):
        scale = (end - start) / 3
        first = [p + scale*v for p, v in zip(points[i], velocities[i])]
        second = [p - scale*v for p, v in zip(points[i+1], velocities[i+1])]
        yield start, [first, second]


@dataclass
class Actor:
    key: str
    kind: str
    binding: dict
    label: str | None = None
    x: float = .5
    y: float = .55

    def layer(self):
        return SceneLayer(self.key, self.kind, tuple(self.binding["rgb"]),
                          form={"radius_mul": 1.0, "aspect": 1.0}, keyframes=[])


def _actors(prompt, matches):
    actors, mentions = {}, []
    named = {}
    declarations = set()
    # Preserve source offsets while excluding quoted identifiers from the grammar.
    masked = _LABEL.sub(lambda m: " " * len(m[0]), prompt)
    nouns = list(_OBJECT.finditer(masked))
    for noun in nouns:
        candidates = [m for m in matches if m["domain"] == "color" and m["span"][1] <= noun.start()
                      and not prompt[m["span"][1]:noun.start()].strip()]
        if not candidates or not candidates[0]["confidence"]:
            continue
        hit = candidates[0]
        kind = "circle" if noun[0].lower() in ("ball", "circle", "sphere") else "rect"
        naming = _NAMING.match(prompt, noun.end())
        label = _LABEL.match(prompt, naming.end()) if naming else None
        if naming and not label and len(nouns) > 1:
            raise ValueError("Use a double-quoted, single-word name for each named subject.")
        name = label[1] if label else None
        identity = (hit["id"], kind, name)
        if label:
            if name.casefold() in named:
                raise ValueError("Give each subject a unique quoted name and declare it only once.")
            declarations.add(label.start())
        if identity not in actors:
            key = f"actor{len(actors)}"
            binding = {**hit, "name": hit["text"], "rgb": hit["recipe"]["rgb"], "target": key, "locked": True}
            actors[identity] = Actor(key, kind, binding, name)
        actor = actors[identity]
        if label:
            named[name.casefold()] = (label.end(), actor)
        mentions.append((hit["span"][0], label.end() if label else noun.end(), actor))
    if len(mentions) != len(nouns):
        return list(actors.values()), [], masked
    if named:
        if any((color, kind, None) in actors for color, kind, label in actors if label):
            raise ValueError("Use distinct quoted names for every copy of the same color and shape.")
        for label in _LABEL.finditer(prompt):
            if label.start() in declarations:
                continue
            found = named.get(label[1].casefold())
            if not found or found[0] > label.start():
                raise ValueError("Declare each quoted subject name before referring to it.")
            mentions.append((label.start(), label.end(), found[1]))
        mentions.sort(key=lambda row: row[0])
    return list(actors.values()), mentions, masked


def _intervals(prompt, duration):
    # A "then" boundary splits the remaining timeline proportionally unless timed explicitly.
    boundaries = list(re.finditer(r"\b(?:and\s+)?then\b(?:\s+at\s+(\d+(?:\.\d+)?)\s*(?:s|seconds?))?", prompt, re.I))
    starts = [0, *(b.end() for b in boundaries)]
    ends = [*(b.start() for b in boundaries), len(prompt)]
    times = [0., *(float(b[1]) if b[1] else duration * (i + 1) / len(starts)
                   for i, b in enumerate(boundaries)), duration]
    if any(b <= a for a, b in zip(times, times[1:])):
        return []
    return list(zip(starts, ends, times, times[1:]))


def _put(layer, t, x, y):
    if layer.keyframes and layer.keyframes[-1].t == t:
        layer.keyframes.pop()
    layer.keyframes.append(LayerKeyframe(t, x, y))


def _orbit(layer, actor, partner, start, end, turns, direction, radius, start_degrees):
    """Sample an ellipse in frame coordinates. Screen y increases downward."""
    partner.x = partner.y = .5
    steps = 48 * turns
    sign = -1 if direction == "counterclockwise" else 1
    for i in range(steps + 1):
        angle = math.radians(start_degrees) + sign * math.tau * (i % 48) / 48
        actor.x = partner.x + radius * math.cos(angle)
        actor.y = partner.y + radius * math.sin(angle)
        if not i and start:
            _put(layer, 0, actor.x, actor.y)
        _put(layer, start + (end-start) * i / steps, actor.x, actor.y)
    layer.keyframes[-1].t = end


def _jump(layer, start, end, x, dest, count, events):
    # The first descent starts at rest. Each rebound retains 75% vertical speed.
    half = (end - start) / (1 + sum(2 * .75**i for i in range(1, count)) + .75**count)
    t = start
    height = .76 - (layer.keyframes[-1].y if layer.keyframes else .2)
    height = max(.02, height)
    for arc in range(count + 1):
        rise = .75**arc
        a, b = (.5 if not arc else 0.), (.5 if arc == count else 1.)
        for i in range(17):
            u = a + (b - a) * i / 16
            sec = t + 2 * half * rise * (u - a)
            _put(layer, sec, x + (dest - x) * (sec - start) / (end - start),
                 .76 - height * rise**2 * 4 * u * (1 - u))
        t = layer.keyframes[-1].t
        if arc < count:
            events.append(dict(t_sec=t, kind="bounce", layer_id=layer.id, strength=.85 * rise))
    layer.keyframes[-1].t = end
    layer.bounce = True


def _collision_chain(prompt, mentions, actors, duration):
    count = len(actors)
    if count < 2 or any(a.kind != "circle" for a in actors):
        return [], []
    if len(mentions) == 2*count and all(a.label for a in actors):
        mentions = mentions[count:]
    if len(mentions) != count or len({m[2].key for m in mentions}) != count:
        return [], []
    arrivals = {}
    strike = r"(?:hits|strikes|bumps into|collides with)\s+(?:(?:an?|the)\s+)?"
    offset = mentions[0][1]
    for i, after in enumerate(mentions[1:]):
        link = r"\s*,?\s*which\s+(?:then\s+)?" if i else r"\s+"
        if not re.fullmatch(link + strike, prompt[offset:after[0]], re.I):
            return [], []
        offset = after[1]
        arrival = _ARRIVAL.match(prompt, offset)
        if arrival:
            arrivals[i+1] = float(arrival[1])
            offset = arrival.end()
        elif re.match(r"\s+at\s+[-.\d]", prompt[after[1]:], re.I):
            raise ValueError("Specify contact times in seconds, for example at 0.75s.")
    if count == 2 and not arrivals:
        return [], []
    try:
        times = _path_times(count+1, arrivals, 0., duration)
    except ValueError as exc:
        raise ValueError("Contact times must increase strictly inside the clip.") from exc
    return [m[2] for m in mentions], times


def _transfer_chain(actors, layers, times, radius):
    """Equal masses transfer one constant horizontal velocity at each contact."""
    count = len(actors)
    duration = times[-1]
    speed = (.76 - 2*radius*(count-1)) / duration
    actions, events = [], []
    for i, actor in enumerate(actors):
        layer = layers[actor.key]
        start, stop = times[i:i+2]
        x = .12 + 2*i*radius + speed*start
        step = speed*(stop-start)
        _put(layer, 0., x, actor.y)
        _put(layer, start, x, actor.y)
        _put(layer, stop, x+step, actor.y)
        _put(layer, duration, x+step, actor.y)
        if i+1 < count:
            actions.append(dict(subject=actor.key, object=actors[i+1].key, verb="collision",
                                start=start, contact=stop, end=duration))
            events.append(dict(kind="impact", layer_id=actor.key, t_sec=stop, strength=.9))
    return actions, events


def vertical_pair_fits(diameter, width, separation, following, aspect=16/9):
    """Reserve clearance for the 16:9 studio upgrade and balanced replay."""
    aspect = max(16/9, aspect)
    # The pitched studio cube projects slightly taller than its declared width.
    ball, box = diameter*aspect/2, width*aspect*1.02/2
    gap = separation if separation is not None else (.36 if following else .42)
    edge = .18 if following else (1-gap)/2
    return ball + box + .03 <= gap + 1e-9 and max(ball, box) + .015 <= edge + 1e-9


def compose(plan, motion_prompt=None):
    """Return False for ordinary single-subject or unsupported briefs."""
    prompt, duration = motion_prompt or plan.prompt, plan.duration
    try:
        actors, mentions, prompt = _actors(prompt, plan.resolutions)
    except ValueError as exc:
        plan.warnings.append(str(exc))
        return False
    path_request = _PATH_START.search(prompt)
    # Explicit travel uses the same fixed frame and linear track
    # as a directed pair, without an inferred tracking camera or extra props.
    travel = None
    if len(mentions) == 1:
        travel = _MOVE.match(prompt[mentions[0][1]:].lstrip())
    single_move = (travel
                   and re.match(r"(?:moves?|slides?|rolls?)\b", travel[0], re.I)
                   and not _RELATION.search(prompt) and not _BOUNCE.search(prompt))
    if len(actors) < 2 and not (path_request and actors) and not single_move:
        if path_request:
            plan.warnings.append("A path needs a colored ball or box.")
        if len(mentions) >= 2 and re.search(r"\band (?:a|another) ", prompt, re.I):
            plan.warnings.append("Repeated identical subjects need distinct quoted names or colors.")
        return False
    if len(actors) > 6 or not mentions:
        plan.warnings.append("Directed groups require two to six individually colored primitives.")
        return False
    try:
        chain, contact_times = _collision_chain(prompt, mentions, actors, duration)
    except ValueError as exc:
        plan.warnings.append(str(exc))
        return False
    intervals = [] if chain else _intervals(prompt, duration)
    if not intervals and not chain:
        plan.warnings.append("Sequence boundaries must increase within the clip.")
        return False
    for i, actor in enumerate(actors):
        actor.x = .19 + .62 * i / max(1, len(actors) - 1)
        # Pre-position later actors before their turn. They must hold still
        # through earlier beats rather than jump to their start point.
        for idx, (_, after, subject) in enumerate(mentions):
            if subject is not actor:
                continue
            stop = mentions[idx + 1][0] if idx + 1 < len(mentions) else len(prompt)
            clause = prompt[after:stop]
            if (not actor.label or _MOVE.search(clause) or _BOUNCE.search(clause)
                    or _RELATION.search(clause) or _PATH_START.search(clause)):
                break
        if _PATH_START.search(clause):
            try:
                points, _, _ = _waypoints(clause)
                actor.x, actor.y = points[0]
            except ValueError as exc:
                plan.warnings.append(str(exc))
                return False
            continue
        move = _MOVE.search(clause)
        if move and move[1].lower() in ("left", "right"):
            actor.x = .15 if move[1].lower() == "right" else .85
            actor.y = .5 if len(actors) == 1 else .24 + .52 * i / (len(actors) - 1)
        elif move:
            actor.x = .5 if len(actors) == 1 else actor.x
            actor.y = .8 if move[1].lower() == "up" else .2
        if _BOUNCE.search(clause):
            actor.y = .2
    layers = {a.key: a.layer() for a in actors}
    controls = {a.key: {} for a in actors}
    # Reserve space for travel as well as the resting diameters.
    # Leave the horizon and lower wave field visible during a transfer.
    ocean_chain = plan.spec.setting == "ocean" and len(chain) == 3
    radius = min(_RADIUS, (.15 if ocean_chain else .20)/len(chain)) if chain else _RADIUS
    actions, events = _transfer_chain(chain, layers, contact_times, radius) if chain else ([], [])
    for left, right, start, end in intervals:
        entries = [(i, j, a) for i, j, a in mentions if left <= i < right]
        if not entries:
            if actions:
                last = actions[-1]["subject"]
                entries = [(left, left, next(a for a in actors if a.key == last))]
            else:
                plan.warnings.append("Repeat the subject's color and shape after each timeline boundary.")
        shared = ""
        if len(entries) > 1 and all(re.fullmatch(r"\s*(?:,|and|, and)\s*(?:a |the )?",
                                                   prompt[a[1]:b[0]], re.I)
                                    for a, b in zip(entries, entries[1:])):
            shared = prompt[entries[-1][1]:right]
        claimed = set()
        for index, (_, stop, actor) in enumerate(entries):
            if actor.key in claimed:
                continue
            other = entries[index + 1] if index + 1 < len(entries) else None
            words = shared or prompt[stop:other[0] if other else right]
            pair = _RELATION.search(words) if other else None
            layer = layers[actor.key]
            action = {"subject": actor.key, "start": start, "end": end}
            try:
                route = _waypoints(words)
                if route:
                    path, arrivals, curved = route
                    times = _path_times(len(path), arrivals, start, end)
            except ValueError as exc:
                plan.warnings.append(str(exc))
                return False
            if route:
                if start and math.dist((actor.x, actor.y), path[0]) > 1e-6:
                    plan.warnings.append("A later path must start at the actor's previous endpoint.")
                    return False
                for t, (x, y) in zip(times, path):
                    _put(layer, t, x, y)
                actor.x, actor.y = path[-1]
                action.update(verb="curve" if curved else "path", points=path)
                if curved:
                    controls[actor.key].update(_curve_controls(path, times))
                if arrivals:
                    action["pointSeconds"] = times
            elif pair and other[2] is not actor:
                partner = other[2]
                dest = layers[partner.key]
                relation = pair[0].lower()
                action.update(verb=relation, object=partner.key)
                if relation in ("left of", "right of", "above", "below"):
                    if start:
                        plan.warnings.append("Later placement changes require a movement instruction.")
                        continue
                    vertical = relation in ("above", "below")
                    limit = entries[index+2][0] if index+2 < len(entries) else right
                    spacing = _SPACING.search(prompt, other[1], limit)
                    gap = .42 if vertical else .50
                    if spacing:
                        gap = float(spacing[1])/100
                        low, high = (30, 60) if vertical else (20, 70)
                        if not low/100 <= gap <= high/100:
                            plan.warnings.append(f"Placement centers must be {low}% to {high}% apart.")
                            return False
                        action["separation"] = gap
                    offset = gap/2 if relation in ("above", "left of") else -gap/2
                    if vertical:
                        actor.x = partner.x = .5
                        actor.y, partner.y = .5-offset, .5+offset
                    else:
                        actor.x, partner.x = .5-offset, .5+offset
                elif relation.startswith("orbit"):
                    if start or partner.key in claimed:
                        plan.warnings.append("Orbit needs an unclaimed center in the opening beat.")
                        continue
                    tail = entries[index+2][0] if index + 2 < len(entries) else right
                    motion = prompt[stop:tail]
                    count = _TURNS.search(motion)
                    token = count[1].lower().split()[0] if count else "once"
                    turns = _ORBIT_COUNT.get(token)
                    if not turns:
                        plan.warnings.append("Orbit supports one to six whole turns.")
                        continue
                    direction = ("counterclockwise" if re.search(
                        r"\b(?:counter[- ]?|anti[- ]?)clockwise\b", motion, re.I) else "clockwise")
                    suffix = prompt[other[1]:tail]
                    radii = re.findall(r"\bwith (?:a )?radius (?:of )?(-?\d+(?:\.\d+)?)\s*%(?!\w)", suffix, re.I)
                    requests = re.findall(r"\bwith (?:a )?radius\b", suffix, re.I)
                    if requests:
                        if len(requests) != 1 or len(radii) != 1 or not 20 <= float(radii[0]) <= 36:
                            plan.warnings.append("Specify one orbit radius between 20% and 36%.")
                            return False
                        action["radius"] = float(radii[0])/100
                    starts = re.findall(r"\bstarting at\b", suffix, re.I)
                    if starts:
                        angle = re.search(r"\bstarting at (\d+(?:\.\d+)?)\s*(?:degrees?\b|°(?!\w))", suffix, re.I)
                        if len(starts) != 1 or not angle or not 0 <= float(angle[1]) < 360:
                            plan.warnings.append("Specify one orbit start angle from 0 up to but excluding 360 degrees.")
                            return False
                        action["start_degrees"] = float(angle[1])
                    windows = re.findall(r"\bfrom\s+(?=[-+.\d])", suffix, re.I)
                    if windows:
                        seconds = r"(\d+(?:\.\d+)?)\s*(?:s|seconds?)\b"
                        window = re.search(rf"\bfrom\s+{seconds}\s+to\s+{seconds}", suffix, re.I)
                        if len(windows) != 1 or not window or not 0 <= float(window[1]) < float(window[2]) <= end:
                            plan.warnings.append("Specify one increasing orbit interval in seconds within the opening beat.")
                            return False
                        action.update(start=float(window[1]), end=float(window[2]), timed=True)
                    _orbit(layer, actor, partner, action["start"], action["end"], turns, direction, action.get("radius", .27),
                           action.get("start_degrees", 0.))
                    action.update(verb="orbit", count=turns, direction=direction)
                elif relation.startswith("pass"):
                    offset = other[1]
                    route = re.match(r"\s+from (left to right|right to left|top to bottom|bottom to top)\b",
                                     prompt[offset:right], re.I)
                    vertical = False
                    if route:
                        if start:
                            plan.warnings.append("A directed pass must start in the opening beat.")
                            return False
                        direction = route[1].lower()
                        action["direction"] = direction
                        offset += route.end()
                        vertical = direction in ("top to bottom", "bottom to top")
                        if vertical:
                            # Leave a longer unobstructed approach on the
                            # shorter axis so the crossing time is observable.
                            actor.x = partner.x = partner.y = .5
                            actor.y = .14 if direction == "top to bottom" else .86
                        else:
                            actor.x = .15 if direction == "left to right" else .85
                            partner.x = .5
                    elif re.match(r"\s+from\b", prompt[offset:right], re.I):
                        plan.warnings.append("Specify a pass between opposite edges, for example from right to left.")
                        return False
                    elif not start:
                        actor.x, partner.x = .15, .5
                    if not vertical:
                        actor.y = partner.y
                    layer.z = 0 if "behind" in relation else 2
                    _put(layer, start, actor.x, actor.y)
                    arrival = _ARRIVAL.match(prompt, offset, right)
                    if arrival:
                        when = float(arrival[1])
                        if not start < when < end:
                            plan.warnings.append("Crossing time must be strictly inside the action interval.")
                            return False
                        _put(layer, when, partner.x, partner.y)
                        action["crossing"] = when
                    elif re.match(r"\s+at\s+[-.\d]", prompt[offset:right], re.I):
                        plan.warnings.append("Specify crossing time in seconds, for example at 0.75s.")
                        return False
                    if vertical:
                        actor.y = 1 - actor.y
                    else:
                        actor.x = .85 if actor.x < partner.x else .15
                    _put(layer, end, actor.x, actor.y)
                elif relation.startswith("follow"):
                    tail = prompt[other[1]:entries[index+2][0] if index+2 < len(entries) else right]
                    heading = re.match(r"\s+(?:to (?:the )?)?(left|right|up|down)\b", tail, re.I)
                    direction = heading[1].lower() if heading else "right"
                    vertical = direction in ("up", "down")
                    spacing = _SPACING.search(tail)
                    gap = float(spacing[1])/100 if spacing else (.36 if vertical else .22)
                    low, high, axis = (32, 48, "height") if vertical else (16, 50, "width")
                    if not low/100 <= gap <= high/100:
                        plan.warnings.append(f"Following centers must be {low}% to {high}% of frame {axis} apart.")
                        return False
                    if start and (heading or spacing):
                        plan.warnings.append("Directed following must start in the opening beat.")
                        return False
                    sign = -1 if direction in ("left", "up") else 1
                    travel = sign*((.64 if vertical else .74)-gap)
                    if not start:
                        if vertical:
                            actor.x = partner.x = .5
                            actor.y = .82 if sign < 0 else .18
                            partner.y = actor.y + sign*gap
                        else:
                            actor.x = .88 if sign < 0 else .12
                            partner.x = actor.x + sign*gap
                            actor.y = partner.y
                        action.update(direction=direction, separation=gap)
                    for obj in (actor, partner):
                        _put(layers[obj.key], start, obj.x, obj.y)
                        if vertical:
                            obj.y += travel
                        else:
                            obj.x = min(.9, obj.x + travel)
                        _put(layers[obj.key], end, obj.x, obj.y)
                else:
                    # Equal masses, restitution 1. Transfer the incoming velocity
                    # at first contact and keep both centers inside the frame.
                    if not start:
                        actor.x, partner.x = .14, .55
                    sign = 1 if actor.x < partner.x else -1
                    contact = partner.x - sign * 2 * _RADIUS
                    final = .88 if sign > 0 else .12
                    travel = abs(contact - actor.x) + abs(final - partner.x)
                    if travel < .01 or (contact - actor.x) * sign < 0:
                        plan.warnings.append("Overlapping subjects prevent an isolated collision.")
                        continue
                    when = start + (end - start) * abs(contact - actor.x) / travel
                    actor.y = partner.y
                    _put(layer, start, actor.x, actor.y)
                    _put(layer, when, contact, actor.y)
                    _put(dest, when, partner.x, partner.y)
                    _put(dest, end, final, partner.y)
                    actor.x, partner.x = contact, final
                    action.update(verb="collision", contact=when)
                    events.append(dict(kind="impact", layer_id=actor.key, t_sec=when, strength=.9))
                claimed.add(partner.key)
            else:
                move, jump = _MOVE.search(words), _BOUNCE.search(words)
                if jump and not move:
                    move = re.search(r"\bto (?:the )?(left|right)\b", words, re.I)
                if not move and not jump:
                    continue
                direction = move[1].lower() if move else None
                if not start and direction in ("left", "right") and not jump:
                    actor.x = .15 if direction == "right" else .85
                    actor.y = .5 if len(actors) == 1 else .24 + .52 * actors.index(actor) / (len(actors) - 1)
                x = {"right": .85, "left": .15}.get(direction, actor.x)
                y = {"up": .2, "down": .8}.get(direction, actor.y)
                if jump:
                    count = _COUNT[jump[1].lower().split()[0]]
                    _jump(layer, start, end, actor.x, x, count, events)
                    y = layer.keyframes[-1].y
                    action.update(verb="bounce", count=count, direction=direction)
                else:
                    _put(layer, start, actor.x, actor.y)
                    _put(layer, end, x, y)
                    action.update(verb="move", direction=direction)
                actor.x, actor.y = x, y
            actions.append(action)
            claimed.add(actor.key)
        for actor in actors:
            layer = layers[actor.key]
            if not layer.keyframes:
                _put(layer, 0, actor.x, actor.y)
            if layer.keyframes[-1].t < end:
                _put(layer, end, actor.x, actor.y)
    spec, inst = plan.spec, plan.instruction
    vertical_pass = {key for action in actions if action.get("direction") in ("top to bottom", "bottom to top")
                     for key in (action["subject"], action["object"])}
    sizes = {key: .044 for key in vertical_pass}
    for action in actions:
        if action["verb"] == "orbit" and action.get("timed"):
            plan.bindings.append(dict(domain="timing", key="orbit_window", subject=action["subject"],
                                      seconds=[action["start"], action["end"]], source="instruction", locked=True))
        if action["verb"] == "orbit" and "start_degrees" in action:
            plan.bindings.append(dict(domain="geometry", key="orbit_start", subject=action["subject"],
                                      degrees=action["start_degrees"], source="instruction", locked=True))
        if action["verb"] == "orbit" and "radius" in action:
            reach = action["radius"]
            # Leave clearance between the actors and at both vertical extremes.
            mover, center = layers[action["subject"]], layers[action["object"]]
            # Tilted boxes project a taller silhouette than spheres.
            outer = 1.35 if mover.kind == "rect" else 1.
            inner = 1.35 if center.kind == "rect" else 1.
            # Scale round pairs with wide orbits to retain small reflected
            # details, within the clearance available at the frame edge.
            nominal = max(radius, .20*reach) if outer == inner == 1 else radius
            size = min(nominal, .52*reach/(outer+inner), .52*(.48-reach)/outer)
            sizes[action["subject"]] = sizes[action["object"]] = size
            plan.bindings.append(dict(domain="geometry", key="orbit_radius", subject=action["subject"],
                                      fraction=reach, source="instruction", locked=True))
    spec.scene_layers = [{**layer.to_dict(), "width_radius": sizes.get(key, radius), "linear": True}
                         for key, layer in layers.items()]
    for actor, layer in zip(actors, spec.scene_layers):
        for keyframe in layer["keyframes"]:
            if keyframe["t"] in controls[actor.key]:
                keyframe["bezier"] = controls[actor.key][keyframe["t"]]
        if actor.label:
            layer["label"] = actor.label
    spec.instance.update(actions=actions, color_bindings=[a.binding for a in actors],
                         subject_colors={a.key: a.binding["rgb"] for a in actors}, studio_background=not spec.setting)
    spec.composition_balance, spec.composition_symmetry = "balanced", "slight"
    if re.search(r"\b(?:follow the|tracking camera|pan camera|camera zoom)\b", prompt, re.I):
        plan.warnings.append("Directed groups currently use a fixed camera.")
    spec.camera_motion = inst.camera_motion = "static"
    spec.shot_type = inst.shot_type = "medium"
    spec.camera_steadiness = "locked"
    spec.script_beats = spec.text_overlay = inst.text_overlay = None
    spec.creation_mode, spec.shape_overlay = "blended", "none"
    spec.pure_colors = None
    if not spec.setting:
        spec.palette_colors = [(44, 44, 44), (168, 168, 168)]
    inst.entities = [dict(id=a.key, kind=a.kind, label=a.label or a.binding["name"],
                          prop_color=a.binding["rgb"]) for a in actors]
    inst.sfx_events = spec.sfx_events = sorted(events, key=lambda e: e["t_sec"])
    if events and inst.audio_presence != "silence":
        spec.audio_presence = inst.audio_presence = "events"
    plan.bindings.extend(a.binding for a in actors)
    return True
