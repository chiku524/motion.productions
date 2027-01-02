"""Analytic studio geometry in linear light. Screen coordinates use the shared shot clock."""
from __future__ import annotations

from functools import lru_cache
import re

import numpy as np

from ..creation.scene_graph import sample_layer_at

# Orthographic camera pitched down 14 degrees from horizontal.
SIN = .2419219
COS = .9702957
# Each row is one local box axis in camera space, shared by both ray passes.
_C, _S = np.cos(.31), np.sin(.31)
_BOX_AXES = np.array([[_C, SIN*_S, -COS*_S], [0, COS, SIN], [_S, -SIN*_C, COS*_C]], np.float32)
_MATERIAL = re.compile(r"\b(matte|glossy|polished|metallic|metal|mirror|satin|ceramic|rubber)\b", re.I)
_LIGHT = re.compile(r"\b(?:(?:warm|cool|soft|hard) ){0,2}light(?:ing)? from (?:the )?(left|right)\b", re.I)
_ROUGHNESS = re.compile(r"\broughness\s*(?:=|of)?\s*(0(?:\.\d+)?|1(?:\.0+)?)(?!\d|\.\d)", re.I)
_FINISH = {"glossy": .16, "polished": .10, "metal": .22, "metallic": .22,
           "matte": .82, "rubber": .68, "satin": .44, "ceramic": .29, "mirror": .06}
_METALS = {"metallic", "metal", "mirror"}


def geometry_prompt(prompt, colors=()):
    # Keep the full label for registry binding even when it includes an
    # appearance word. Only strip controls from the surrounding text.
    controls = (_LIGHT, _MATERIAL, _ROUGHNESS)
    colors = [label for label in colors if any(pattern.search(label) for pattern in controls)]
    if colors:
        labels = "|".join(map(re.escape, sorted(colors, key=len, reverse=True)))
        pieces = re.split(r"(?<!\w)(" + labels + r")(?!\w)", prompt, flags=re.I)
        if len(pieces) > 1:
            return " ".join(part if i % 2 else geometry_prompt(part)
                            for i, part in enumerate(pieces) if part.strip()).strip()
    for pattern in controls:
        prompt = pattern.sub(" ", prompt)
    prompt = re.sub(r"\b(?:rolls?|slides?|moves?|travels?)\s+(?=(?:to |from )?(?:the )?(?:left|right)\b)",
                    "", prompt, flags=re.I)
    return " ".join(prompt.split())


def prepare(plan):
    """Choose this backend only when all foreground geometry is representable."""
    spec = plan.spec
    layers = spec.scene_layers or []
    if spec.instance.get("ocean_view") and not layers:
        spec.instance["studio"] = {"backend": "analytic-studio.v1", "ocean": True, "surfaces": {}}
        return True
    if spec.setting and spec.setting not in ("rain", "snow", "space") and not spec.instance.get("ocean_view"):
        return False
    if spec.creation_mode != "blended" or spec.text_overlay:
        return False
    if not layers:
        if spec.setting != "space" or spec.camera_motion == "tracking":
            return False
    elif not re.search(r"\b(ball|sphere|circle|cube|box|block|square)\b", plan.prompt, re.I):
        return False
    space_pan = spec.setting == "space" and spec.camera_motion == "pan" and spec.instance.get("directed_pan")
    if spec.camera_motion not in ("static", "tracking") and not space_pan:
        return False
    if len(layers) == 1 and layers[0]["kind"] == "composed" and re.search(
            r"\b(?:cube|block|box|square)\b", plan.prompt, re.I):
        layers[0]["kind"] = "rect"
    if any(layer["kind"] not in ("circle", "rect") for layer in layers):
        return False
    # Registry labels can contain light and material words.
    lighting_text = plan.prompt
    for binding in plan.bindings:
        if binding.get("domain") in ("color", "sound") and binding.get("span"):
            start, end = binding["span"]
            lighting_text = lighting_text[:start] + " "*(end-start) + lighting_text[end:]
    material = _MATERIAL.search(lighting_text)
    finish = material[0].lower() if material else "ceramic"
    roughness = _FINISH[finish]
    override = _ROUGHNESS.search(lighting_text)
    light = _LIGHT.search(lighting_text)
    softness = re.search(r"\b(hard|soft) (?:(?:warm|cool) )?light(?:ing)?\b", lighting_text, re.I)
    temperature = (re.search(r"\b(warm|cool) light(?:ing)?\b", lighting_text, re.I)
                   or re.search(r"\b(warm|cool)\b", lighting_text, re.I))
    bind = spec.instance.get("photoreal_bind", {})
    recipe = {
        "backend": "analytic-studio.v1", "material": finish,
        "roughness": float(override[1]) if override else roughness,
        "metalness": .94 if finish in _METALS else .02,
        "keySide": light[1].lower() if light else "left",
        "lighting": bind.get("lighting") or spec.lighting_preset,
        "warmth": (1 if temperature[1].lower() == "warm" else -1) if temperature else 0,
        "lightSize": .15 if softness and softness[1].lower() == "hard" else .54,
    }
    if spec.instance.get("ocean_view"):
        recipe["ocean"] = True
    elif spec.setting == "space":
        recipe["starfield"] = True
    elif spec.setting:
        recipe["weather"] = spec.setting
    spec.instance["studio"] = recipe
    recipe["surfaces"] = {}
    actions = spec.instance.get("actions") or []
    if (softness and len(layers) == 2 and len(actions) == 1 and actions[0]["verb"] == "orbit"
            and not re.search(r"\bmirror\b", lighting_text, re.I)):
        # Leave room below the orbit for the cast shadow and clear floor.
        # At 16:9 the strip extends 2.1 projected radii from the center.
        reach = actions[0].get("radius", .27)
        projection = float(np.abs(_BOX_AXES[:, 1]).sum()) if any(layer["kind"] == "rect" for layer in layers) else 1.
        limit = min(.058, (.49 - reach) * 9/16 / 2.1) / projection
        for layer in layers:
            layer["width_radius"] = min(layer["width_radius"], limit)
    for binding in plan.bindings:
        if binding["domain"] == "geometry" and binding["key"] == "width":
            # Project all three local half-axes onto the screen's x axis.
            # A rotated cube spans more pixels than its unrotated edge.
            extent = float(np.abs(_BOX_AXES[:, 0]).sum())
            box = next(layer for layer in layers if layer["kind"] == "rect")
            box["width_radius"] = binding["fraction"]/(2*extent)
        if binding["domain"] != "color" or not binding.get("span"):
            continue
        prefix = plan.prompt[:binding["span"][0]].rstrip()
        local = next((m for m in _MATERIAL.finditer(prefix) if m.end() == len(prefix)), None)
        if local:
            name = local[0].lower()
            recipe["surfaces"][binding["target"]] = {
                "material": name, "metalness": .94 if name in _METALS else .02,
                "roughness": float(override[1]) if override else _FINISH[name],
            }
    if len(layers) > 1 and recipe["surfaces"]:
        recipe.update(material="ceramic", metalness=.02, roughness=float(override[1]) if override else .29)
    recipe["reflectors"] = [
        layer["id"] for layer in layers if len(layers) > 1
        and recipe["surfaces"].get(layer["id"], recipe)["roughness"] < .28
    ]
    for key, match in (("roughness", override), ("material", material), ("keySide", light),
                       ("warmth", temperature), ("lightSize", softness)):
        if match and (key != "material" or not recipe["surfaces"]):
            plan.bindings.append(dict(domain="appearance", key=key, value=recipe[key],
                                      source="instruction", span=list(match.span()), locked=True))
    for target, surface in recipe["surfaces"].items():
        plan.bindings.append(dict(domain="appearance", key="material", target=target,
                                  value=surface["material"], source="instruction", locked=True))
    return True


@lru_cache(maxsize=2)
def _floor(width, height, side, warmth, lighting, seed):
    """Stable fine grain in a matte studio sweep. No independent per-frame noise."""
    y, x = np.mgrid[:height, :width].astype(np.float32)
    y, x = y / height, x / width
    key = np.exp(-((x - (.5 + side * .33))**2 * 2.8 + (y - .43)**2 * 3.9))
    vignette = (x - .5)**2 + .7 * (y - .5)**2
    gradient = .13 + .24 * key + .14 * y - .18 * vignette
    if lighting in ("noir", "moody"):
        gradient *= .33
    rng = np.random.default_rng(int(seed) % (2**32))
    grain = rng.standard_normal((height, width), dtype=np.float32)
    gradient += grain * (.001 + .003 * y)
    tint = np.array([.91 + .12 * warmth, .95, 1.04 - .15 * warmth], np.float32)
    return np.maximum(.006, gradient[..., None] * tint)


def _shadow(frame, x, y, radius, lift, color, side, softness):
    h, w = frame.shape[:2]
    left, right = max(0, int(x-5*radius)), min(w, int(x+5*radius)+1)
    top, bottom = max(0, int(y-2*radius)), min(h, int(y+4*radius)+1)
    if left >= right or top >= bottom:
        return
    yy, xx = np.ogrid[top:bottom, left:right]
    dx, dy = (xx.astype(np.float32)-x)/radius, (yy.astype(np.float32)-y)/radius
    gap = max(0., lift / radius)
    spread = 1 + gap * softness
    contact = np.exp(-2.6 * (dx*dx + (dy / .21)**2) - 4 * gap)
    offset = side * .76 * (1 + gap)
    cast = np.exp(-((dx + offset)**2 + ((dy + .1 * (1 + gap)) / (.19 + softness * .43))**2)
                  / spread**2) / spread
    area = frame[top:bottom, left:right]
    area *= (1 - .56 * cast - .75 * contact).clip(.045, 1)[..., None]
    # Diffuse color bleed and a blurred floor reflection, attenuated by separation.
    reflection = np.exp(-1.6 * dx**2 - (dy - .64)**2 * .91 - 1.7 * gap)
    area += (.13 * reflection[..., None]) * (color - area)


def _geometry(u, v, kind, radius):
    """Intersect parallel view rays with a unit sphere or a rotated unit box."""
    if kind == "circle":
        rr = u*u + v*v
        z = np.sqrt(np.maximum(0., 1 - rr))
        alpha = np.clip((1 - np.sqrt(rr)) * radius + .5, 0., 1.)
        return u + np.zeros_like(z), v + np.zeros_like(z), z, alpha, z
    near, far = [], []
    for ax, ay, az in _BOX_AXES:
        center = -(u * ax + v * ay) / az
        near.append(center - 1 / abs(az))
        far.append(center + 1 / abs(az))
    depth = np.minimum.reduce(far)
    alpha = np.clip((depth - np.maximum.reduce(near)) * radius * .23 + .5, 0., 1.)
    # Vary the normal over the bevel where the two nearest faces meet.
    weights = np.exp(-np.minimum((np.array(far) - depth) * 12, 60))
    weights /= np.maximum(1e-6, np.sqrt((weights**2).sum(0)))
    normals = np.einsum("ijk,il->jkl", weights, _BOX_AXES * np.sign(_BOX_AXES[:, 2:]))
    return normals[..., 0], normals[..., 1], normals[..., 2], alpha, depth


def _box_hit(offset, ray, radius):
    """Intersect rays with three rotated slabs. Offset points from ray origin to box center."""
    near = np.full_like(ray[0], -np.inf)
    far = np.full_like(ray[0], np.inf)
    face = np.zeros_like(near, dtype=np.int8)
    for i, axis in enumerate(_BOX_AXES, 1):
        center = sum(a * b for a, b in zip(axis, offset))
        direction = sum(a * b for a, b in zip(axis, ray))
        parallel = np.abs(direction) < 1e-6
        divisor = np.where(parallel, 1., direction)
        sign = np.sign(divisor)
        entry = np.where(parallel, -np.inf, (center - sign * radius) / divisor)
        exit_at = np.where(parallel, np.where(np.abs(center) <= radius, np.inf, -np.inf),
                           (center + sign * radius) / divisor)
        # The last entry plane determines the outward normal at the hit.
        face = np.where(entry > near, -i * sign, face)
        near = np.maximum(near, entry)
        far = np.minimum(far, exit_at)
    return near, far, face.astype(np.int8)


def _reflected_objects(origin, ray, neighbors, light, key, rough, environment):
    """Trace one specular bounce in camera space, in units of the source radius."""
    px, py, pz = np.broadcast_arrays(*origin)
    rx, ry, rz = ray
    nearest = np.full_like(pz, np.inf)
    radiance = np.repeat(environment[..., None], 3, axis=-1)
    for kind, x, y, z, radius, albedo, opacity in neighbors:
        dx, dy, dz = x - px, y - py, z - pz
        if kind == "rect":
            distance, far, face = _box_hit((dx, dy, dz), ray, radius)
            valid = far > distance
        else:
            along = dx * rx + dy * ry + dz * rz
            discriminant = radius**2 - (dx*dx + dy*dy + dz*dz - along*along)
            distance = along - np.sqrt(np.maximum(0., discriminant))
            valid = discriminant > 0
        hit = valid & (distance > 1e-4) & (distance < nearest)
        if not hit.any():
            continue
        t = distance[hit]
        nearest[hit] = t
        if kind == "rect":
            faces = face[hit]
            hx, hy, hz = (_BOX_AXES[np.abs(faces)-1] * np.sign(faces)[:, None]).T
            chord = ((far[hit] - t) / (2 * radius))**2
        else:
            hx = (t * rx[hit] - dx[hit]) / radius
            hy = (t * ry[hit] - dy[hit]) / radius
            hz = (t * rz[hit] - dz[hit]) / radius
            chord = discriminant[hit] / radius**2
        direct = np.maximum(0., hx * light[0] + hy * light[1] + hz * light[2])
        reflected = (.22 + .12 * hy + .77 * direct)[:, None] * albedo * key
        # Attenuate distant reflections and soften grazing hits as roughness increases.
        cone = rough**2 * t / radius
        weight = opacity * np.clip(chord / (.06 + cone), 0, 1) / (1 + 5 * cone)
        sky = environment[hit, None]
        radiance[hit] = sky + (reflected - sky) * weight[:, None]
    return radiance


def _box_strip(origin, rx, ry, rz, rough):
    """Reflect a nearby rectangular softbox in object-relative studio coordinates."""
    u, v, depth = origin
    # Unlike an infinitely distant environment, a finite emitter subtends
    # different angles along a planar face even with parallel camera rays.
    distance = (3 - depth) / np.maximum(rz, .01)
    x = u + distance*rx - 1.94
    y = v + distance*ry + 1.46
    blur = .04 + distance * rough**2
    across = np.clip(.5 + (.19 - abs(x-.16*y)) / blur, 0, 1)
    along = np.clip(.5 + (.78 - abs(y)) / blur, 0, 1)
    return (rz > 0) * across * along * (1-rough)**6 * 8.5


def _shade(nx, ny, nz, color, recipe, side, warmth, phase, neighbors, origin, *, box=False):
    """GGX key light, broad sky and ground fill, and reflected area lights."""
    rough = max(.06, recipe["roughness"])
    metal = recipe["metalness"]
    soft = recipe["lightSize"]
    light = np.array([side * .68, .88, .61], np.float32)
    light /= np.linalg.norm(light)
    half = light + np.array([0., 0., 1.], np.float32)
    half /= np.linalg.norm(half)
    nl = np.maximum(0., nx * light[0] + ny * light[1] + nz * light[2])
    nh = np.clip(nx * half[0] + ny * half[1] + nz * half[2], 0., 1.)
    nv = np.maximum(nz, .001)
    f0 = .04 * (1 - metal) + metal * color
    alpha2 = max(.001, rough**4 + .035 * soft**2)
    distribution = alpha2 / (np.pi * (nh*nh * (alpha2 - 1) + 1)**2)
    k = (rough+1)**2 / 8
    visibility = .25 / ((nv * (1-k) + k) * (nl * (1-k) + k))
    key = np.array([1 + .18*warmth, .98, 1 - .23*warmth], np.float32)
    diffuse = (.19 + .18 * ny + .77 * nl + .12 * np.maximum(0., -side * nx))
    diffuse *= np.clip(1 + .54 * np.minimum(ny + .38, 0.), .45, 1.)
    if recipe.get("ocean"):
        # Daylight reflected from the water fills the lower hemisphere.
        diffuse += .09 * np.maximum(0., -ny)
    result = diffuse[..., None] * color * (1-metal) * key
    result += (nl * distribution * visibility)[..., None] * f0 * key * 1.45
    # Reflected studio panels. Rougher surfaces broaden the highlights.
    rx, ry, rz = 2 * nx * nz, 2 * ny * nz, 2 * nz * nz - 1
    blur = .025 + rough**2 * .48
    panel = np.clip(.5 + (.23 - np.abs(rx - side*.63)) / blur, 0., 1.) * np.clip(
        .5 + (.33 - np.abs(ry - .51)) / blur, 0., 1.) * np.clip(rz * 5, 0., 1.)
    strip = np.exp(-((rx + side*.76)**2 / (.002 + blur**2) + (ry - .32)**2 * 3))
    env = (.045 + .31 * (ry+1) + (panel * 3.1 + strip * 1.85) * (1-rough)**2)
    if box and metal < .5:
        env += _box_strip(origin, rx, ry, rz, rough)
    fresnel = f0 + (1-f0) * (1 - nv[..., None])**5
    incoming = (_reflected_objects(origin, (rx, ry, rz), neighbors, light, key, rough, env)
                if neighbors else env[..., None])
    result += incoming * fresnel * np.clip(2.1 * (ny + 1.03), .04, 1.)[..., None]
    # Surface texture rotates with the object rather than flickering with frame time.
    grain = np.sin((nx*np.cos(phase) + ny*np.sin(phase))*241 + nz*109) * np.sin(ny*357 - nz*71)
    return result * (1 + rough * .025 * grain[..., None])


@lru_cache(maxsize=1)
def _starfield(width, height, seed, pan_x=0., pan_y=0.):
    """Convert the shared display palette to radiance before shading."""
    from ..procedural.renderer import _space_background

    x, y = np.meshgrid(np.linspace(0, 1, width, dtype=np.float32), np.linspace(0, 1, height, dtype=np.float32))
    sky = _space_background(x + pan_x, y + pan_y, seed, 1., pan_x, pan_y, 0.)
    return _radiance(sky)


def _radiance(background):
    # Invert the studio display transform before blending surface radiance.
    level = (background.astype(np.float32) / 255)**2.2
    return level / (1 - .42*level)


def render_studio(spec, t, width, height, seed):
    recipe = spec.instance["studio"]
    if recipe.get("ocean"):
        from ..procedural.ocean import ocean_view
        ocean = ocean_view(width, height, seed, t)
        if not spec.scene_layers:
            return ocean
    side = 1 if recipe["keySide"] == "right" else -1
    warmth = recipe["warmth"] or (1 if recipe["lighting"] == "golden_hour" else 0)
    space = recipe.get("starfield")
    pan = spec.instance.get("directed_pan") if space else None
    pan_x = pan_y = 0.
    if pan:
        from ..procedural.renderer import directed_pan_at
        pan_x, _ = directed_pan_at(pan, t)
    shift = 0
    if spec.camera_motion == "tracking":
        subject = sample_layer_at(spec.scene_layers[0], t)
        shift = .5 - subject["x"]
        if space and spec.instance.get("track_subject"):
            pan_x, pan_y = -shift, subject["y"] - .5
    if recipe.get("ocean"):
        frame = _radiance(ocean)
    elif space:
        frame = _starfield(width, height, seed, pan_x, pan_y).copy()
    else:
        frame = _floor(width, height, side, warmth, recipe["lighting"], seed).copy()
    objects = []
    for layer in sorted(spec.scene_layers or [], key=lambda item: item.get("z", 1)):
        pose = sample_layer_at(layer, t)
        if pan:
            shift = 0 if pan["screen_path"] or layer.get("screen_path") else -pan_x
        x, y = (pose["x"] + shift) * width, (pose["y"] - pan_y) * height
        radius = layer["width_radius"] * width if layer.get("width_radius") else min(width, height) * .14
        radius *= pose["scale"]
        color = np.array(layer["color"], np.float32) / 255
        color = np.maximum(.012, color ** 2.2)
        lift = max(0., layer.get("bounce_floor", .76) * height - y) if layer.get("bounce") else 0.
        objects.append((layer, x, y, radius, color, pose["opacity"]))
        if not space and not recipe.get("ocean"):
            _shadow(frame, x, y + lift + radius * COS, radius, lift, color, side, recipe["lightSize"])
    if recipe.get("weather"):
        # The weather plane lies behind the actors. Their silhouettes
        # occlude it without disturbing surface highlights.
        from ..procedural.renderer import _apply_weather_overlay
        frame = _apply_weather_overlay(frame, recipe["weather"], t, seed=seed, linear=True)
    for layer, x, y, radius, color, opacity in objects:
        extent = radius * (1.5 if layer["kind"] == "rect" else 1.) + 2
        left, right = max(0, int(x-extent)), min(width, int(x+extent)+1)
        top, bottom = max(0, int(y-extent)), min(height, int(y+extent)+1)
        if left >= right or top >= bottom:
            continue
        u = (np.arange(left, right, dtype=np.float32)[None, :] - x) / radius
        v = (y - np.arange(top, bottom, dtype=np.float32)[:, None]) / radius
        nx, ny, nz, alpha, surface_z = _geometry(u, v, layer["kind"], radius)
        phase = (x - (layer["keyframes"][0]["x"] + shift) * width) / radius
        finish = {**recipe, **recipe["surfaces"].get(layer["id"], {})}
        neighbors = []
        if layer["id"] in recipe.get("reflectors", ()):
            own_extent = radius * np.abs(_BOX_AXES[:, 2]).sum() if layer["kind"] == "rect" else radius
            for other, ox, oy, size, tint, visibility in objects:
                if other is layer or visibility <= 0 or size <= 0:
                    continue
                # The authored layer order gives relative depth. Separate adjacent
                # planes by their combined depth, including the rotated box extent.
                extent = size * np.abs(_BOX_AXES[:, 2]).sum() if other["kind"] == "rect" else size
                depth = (other.get("z", 1) - layer.get("z", 1)) * (extent + own_extent)
                neighbors.append((other["kind"], (ox-x)/radius, (y-oy)/radius, depth/radius,
                                  size/radius, tint, visibility))
        surface = _shade(nx, ny, nz, color, finish, side, warmth, phase, neighbors, (u, v, surface_z),
                         box=layer["kind"] == "rect")
        area = frame[top:bottom, left:right]
        area += (surface - area) * (opacity * alpha[..., None])
    # Compress highlights in linear light, followed by display gamma.
    return np.clip(255 * (frame / (1 + .42 * frame)) ** (1 / 2.2), 0, 255).astype(np.uint8)
