"""Scene-aware defaults for the base Wan renderer. No model or network access."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from .verification import intent, SETTINGS
from .motion import choreography

from .model_render import (
    PHOTOREAL_SUFFIX, _CAMERA, _LIGHTING, _SHOT, _lab_to_srgb, _srgb_to_lab, color_match, palette_phrase,
)


@dataclass(frozen=True)
class RenderPlan:
    prompt: str
    exposure: str
    depth_scale: float
    reason: str
    camera: str
    exclusions: str
    structure_prompt: str
    subject: str = ""
    count: int = 1
    exact_count: bool = False
    environment: str = ""
    action: str = ""
    balance_night: bool = True
    vehicle_color: str = ""
    direction: str = ""
    motion: str = ""

    @property
    def mode(self) -> str:
        return "depth" if self.depth_scale > 0 else "t2v"


_PEOPLE = r"person|people|woman|women|man|men|friends?|pedestrians?|cyclists?|hikers?|walkers?|runners?"
_CARS = r"cars?|taxis?|cabs?"
_NUMBERS = {"one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def subject_request(text: str) -> tuple[str, int, bool]:
    """Bind a number to its noun, without carrying counts across verbs or subjects."""
    modifiers = r"parked|moving|walking|young|adult|red|blue|black|green|white|yellow|silver|small|large"
    match = re.search(
        rf"\b({'|'.join(_NUMBERS)}|[1-6])(?:\s+(?:{modifiers})){{0,3}}\s+({_PEOPLE}|{_CARS})\b", text
    )
    if match:
        count = int(match[1]) if match[1].isdigit() else _NUMBERS[match[1]]
        category = "person" if re.fullmatch(_PEOPLE, match[2]) else "car"
        minimum = bool(re.search(r"\bat least\s+$", text[:match.start()]))
        return category, count, not minimum
    for category, pattern in (("person", _PEOPLE), ("car", _CARS)):
        if re.search(rf"\b(?:{pattern})\b", text):
            return category, 1, False
    return "", 1, False


def plan_scene(
    prompt: str, spec: Any, *, palette_words: bool = False,
    motion_control: bool = True, vehicle_control: bool = True,
) -> RenderPlan:
    """Keep the user's description first. Add compatible staging and lighting cues."""
    text = prompt.strip().rstrip(".")
    # Only move standalone exclusion clauses. Preserve embedded qualifiers such
    # as "a woman without a hat" and never drop the whole user description.
    exclude = re.compile(r"^(?:no|without|avoid|do not include)\s+(.+)$", re.I)
    clauses = re.split(r"[,;]\s*", text)
    negatives = [m[1] for c in clauses if (m := exclude.match(c))]
    keep = [c for c in clauses if not exclude.match(c)]
    text = ", ".join(keep) or text
    positive = re.sub(r"\b(?:no|without|avoid|not)\s+[^,.;]+", "", text.lower())

    def excluded(pattern: str) -> bool:
        return bool(re.search(r"\b(?:" + pattern + r")\b", " ".join(negatives), re.I))

    def has(pattern: str) -> bool:
        return bool(re.search(r"\b(?:" + pattern + r")\b", positive))

    night = has(r"night(?:time)?|midnight|after dark|nocturnal")
    storm = has(r"storm(?:y|s)?|thunderstorms?|thunderclouds?|lightning")
    rainy = has(r"rain(?:y|ing)?|downpour")
    water = has(r"underwater|submerged|coral reef")
    aerial = has(r"aerial|overhead|bird.s.eye|drone")
    street = has(r"streets?|avenues?|alley(?:way)?s?|boulevards?|roads?")
    urban = street and not has(r"rural|country|desert|mountain|forest|woodland|highway")
    woods = has(r"forest|woods|woodland")
    close = has(r"close[ -]?up|macro|portrait|extreme close")
    wide = has(r"wide(?: angle)? shot|establishing shot|panorama|wide view")
    shot = str(getattr(spec, "shot_type", "") or "")
    close = close or (shot == "close" and not (wide or aerial))
    walking = has(r"walks?|walking|hiking|hikes?")
    running = has(r"trots?|trotting|runs?|running|galloping|sprinting") and not has(r"running water|running engine")
    surf = has(r"waves?|surf") and has(r"rocks?|shore|cliff")
    wildlife = running and has(r"fox|wolf|dog|cat|horse|deer|animal|wildlife")
    camera = str(getattr(spec, "camera_motion", "") or "")
    light = str(getattr(spec, "lighting_preset", "") or "")
    dark = has(r"silhouette[s]?|low[ -]key|noir|dark room|near darkness|underexposed")
    parts = [text]
    crossing = has(r"cross|crosses|crossing") and street
    subject, count, exact = subject_request(positive)
    environment, action = intent(positive, subject)
    direction = ""
    if action in ("walk", "cross"):
        for clause in re.split("[,.;]", positive):
            # Don't assign the camera's direction to the subject.
            clause = re.split(r"\b(?:camera|pan|pans|panning|tracking shot)\b", clause)[0]
            match = re.search(r"\b(left|right)[ -]+to[ -]+(right|left)\b", clause)
            if match and match[1] != match[2]:
                direction = match[2]
                break
    moving_camera = has(r"tracking|pans?|panning|follows?|zoom|dolly|handheld|crane|push.in|pull.back|tilt")
    balance_night = not has(
        "blue|violet|indigo|purple|cyan|neon|monochrome|tinted|amber|sepia|sodium|golden"
    )
    paint = (
        re.search(r"\b(red|green|blue|yellow) (?:cars?|taxis?|cabs?)\b", positive)
        if subject == "car"
        else None
    )
    if environment == "diner" and has("outside|exterior") and not excluded("windows?|entrance"):
        parts.insert(0, SETTINGS["diner"][2])
    if action == "cross" and not (close or aerial or moving_camera):
        camera = "static"
        parts.append("fixed roadside tripod, buildings remain still as the subject passes across the shot")
    if direction:
        parts.append(f"continuous travel toward the {direction} past fixed landmarks")
    if action == "walk_away" and not close:
        parts.append("the same figure remains visible, gradually smaller with each step")
    if action == "stand" and has("waiting") and not has("walking"):
        parts.append("the same people remain in place with small natural gestures")
    people, car = subject == "person", subject == "car"
    if exact:
        noun = subject if count == 1 else ("people" if people else "cars")
        parts.append(f"exactly {count} {noun} clearly visible throughout the shot")
        if count == 3 and has("side by side|in a row"):
            parts.append(f"one {subject} on the left, one in the center and one on the right, "
                         "clear gaps between all three")
        elif count > 1:
            parts.append("distinct outlines with space between them, sharing the foreground")
        negatives.append("extra people" if people else "extra cars")
    if crossing and (people or car) and not (aerial or close):
        if not has(r"front view|rear view|from behind|pov|first.person"):
            parts.append("side view across the road, visible lateral movement past roadside landmarks")
        if people:
            parts.append("pedestrians step off the curb and walk across the road in the foreground")
        negatives.append("empty road")
    if has(r"walks? away|walking away") and not close:
        parts.append("rear view, walking into the distance, continuous steps")
    if has("lantern") and people and not (night or dark) and not excluded("light|glow"):
        parts.append("warm lantern light reveals the walker and the ground around their feet")
    if has("bicycle bell") and not has("detached|loose|unmounted") and not excluded("handlebars?"):
        parts.append("bell attached to the bicycle handlebar beside the grip")
    if has("waterfall"):
        parts.append("flowing water falls into a pool, fine spray and ripples")
        negatives.extend(["horizontal stripes", "scan lines", "grid pattern"])

    if not (aerial or wide or has(r"close[ -]?up|macro|portrait|medium shot|pov|first.person")):
        if urban and not crossing and not close and shot in ("medium", "wide", "") and not excluded("buildings?|facades?"):
            parts.append("street-level wide view, varied building facades and realistic street detail")
        elif wildlife and not close and shot in ("medium", ""):
            parts.append("wildlife footage, side view, the entire animal and its moving legs visible")
        elif (walking or running) and not close and shot in ("medium", ""):
            parts.append("full body in frame, clear foot contact with the ground")
        elif shot in _SHOT:
            parts.append(_SHOT[shot])
    if has(r"static|locked.off|fixed camera|tripod") or excluded("camera movement|camera motion"):
        camera = "static"
    elif moving_camera:
        camera = "pan" if has(r"pans?|panning") else "explicit"
    elif aerial and not has("overhead"):
        parts.append("smooth continuous flight with the landscape in view")
        camera = "aerial"
    elif camera in _CAMERA and not has(r"camera") and not excluded(camera):
        parts.append(_CAMERA[camera])

    if has(r"pour(?:s|ing|ed)?") and has(r"cup|mug|glass"):
        parts.append("the liquid stream meets the surface inside the visible rim, forming ripples")
    if surf and has(r"rocks?"):
        parts.append("dark textured rocks fill the foreground, white sea foam splashes over them")
    if water and has(r"fish"):
        parts.append("colorful fish swimming in clear blue water")
        if has(r"reef|coral"):
            parts.append("branching corals in the foreground, detailed reef across the seabed")
        negatives.extend(["horizontal stripes", "scan lines"])
    if rainy and street:
        parts.append("falling rain, light reflecting on wet pavement")
    if storm:
        parts.append("wind-driven clouds" if excluded("rain") else
                     "wind-driven clouds and sheets of rain in the distance")
    if dark:
        exposure = "low-key"
    elif night:
        exposure = "night"
        if woods and not excluded("light|moonlight|moon|glow") and not has("moonless|pitch black"):
            # Establish ambient light before a bright point source such as a lantern.
            # A tone curve cannot recover a forest rendered as solid black.
            parts.insert(0, "Moonlit forest at night, silver light falling across the tree trunks "
                         "and the forest floor, visible bark and foliage in the shadows")
            if people and has("lantern"):
                parts.append("a small handheld lantern softly lights the clothing of the walker")
            negatives.extend(["black background", "silhouette", "blinding glare"])
        elif has("lantern") and people and not excluded("light|glow"):
            parts.append("warm lantern glow on clothing and the ground, soft cool night light "
                         "reveals surrounding details")
            if walking and wide:
                parts.append("walker prominent in the middle distance")
        elif urban and not excluded("lamps?|buildings?|storefronts?"):
            parts.append("street lamps softly light the foreground and pavement, dark night sky")
        else:
            parts.append("night, softly illuminated foreground with visible shadow textures")
        if balance_night:
            parts.append("natural white balance, neutral shadows and subtle warm highlights")
            negatives.extend(["blue color cast", "purple tint"])
        if car and has("parked") and not close:
            parts.append("complete stationary vehicles in separate parking spaces, illuminated surroundings")
        if subject:
            parts.append("gentle side lighting on the subject, distinct from the dark background")
        negatives.extend(["crushed shadows", "black frame", "isolated lights on black"])
    elif water:
        exposure = "underwater"
        parts.append("soft filtered daylight underwater, clear visibility")
    elif storm or has("overcast"):
        exposure = "overcast"
        parts.append("diffuse light beneath heavy gray clouds")
    else:
        exposure = "natural"
        if not has(r"sunrise|sunset|dawn|dusk|morning|evening|golden hour|daylight|moonlight|candlelight"):
            if light in _LIGHTING and not excluded(re.escape(light.replace("_", " "))):
                parts.append(_LIGHTING[light])
    motion = ""
    if motion_control and not (
        close or aerial or has(r"macro|first.person|pov|handheld|zoom|tilt|front view|rear view|from behind")
    ):
        motion, staging = choreography(positive, camera, action, direction, count)
        if motion:
            parts.insert(1, staging)
            parts.append("single continuous shot, consistent appearance and proportions throughout")
            negatives.extend(["jump cuts", "teleportation", "changing identity"])
    if palette_words:
        parts.append(palette_phrase(getattr(spec, "palette_colors", None)))
    if (water or wildlife or surf) and not dark:
        parts.append(PHOTOREAL_SUFFIX)
    else:
        parts.append("photorealistic footage, natural textures, continuous motion, balanced exposure"
                     if not dark else "photorealistic footage, natural textures, continuous motion")

    # The procedural guide only models street perspective and forest trunks well.
    # Avoid silhouette masks, which can replace moving subjects with rigid shapes.
    scale, reason = 0.0, "no reliable structural prior"
    if (
        vehicle_control and motion == "cross" and subject == "car" and count == 1
        and environment == "street" and has("taxi|cab")
        and not has(r"alley|turns?|turning|taxis|cabs|van|minivan|suv|truck|water taxi")
    ):
        scale, reason = 0.45, "lateral vehicle path"
    elif (
        close
        or aerial
        or water
        or running
        or crossing
        or motion
        or camera in ("explicit", "pan")
        or has(
            r"indoors?|kitchen|interior|snow\w*|waterfalls?|rivers?|lakes?|streams?|waves?|traffic|trams?"
        )
    ):
        reason = "preserve subject framing or requested camera move"
    elif urban and has(r"alley(?:way)?s?") and not excluded("buildings?|facades?"):
        scale, reason = 0.30, "confined alley"
    elif woods and not street and (walking or has(r"paths?|trails?|footpaths?")):
        scale, reason = 0.25, "forest path"
    # Normalize synonyms for the narrower structure renderer. Keep movement
    # cues, but prevent negative clauses from steering the background or pan.
    structure = re.sub(r"\b(?:avenues?|boulevards?)\b", "street", positive)
    structure = re.sub(r"\bwoodland\b", "forest", structure)
    return RenderPlan(
        ", ".join(p for p in parts if p),
        exposure,
        scale,
        reason,
        camera,
        ", ".join(negatives),
        structure,
        subject,
        count,
        exact,
        environment,
        action,
        balance_night,
        paint[1] if paint else "",
        direction,
        motion,
    )


def grade_scene(frames: np.ndarray, reference: np.ndarray, exposure: str,
                *, fidelity: float = 0.0, strength: float | None = None, balance_night: bool = True) -> np.ndarray:
    """One tone curve per clip. Protect neutrals and soften broad, bright areas."""
    f = float(np.clip(fidelity, 0, 1))
    if strength is not None and strength <= 0:
        return np.asarray(frames)
    if f == 1:
        return color_match(frames, reference, strength=strength, fidelity=f)
    # Estimate from identical spatial strides in every frame. Only process a frame
    # at a time at native resolution, including on long clips.
    def sample(video):
        return _srgb_to_lab(video[:, ::4, ::4]).reshape(-1, 3)

    src, ref = sample(frames), sample(reference)
    median = float(np.median(src[:, 0]))
    target = {"night": 32, "underwater": 43, "overcast": 42, "natural": 46}.get(exposure, median)
    lift = float(np.clip(target - median, -7, 15)) if exposure != "low-key" else 0.
    # A few specular glints are fine. If bright areas fill much of the image
    # (snow, sky, surf), gently compress the top of the curve for the whole shot.
    bright_fraction = float(np.mean(src[:, 0] > 96))
    shoulder = 6 * float(np.clip((bright_fraction - .005) / .05, 0., 1.))
    amount = .6 if strength is None else float(np.clip(strength, 0, 1))
    gain = min(1., amount / .6)
    # Estimate once for the entire shot. Boost recoverable low tones, without
    # adding a gray pedestal to true black or changing illuminated highlights.
    night_boost = float(np.clip((24 - median) / 18, 0, 1)) if exposure == "night" else 0.
    # Bounded chroma shift prevents a neutral scene taking on a large synthetic cast.
    shift = np.clip(ref[:, 1:].mean(0) - src[:, 1:].mean(0), -10, 10)
    cast = 0.
    if exposure == "night" and balance_night:
        # Correct only colors aligned with a persistent midtone cast.
        mid = src[(src[:,0]>6) & (src[:,0]<75)]
        if len(mid) > len(src)*.05:
            bias = np.median(mid[:,1:],axis=0)
            magnitude = float(np.linalg.norm(bias))
            cast = gain * float(np.clip((magnitude-5)/28, 0, .60))
            direction = bias / max(magnitude,1.)
        shift *= .35
    full = color_match(frames, reference, strength=strength, fidelity=1) if f else None
    out = np.empty_like(frames)
    for i, frame in enumerate(frames):
        lab = _srgb_to_lab(frame)
        luma = lab[..., 0] / 100
        weight = 4 * luma * (1 - luma)
        # Taper the lift before the shoulder. Keep the tone map monotone even
        # for a dark foreground against a white sky.
        highlights = np.clip((luma - .72) / .28, 0., 1.)
        shadow = 0.
        if night_boost:
            shadow = night_boost * 150 * luma * np.maximum(1 - luma / .60, 0)**3
        lab[..., 0] += gain * (lift * weight * (1 - luma) + shadow - shoulder * highlights**2)
        chroma = lab[..., 1:]
        chroma += amount * weight[..., None] * shift
        if cast:
            aligned = np.clip((chroma @ direction) / 12, 0, 1)
            protection = np.clip((.85-luma)/.4,0,1)
            chroma *= (1 - cast*aligned*protection)[...,None]
        # Soft compression only above substantial chroma. Preserve neutral surfaces.
        c = np.linalg.norm(chroma, axis=-1)
        excess = np.maximum(c - 46, 0)
        chroma *= (1 - amount * excess / (c + 1))[..., None]
        corrected = _lab_to_srgb(lab)
        if full is not None:
            # Blend toward the legacy full-fidelity transform with clip-wide stats.
            corrected = np.rint((1-f)*corrected + f*full[i]).astype(np.uint8)
        out[i] = corrected
    return out
