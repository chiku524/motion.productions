"""
Procedural frame renderer: spec + time → pixels. Our algorithms only — no external model.
Supports gradients, camera motion, shot types, lighting presets.
"""
import numpy as np

from ..cinematography.shot_types import get_shot_params
from ..depth.assets import get_asset_texture, texture_for_setting
from ..knowledge.color_space import lerp_palette_oklab_arrays
from ..lighting.grading import (
    apply_color_temperature,
    apply_lighting_preset,
    apply_spatial_layer_lighting,
    apply_style_look,
    get_lighting_model,
)
from .data.palettes import PALETTES
from .forms import (
    bird_mask,
    building_parts,
    cloud_mask,
    composed_mask,
    fish_eye,
    fish_mask,
    layer_form,
    rotate_into_local,
    star_mask,
    tree_parts,
    union_masks,
    vehicle_mask,
    wave_mask,
    _hash_noise,
    _soft_box,
    _soft_disk,
)
from .look import primary_subject, tracking_pan_x
from .motion import get_camera_params, get_motion_func, rhythm_modulation, steadiness_shake
from .parser import SceneSpec


def directed_pan_at(pan, seconds):
    """Return the horizontal camera position and speed in frame widths."""
    duration = max(.001, pan["duration"])
    travel = .14 if pan["side"] == "right" else -.14
    return travel * (np.clip(seconds / duration, 0, 1) - .5), travel / duration


def _apply_camera_transform(
    xx: "np.ndarray", yy: "np.ndarray", zoom: float, pan_x: float, pan_y: float, rotate: float
) -> tuple["np.ndarray", "np.ndarray"]:
    """Transform normalized coords (0-1) by zoom, pan, rotate around center."""
    cx, cy = 0.5, 0.5
    x_centered = xx - cx
    y_centered = yy - cy
    if abs(rotate) > 1e-9:
        c, s = np.cos(rotate), np.sin(rotate)
        x_rot = x_centered * c - y_centered * s
        y_rot = x_centered * s + y_centered * c
        x_centered, y_centered = x_rot, y_rot
    x_scaled = x_centered / zoom + cx + pan_x
    y_scaled = y_centered / zoom + cy + pan_y
    return x_scaled, y_scaled


def _world_to_screen(
    wx: float | np.ndarray, wy: float | np.ndarray, zoom: float, pan_x: float, pan_y: float, rotate: float
) -> tuple[float | np.ndarray, float | np.ndarray]:
    """Inverse of `_apply_camera_transform` for one or many world points."""
    x_c = (wx - 0.5 - float(pan_x)) * float(zoom)
    y_c = (wy - 0.5 - float(pan_y)) * float(zoom)
    if abs(rotate) > 1e-9:
        c, s = float(np.cos(-rotate)), float(np.sin(-rotate))
        x_c, y_c = x_c * c - y_c * s, x_c * s + y_c * c
    return x_c + 0.5, y_c + 0.5


def _gradient_value(
    xx: "np.ndarray",
    yy: "np.ndarray",
    gradient_type: str,
    motion_val: float,
    *,
    directionality: str = "none",
    smoothness: str = "smooth",
) -> "np.ndarray":
    """Compute 0-1 gradient value per pixel based on gradient type + directionality."""
    from .motion import directionality_offsets

    dx, dy = directionality_offsets(directionality, motion_val, smoothness=smoothness)
    # When directionality is set, bias axes; else keep classic motion_val shift
    mx = motion_val * 0.3 + dx
    my = motion_val * 0.3 + dy
    if directionality == "radial" or gradient_type == "radial":
        cx, cy = 0.5, 0.5
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) * 1.414
        v = (dist + mx) % 1.0
    elif directionality == "horizontal" or gradient_type == "horizontal":
        v = (xx + mx) % 1.0
    elif directionality == "vertical" or gradient_type == "vertical":
        v = (yy + my) % 1.0
    elif directionality == "diagonal" or gradient_type == "angled":
        v = (xx * 0.7 + yy * 0.7 + mx) % 1.0
    elif gradient_type == "angled":
        v = (xx * 0.7 + yy * 0.7 + motion_val * 0.3) % 1.0
    elif gradient_type == "horizontal":
        v = (xx + motion_val * 0.3) % 1.0
    elif gradient_type == "vertical":
        v = (yy + motion_val * 0.3) % 1.0
    else:
        v = (yy + my) % 1.0
    return np.clip(v, 0, 1)


def _apply_weather_overlay(
    frame: "np.ndarray",
    setting: str,
    t: float,
    *,
    seed: int = 0,
    linear: bool = False,
) -> "np.ndarray":
    """Advect precipitation in display values or in the studio's linear light."""
    s = (setting or "").strip().lower()
    if s not in ("rain", "snow"):
        return frame
    h, w = frame.shape[:2]
    out = frame.astype(np.float32)
    # The studio compresses highlights after compositing. Leave radiance
    # unclipped here so the particles share the same exposure as the subject.
    rain_light, snow_light = (1., 1.) if linear else (248., 240.)
    # Stable particle IDs — advect with time instead of reseeding every frame
    rng = np.random.default_rng(abs(int(seed)) % (2**31))
    if s == "rain":
        n = max(64, (h * w) // 900)
        xs = rng.integers(0, w, size=n)
        y0s = rng.random(n)
        speeds = 0.55 + 0.75 * rng.random(n)
        compact = h < 288
        lengths = rng.integers(9 if compact else 6, 14, size=n)
        alphas = 0.35 + 0.25 * rng.random(n)
        for i in range(n):
            x = int(xs[i])
            y0 = int(((y0s[i] + t * speeds[i]) % 1.0) * h) % h
            length = int(lengths[i])
            # One-pixel streaks often disappear after downsampling and
            # H.264 encoding on small deliveries. Keep a mix of widths.
            wide = i % 3 != 2 if compact else i % 5 == 0
            thickness = 2 if wide else 1
            y1 = min(h, y0 + length)
            alpha = float(alphas[i])
            x1 = min(w, x + thickness)
            streak = out[y0:y1, x:x1, :]
            # Keep narrow rain streaks visible against bright, overcast skies.
            streak[:] = streak * (1 - alpha) + rain_light * alpha
        yy = np.linspace(0, 1, h, dtype=np.float32)[:, None]
        wet = np.clip((yy - 0.7) / 0.3, 0, 1)
        out = out * (1.0 - 0.12 * wet[..., None])
    else:  # snow
        n = max(50, (h * w) // 700)
        xs = rng.random(n)
        y0s = rng.random(n)
        speeds = 0.12 + 0.28 * rng.random(n)
        drifts = 0.08 + 0.12 * rng.random(n)
        radii = rng.integers(1, 3, size=n)
        phases = rng.random(n) * 6.28
        for i in range(n):
            x = int((xs[i] + drifts[i] * float(np.sin(t * 0.8 + phases[i]))) * w) % w
            y = int(((y0s[i] + t * speeds[i]) % 1.0) * h) % h
            r = int(radii[i])
            y0, y1 = max(0, y - r), min(h, y + r + 1)
            x0, x1 = max(0, x - r), min(w, x + r + 1)
            out[y0:y1, x0:x1, :] = out[y0:y1, x0:x1, :] * 0.55 + snow_light * 0.45
    return out if linear else np.clip(out, 0, 255).astype(np.uint8)


def _mountain_background(xx, yy, seed):
    """Layer seeded rocky ridges, atmospheric haze and shaded foothills."""
    if xx.size > 300_000:
        out = np.empty((*xx.shape, 3), dtype=np.float32)
        rows = max(1, 300_000 // xx.shape[1])
        for start in range(0, len(xx), rows):
            block = slice(start, start+rows)
            out[block] = _mountain_background(xx[block], yy[block], seed)
        return out
    rng = np.random.default_rng([int(seed) % 2**32, 0xA1FE])
    haze = np.clip(yy * 1.75, 0, 1)[..., None]
    sky = np.array([129, 169, 197], np.float32) + haze * np.array([121, 50, -7], np.float32)
    for count, base, relief, shade in ((5, .23, .33, 87), (4, .51, .23, 57), (3, .72, .16, 28)):
        position = xx * count + rng.random()
        slot = np.floor(position).astype(np.int32)
        u = position - slot
        summit = rng.uniform(.38, .62, 64)[slot % 64]
        height = rng.uniform(.74, 1, 64)[slot % 64] * relief
        slope = np.minimum(u/summit, (1-u)/(1-summit))
        edge = base + relief - height*slope
        phase = rng.uniform(0, 2*np.pi)
        edge += .012*np.sin(26*position + phase) + .005*np.sin(78*position + phase)
        depth = yy - edge
        crease = u - summit + .13*np.sin(13*depth + phase)*depth
        folds = np.sin(62*position + 24*depth + phase) + .5*np.sin(147*position - 32*yy)
        rock = shade + 20*(crease < 0) + 6*folds + 17*np.clip(depth, 0, .5)
        for k, tint in enumerate((-9, 1, 12)):
            sky[..., k] = np.where(depth >= 0, rock + tint, sky[..., k])
    return sky


def _city_background(xx, yy, seed):
    """Project two rows of seeded towers and lit floors in world coordinates."""
    # Bound temporary arrays at high resolutions. Each strip addresses the
    # same world coordinates and replays the same architecture.
    if xx.size > 300_000:
        sky = np.empty((*xx.shape, 3), dtype=np.float32)
        rows = max(1, 300_000 // xx.shape[1])
        for start in range(0, len(xx), rows):
            block = slice(start, start+rows)
            sky[block] = _city_background(xx[block], yy[block], seed)
        return sky
    rng = np.random.default_rng([int(seed) % 2**32, 0xC17F])
    dusk = np.clip(yy * 1.85, 0, 1)[..., None]
    sky = np.array([68, 80, 117], np.float32) + dusk * np.array([171, 102, 34], np.float32)
    for count, base, shade in ((21, .26, 64), (12, .44, 24)):
        position = xx * count + rng.random()
        slot = np.floor(position).astype(np.int32)
        u = position - slot
        index = slot % 128
        width = rng.uniform(.74, .99, 128).astype(np.float32)[index]
        roof = rng.uniform(base, base+.32, 128).astype(np.float32)[index]
        face = np.abs(u-.5) < width/2
        crown = (np.abs(u-.5) < .2) & (rng.random(128)[index] < .5)
        building = face & (yy >= roof - .036 * crown)
        wall = shade + rng.uniform(-9, 9, 128).astype(np.float32)[index] - 13 * (u > .76)
        wall += 10 * np.exp(-6*np.abs(yy-roof))
        floors = (yy-roof) * (2.55 * count)
        column = u * 6
        lights = rng.random((128, 64, 6)) < .38
        lit = lights[index, np.floor(floors).astype(int) % 64, column.astype(int) % 6]
        pane = lit & (floors > 0) & (floors % 1 < .47) & (column % 1 < .5) & (np.abs(u-.5) < width/2-.065)
        for k, (tint, glow) in enumerate(zip((0, 5, 13), (239, 204, 157))):
            sky[..., k] = np.where(building, np.where(pane, glow, wall+tint), sky[..., k])
    return sky


def _space_background(xx, yy, seed, zoom, pan_x, pan_y, rotate):
    """Project a seeded field of warm and cool point sources behind the scene."""
    height, width = xx.shape
    rng = np.random.default_rng([int(seed) % (2**32), 0x57A2])
    slope, offset = rng.uniform(-.7, .7), rng.uniform(.25, .75)
    band = np.exp(-18 * (yy - offset - slope * (xx - .5))**2)
    glow = band * (1 + .28 * np.sin(14*xx + 3*np.sin(8*yy)))
    sky = np.array([3, 5, 12], dtype=np.float32) + glow[..., None] * np.array([8, 10, 17], dtype=np.float32)
    count = int(np.clip(width * height / 320, 180, 1600))
    scale = max(1., max(width, height) / 640)
    radius = int(np.ceil(3 * scale))
    wx, wy, power, warmth = rng.random((4 * count, 4)).T
    u, v = _world_to_screen(2*wx - .5, 2*wy - .5, zoom, pan_x, pan_y, rotate)
    visible = (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
    x, y = u[visible] * (width-1), v[visible] * (height-1)
    power, warmth = power[visible], warmth[visible]
    sigma = scale * (.48 + .45 * power)
    color = np.column_stack((.8 + .2*warmth, np.full_like(warmth, .94), 1 - .18*warmth))
    dy, dx = np.mgrid[-radius:radius+1, -radius:radius+1]
    # Accumulate only the small footprints, in bounded batches even for 4K.
    for start in range(0, len(x), 128):
        batch = slice(start, start+128)
        ix = np.rint(x[batch, None]).astype(int) + dx.ravel()
        iy = np.rint(y[batch, None]).astype(int) + dy.ravel()
        distance = (ix - x[batch, None])**2 + (iy - y[batch, None])**2
        light = (45 + 215 * power[batch, None]**2) * np.exp(-distance / (2 * sigma[batch, None]**2))
        keep = (ix >= 0) & (iy >= 0) & (ix < width) & (iy < height)
        np.add.at(sky, (iy[keep], ix[keep]), (light[..., None] * color[batch, None])[keep])
    return np.minimum(sky, 255)


def _apply_setting_backdrop(
    r: "np.ndarray",
    g: "np.ndarray",
    b: "np.ndarray",
    yy: "np.ndarray",
    setting: str,
    intensity: float,
    instance: dict | None = None,
) -> tuple["np.ndarray", "np.ndarray", "np.ndarray"]:
    """
    Soft horizon / ground / sky bands for setting-themed mini-scene backgrounds.
    Per-video instance may shift the horizon line; setting tint deltas stay exact.
    """
    s = (setting or "").strip().lower()
    inst = instance if isinstance(instance, dict) else {}
    amp = 0.22 * max(0.3, min(1.0, intensity))
    horizon = float(inst.get("horizon") or 0.62)
    sky_h = max(0.18, horizon - 0.24)
    ground = np.clip((yy - horizon) / max(0.12, 1.0 - horizon), 0, 1) ** 1.4
    sky = np.clip((sky_h - yy) / max(0.12, sky_h), 0, 1) ** 1.2
    deltas: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
        "city": ((18, 8, 28), (-10, -5, 35)),
        "neon": ((25, 0, 40), (-5, 20, 45)),
        "ocean": ((-15, 10, 35), (-20, 25, 50)),
        "beach": ((40, 28, 8), (20, 35, 55)),
        "underwater": ((-30, 15, 40), (-40, 20, 55)),
        "forest": ((-10, 35, -5), (-15, 20, 10)),
        "night": ((-25, -20, -5), (-35, -25, 15)),
        "noir": ((-30, -30, -25), (-40, -35, -20)),
        "golden_hour": ((45, 22, -5), (50, 30, 5)),
        "day": ((15, 18, 5), (10, 25, 45)),
        "desert": ((50, 30, 5), (35, 40, 20)),
        "mountain": ((10, 15, 20), (5, 20, 40)),
        "space": ((-40, -35, -10), (-50, -40, 20)),
        "studio": ((8, 8, 10), (12, 12, 15)),
        "interior": ((12, 8, 5), (5, 5, 8)),
        "exterior": ((15, 20, 8), (8, 22, 40)),
        "rain": ((-20, -5, 15), (-25, 5, 25)),
        "snow": ((35, 38, 42), (20, 30, 45)),
        "street": ((15, 10, 20), (-5, 5, 30)),
        "park": ((-5, 30, -8), (5, 25, 35)),
        "moody": ((-15, -10, 5), (-25, -15, 20)),
        "abstract": ((20, -10, 35), (10, 15, 40)),
    }
    ground_d, sky_d = deltas.get(s, ((10, 10, 10), (8, 12, 20)))
    r = np.clip(r + ground * (ground_d[0] * amp) + sky * (sky_d[0] * amp), 0, 255)
    g = np.clip(g + ground * (ground_d[1] * amp) + sky * (sky_d[1] * amp), 0, 255)
    b = np.clip(b + ground * (ground_d[2] * amp) + sky * (sky_d[2] * amp), 0, 255)
    return r, g, b


def _mass_count_from_colors(n_colors: int, named_count: int = 0) -> int:
    """User fields stay 3–6 masses; larger pools (explorer windows) stay readable blobs."""
    n = max(2, int(n_colors))
    if n <= 8:
        return max(3, min(6, max(3, (n + 1) // 2)))
    if n <= 16:
        return max(6, min(12, n))
    return max(12, min(24, n))


_FIELD_METRICS = ("euclid", "diamond", "square", "stretch")
_FIELD_BLENDS = ("wave", "linear", "radial", "stripes", "split")


def _bounce_unit(v: "np.ndarray | float") -> "np.ndarray | float":
    """Reflect a coordinate into [0.05, 0.95] (triangle wave) so drifting sites stay in frame."""
    u = (np.asarray(v, dtype=np.float32) - 0.05) / 0.9
    u = np.mod(u, 2.0)
    u = np.where(u > 1.0, 2.0 - u, u)
    return 0.05 + 0.9 * u


def field_layout(seed: int, n_masses: int, named_masses: int, *, window: bool) -> dict:
    """
    Per-seed layout of a pixel field: where the masses sit, how their cells are
    shaped, how a mass blends its two colors, and how the whole field drifts.
    Pure function of ``seed`` so a clip stays reproducible while different seeds
    give genuinely different pictures (not one jittered grid).
    """
    rng = np.random.default_rng([abs(int(seed)) % (2**32), 0xF1E1D])
    n = int(n_masses)
    pts: list[np.ndarray] = []
    for _ in range(n):  # best-candidate sampling: spread out, but never a regular grid
        best, best_d = None, -1.0
        for _try in range(10):
            c = rng.uniform(0.06, 0.94, 2)
            d = min((float(np.hypot(*(c - p))) for p in pts), default=1.0)
            if d > best_d:
                best, best_d = c, d
        pts.append(best)
    sites = np.array(pts, dtype=np.float32)
    weights = rng.uniform(0.75, 1.7, n).astype(np.float32)
    for i in range(min(named_masses, n)):  # named colors stay big and near the center
        sites[i] = 0.45 * sites[i] + 0.55 * 0.5
        weights[i] = 1.85 - 0.18 * i
    metric = str(rng.choice(_FIELD_METRICS))
    blend = str(rng.choice(_FIELD_BLENDS))
    drift_angle = float(rng.uniform(0, 2 * np.pi))
    speed = float(rng.uniform(0.10, 0.32) if window else rng.uniform(0.02, 0.09))
    return {
        "sites": sites,
        "weights": weights,
        "metric": metric,
        "angle": float(rng.uniform(0, np.pi)),
        "stretch": float(rng.uniform(1.3, 2.4)),
        "blend": blend,
        "blend_angle": float(rng.uniform(0, 2 * np.pi)),
        "blend_freq": float(rng.uniform(2.5, 9.0)),
        "sharp": float(rng.uniform(1.4, 3.2)),
        "dither": float(rng.uniform(0.004, 0.035)),
        "wobble": float(rng.uniform(0.0, 0.07)),
        "wobble_freq": float(rng.uniform(1.5, 4.5)),
        "wobble_phase": float(rng.uniform(0, 2 * np.pi)),
        "vel": (speed * float(np.cos(drift_angle)), speed * float(np.sin(drift_angle))),
        "phase": rng.uniform(0.0, 1.0, n).astype(np.float32),
        "palette_order": rng.permutation(10_000),
    }


def _far_pick(colors: "np.ndarray", chosen: list[int], candidates: list[int]) -> int:
    """Candidate whose color is farthest (RGB) from everything already chosen: contrast."""
    best, best_d = candidates[0], -1.0
    for c in candidates:
        d = min(float(np.linalg.norm(colors[c] - colors[k])) for k in chosen)
        if d > best_d:
            best, best_d = c, d
    return best


def _mass_palettes(
    colors: "np.ndarray",
    n_masses: int,
    named_n: int,
    named_masses: int,
    order: "np.ndarray",
    per_mass: int,
) -> "np.ndarray":
    """(n_masses, per_mass) color indices. Few colors per mass, picked to contrast."""
    n_colors = len(colors)
    pool = [int(i) for i in order if i < max(0, n_colors - named_n)]
    pool = [named_n + i for i in pool] or list(range(n_colors))
    out = np.zeros((n_masses, per_mass), dtype=np.int64)
    for m in range(n_masses):
        if named_n >= 2 and m < named_masses:
            first = [(2 * m) % named_n, (2 * m + 1) % named_n]
        else:
            a = pool[(2 * m) % len(pool)]
            cands = [pool[(2 * m + 1 + k) % len(pool)] for k in range(min(6, len(pool)))]
            cands = [c for c in cands if c != a] or [(a + 1) % n_colors]
            first = [a, _far_pick(colors, [a], cands)]
        row = list(first)
        while len(row) < per_mass:
            cands = [pool[(2 * m + 3 + k * 2) % len(pool)] for k in range(min(8, len(pool)))]
            cands = [c for c in cands if c not in row] or [(row[-1] + 1) % n_colors]
            row.append(_far_pick(colors, row, cands))
        out[m] = row
    return out


def _render_pure_per_frame(
    xx: "np.ndarray",
    yy: "np.ndarray",
    pure_colors: list[tuple[int, int, int]],
    t: float,
    seed: int,
    intensity: float,
    motion_level: float = 1.0,
    motion_val: float | None = None,
    motion_sync: float = 1.0,
    named_count: int = 0,
    mass_count: int | None = None,
) -> tuple["np.ndarray", "np.ndarray", "np.ndarray"]:
    """
    Partition the frame into spatial masses. Each mass pairs registry colors.

    The layout (site count, positions, cell shape, how a mass blends, drift
    direction) is drawn from the seed, so no two seeds share a picture. Prompt-named
    colors occupy the largest / most central masses. Motion is the pairings
    changing over time plus the field drifting; both are guaranteed to be visible
    within one second (a floor, not just the registry's motion level). Windows
    (motion_level >= 8.5) use few contrasting colors per mass and coherent blobs
    instead of per-pixel hash grain. motion_sync (0-1): 1 = a mass rematches
    together, 0 = blob-wise flicker inside the mass. See docs/PIXEL_FIELD.md.
    """
    n_colors = len(pure_colors)
    if n_colors == 0:
        raise ValueError("pure_colors must be non-empty for pure_per_frame")
    colors = np.array(pure_colors, dtype=np.float32)[:, :3]
    R_arr, G_arr, B_arr = colors[:, 0], colors[:, 1], colors[:, 2]

    window = float(motion_level) >= 8.5
    base_masses = int(mass_count) if mass_count and mass_count > 0 else _mass_count_from_colors(
        n_colors, named_count
    )
    # Site count varies per seed (+-2), never below 3 or above 24.
    jit = int(np.random.default_rng([abs(int(seed)) % (2**32), 0x51735]).integers(-2, 3))
    n_masses = max(3, min(24, base_masses + jit))
    named_n = max(0, min(int(named_count or 0), n_colors))
    named_masses = max(1, min(n_masses, (named_n + 1) // 2)) if named_n else 1
    lay = field_layout(seed, n_masses, named_masses, window=window)

    # Motion floor: still fields breathe, windows always rematch several times a second.
    if window:
        t_amt = float(np.clip(max(0.30, float(motion_level) / 25.0), 0.0, 1.0))
    else:
        t_amt = max(0.05, (float(np.clip(motion_level, 0.0, 25.0)) / 25.0) ** 2)
    mv = 0.0 if motion_val is None else float(motion_val)
    t_shift = t * t_amt * 1.8 + mv * t_amt
    sync = float(np.clip(motion_sync, 0.0, 1.0))
    field = _hash_noise(xx, yy, seed, scale=41.0)
    amp = lay["dither"] + 0.01 * float(np.clip(intensity, 0.1, 1.0))
    wob = lay["wobble"]
    wf, wp = lay["wobble_freq"], lay["wobble_phase"]
    jx = xx + (field - 0.5) * amp + wob * np.sin(2 * np.pi * (wf * yy) + wp)
    jy = yy + (_hash_noise(xx, yy, seed + 17, scale=37.0) - 0.5) * amp + wob * np.sin(2 * np.pi * (wf * xx) + wp * 1.7)

    # The whole field drifts (a pan in field space), faster in windows.
    sx0, sy0 = lay["sites"][:, 0], lay["sites"][:, 1]
    sites_x = _bounce_unit(sx0 + lay["vel"][0] * t).astype(np.float32)
    sites_y = _bounce_unit(sy0 + lay["vel"][1] * t).astype(np.float32)
    weights = lay["weights"]

    dx = jx[None, ...] - sites_x[:, None, None]
    dy = jy[None, ...] - sites_y[:, None, None]
    ca, sa = float(np.cos(lay["angle"])), float(np.sin(lay["angle"]))
    u = dx * ca + dy * sa
    v = -dx * sa + dy * ca
    metric = lay["metric"]
    if metric == "diamond":
        d2 = (np.abs(u) + np.abs(v)) ** 2
    elif metric == "square":
        d2 = np.maximum(np.abs(u), np.abs(v)) ** 2
    elif metric == "stretch":
        s = lay["stretch"]
        d2 = (u * s) ** 2 + (v / s) ** 2
    else:
        d2 = u * u + v * v
    dist = d2 / (weights[:, None, None] ** 2 + 1e-8)
    mass_id = np.argmin(dist, axis=0)

    per_mass = 3 if n_colors >= 3 else max(2, n_colors)
    pal = _mass_palettes(colors, n_masses, named_n, named_masses, lay["palette_order"], per_mass)

    # Within-mass blend: five different spatial recipes, then sharpened for contrast.
    local_x = jx - sites_x[mass_id]
    local_y = jy - sites_y[mass_id]
    ba = lay["blend_angle"]
    proj = local_x * float(np.cos(ba)) + local_y * float(np.sin(ba))
    k = lay["blend_freq"]
    style = lay["blend"]
    if style == "linear":
        w_space = np.clip(0.5 + proj * 2.6, 0.0, 1.0)
    elif style == "radial":
        w_space = np.clip(np.sqrt(local_x ** 2 + local_y ** 2) * 3.6, 0.0, 1.0)
    elif style == "stripes":
        w_space = 0.5 + 0.5 * np.tanh(4.0 * np.sin((proj * k * 1.3 + field * 0.4) * np.pi))
    elif style == "split":
        w_space = np.clip(0.5 + proj * 9.0, 0.0, 1.0)
    else:
        w_space = 0.5 + 0.5 * np.sin((proj * k + field * 0.8) * np.pi)
    w_space = np.clip((w_space - 0.5) * lay["sharp"] + 0.5, 0.0, 1.0)

    step_rate = 4.5
    phase_px = lay["phase"][mass_id]
    # Coherent blobs (not per-pixel hash grain) carry the unsynchronized part of the motion.
    blob = _hash_noise(xx, yy, seed + 31, scale=28.0)
    shared_drift = np.floor(t_shift * step_rate + phase_px).astype(np.int64)
    blob_drift = np.floor(t_shift * step_rate + blob * 2.0).astype(np.int64)
    drift = np.floor(sync * shared_drift.astype(np.float32) + (1.0 - sync) * blob_drift.astype(np.float32)).astype(np.int64)
    breathe = 0.30 if not window else 0.18
    shared_w = breathe * np.sin(t_shift * np.pi + mass_id.astype(np.float32) * 0.7)
    blob_w = breathe * np.sin(t_shift * np.pi + blob * 6.0)
    w = np.clip(w_space + sync * shared_w + (1.0 - sync) * blob_w, 0.0, 1.0)

    slot_a = np.mod(drift, per_mass)
    slot_b = np.mod(drift + 1, per_mass)
    idx_a = pal[mass_id, slot_a]
    idx_b = pal[mass_id, slot_b]
    if n_colors > 1:
        idx_b = np.where(idx_a == idx_b, np.mod(idx_a + 1, n_colors), idx_b)
    one_minus = 1.0 - w
    r = R_arr[idx_a] * one_minus + R_arr[idx_b] * w
    g = G_arr[idx_a] * one_minus + G_arr[idx_b] * w
    b = B_arr[idx_a] * one_minus + B_arr[idx_b] * w
    n = _hash_noise(xx, yy, seed, scale=97.0)
    amp = 6 * intensity
    r = np.clip(r + (n - 0.5) * amp, 0, 255)
    g = np.clip(g + (n - 0.5) * amp, 0, 255)
    b = np.clip(b + (n - 0.5) * amp, 0, 255)
    return r, g, b

def _sample_texture_mod(
    texture: "np.ndarray | None",
    xx: "np.ndarray",
    yy: "np.ndarray",
) -> "np.ndarray | None":
    """Sample HxWx3 uint8 texture at normalized xx,yy → HxW float 0-1 luminance mod."""
    if texture is None:
        return None
    h, w = texture.shape[:2]
    xi = np.clip((xx * (w - 1)).astype(np.int32), 0, w - 1)
    yi = np.clip((yy * (h - 1)).astype(np.int32), 0, h - 1)
    tex = texture[yi, xi].astype(np.float32) / 255.0
    return 0.299 * tex[:, :, 0] + 0.587 * tex[:, :, 1] + 0.114 * tex[:, :, 2]


def _blend_shaded_layer(
    out_rgb: "np.ndarray",
    out_a: "np.ndarray",
    mask: "np.ndarray",
    color_rgb: tuple[float, float, float],
    xx: "np.ndarray",
    yy: "np.ndarray",
    cx: float,
    cy: float,
    radius: float,
    lighting_model: tuple[float, float, float, float],
    texture_mod: "np.ndarray | None",
    opacity: float,
    *,
    material: str = "default",
) -> tuple["np.ndarray", "np.ndarray"]:
    """Porter-Duff over: shade flat color with spatial lights, optional texture, onto RGBA."""
    a = np.clip(mask * opacity, 0.0, 1.0)
    if float(np.max(a)) < 0.02:
        return out_rgb, out_a
    # Material-specific surface response (Tier C)
    mat = (material or "default").lower()
    if mat == "box_face":
        # A front-facing planar surface has one normal. Spherical shading
        # was crushing the center of darker registry colors.
        key, fill, _, ambient = lighting_model
        diffuse = np.clip(.55 * ambient + .65 * key + .3 * fill, .55, 1.25)
        lit = np.asarray(color_rgb, dtype=np.float32) * float(diffuse)
    elif mat == "sphere":
        # Use the same projected axes as the silhouette. A flat radial
        # approximation leaves a dark band through the center of the ball.
        key, fill, rim, ambient = lighting_model
        nx = (xx - cx) / radius
        ny = (yy - cy) / (radius * mask.shape[1] / mask.shape[0])
        nz = np.sqrt(np.maximum(0., 1 - nx*nx - ny*ny))
        primary = np.maximum(0., -.48*nx - .6*ny + .64*nz)
        secondary = np.maximum(0., .8*nx + .35*ny + .48*nz)
        diffuse = ambient + .72*key*primary + .5*fill*secondary + .5*rim*(1 - nz)**2
        # Keep the shaded hemisphere of registry spheres visible after low-key grading.
        if ambient <= .2:
            diffuse = np.maximum(.58, diffuse)
        lit = np.asarray(color_rgb, dtype=np.float32) * diffuse[..., None]
    else:
        lit = apply_spatial_layer_lighting(color_rgb, a, xx, yy, cx, cy, radius, lighting_model)
    tex_amp = 0.22
    if mat in ("tree", "forest"):
        tex_amp = 0.38  # leafy roughness
    elif mat in ("building", "city"):
        tex_amp = 0.28
    elif mat in ("cloud", "wave"):
        tex_amp = 0.12  # soft / glossy
    elif mat == "character":
        tex_amp = 0.10
    elif mat == "fish":
        tex_amp = 0.18
    if texture_mod is not None:
        lit = lit * (1.0 - tex_amp + tex_amp * (0.45 + 1.1 * texture_mod))[..., None]
    # Extra rim for volumetric-ish props (cloud/tree canopy)
    if mat in ("cloud", "tree", "character"):
        key, _fill, rim, _amb = lighting_model
        gy, gx = np.gradient(a)
        edge = np.clip(np.sqrt(gx * gx + gy * gy) * 5.0, 0.0, 1.0)
        rim_boost = (0.35 + 0.4 * float(rim)) * edge
        lit = lit + (40.0 * float(key) * rim_boost)[..., None]
        lit = np.clip(lit, 0, 255)
    # Key-light specular lobe (glossy materials catch more)
    key, _f, _r, _amb = lighting_model
    if mat == "sphere":
        ndot = np.clip(-.265*nx - .331*ny + .906*nz, 0., 1.)
    else:
        r = max(1e-6, float(radius))
        nx = (xx - cx) / r
        ny = (yy - cy) / r
        kx, ky = -0.55, -0.72
        ndot = np.clip(-(nx * kx + ny * ky), 0.0, 1.0)
    spec_pow = {
        "cloud": 26.0, "fish": 22.0, "character": 16.0, "sphere": 36.0,
        "building": 11.0, "wave": 20.0, "tree": 5.0, "forest": 5.0,
    }.get(mat, 9.0)
    spec_amp = {
        "cloud": 58.0, "fish": 48.0, "character": 32.0,
        "building": 22.0, "wave": 40.0, "tree": 10.0, "forest": 10.0, "box_face": 0.0,
    }.get(mat, 18.0)
    specular = (ndot ** spec_pow) * float(key) * spec_amp
    lit = lit + specular[..., None]
    lit = np.clip(lit, 0, 255)
    a3 = a[..., None]
    out_rgb = out_rgb * (1.0 - a3) + lit * a3
    out_a = out_a * (1.0 - a) + a
    return out_rgb, out_a


def _contact_shadow_mask(
    xx: "np.ndarray",
    yy: "np.ndarray",
    cx: float,
    cy: float,
    radius: float,
    lighting_model: tuple[float, float, float, float],
) -> "np.ndarray":
    """
    Soft elliptical contact shadow opposite the key light (Tier C).
    Key is upper-left → shadow falls down-right, grounded under the subject.
    """
    key, _f, _r, _a = lighting_model
    k = max(0.35, float(key))
    sx = cx + 0.045 * k
    sy = cy + radius * 0.65 + 0.025 * k
    rx = max(0.04, radius * 1.15)
    ry = max(0.02, radius * 0.38)
    d = ((xx - sx) / rx) ** 2 + ((yy - sy) / ry) ** 2
    return np.clip(1.0 - d, 0.0, 1.0) ** 1.8


def _accumulate_contact_shadows(
    layers: list[dict],
    t: float,
    width: int,
    height: int,
    *,
    composition_balance: str = "balanced",
    composition_symmetry: str = "slight",
    lighting_preset: str = "neutral",
    smoothness: str = "smooth",
    shot_type: str = "medium",
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    rotate: float = 0.0,
) -> "np.ndarray":
    """HxW soft contact-shadow alpha to darken the background before layer over."""
    from ..creation.scene_graph import (
        apply_composition_symmetry_x,
        composition_balance_offset,
        sample_layer_at,
    )

    shadow = np.zeros((height, width), dtype=np.float32)
    if not layers:
        return shadow
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    xx = xx / max(1, width - 1)
    yy = yy / max(1, height - 1)
    xx, yy = _apply_camera_transform(xx, yy, zoom, pan_x, pan_y, rotate)
    dx, dy = composition_balance_offset(composition_balance, shot_type)
    lighting_model = get_lighting_model(lighting_preset)
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        kind = str(layer.get("kind") or "circle")
        if kind == "cloud":
            continue
        pose = sample_layer_at(layer, t, smoothness=smoothness)
        cx = max(0.02, min(0.98, float(pose["x"]) + dx))
        cx = apply_composition_symmetry_x(cx, composition_symmetry)
        if layer.get("screen_path"):
            cx += pan_x
        cy = max(0.02, min(0.98, float(pose["y"]) + dy))
        scale = max(0.15, float(pose["scale"]))
        opacity = max(0.0, min(1.0, float(pose["opacity"]))) * 0.85
        if opacity < 0.02:
            continue
        radius = float(layer.get("width_radius", .12)) * scale
        s = _contact_shadow_mask(xx, yy, cx, cy, radius, lighting_model)
        strength = 0.38 if kind in ("tree", "building", "character") else 0.28
        shadow = np.maximum(shadow, s * opacity * strength)
    return np.clip(shadow, 0.0, 1.0)


def _darken_with_shadows(frame: "np.ndarray", shadow_a: "np.ndarray") -> "np.ndarray":
    """Multiply-darken RGB float frame by soft contact shadows."""
    if shadow_a is None or float(np.max(shadow_a)) < 0.01:
        return frame
    factor = 1.0 - 0.55 * shadow_a
    return np.clip(frame * factor[..., None], 0, 255)


def _partition_layers_by_depth(layers: list[dict]) -> list[tuple[list[dict], float]]:
    """Group layers into back / mid / front planes with depth tags for parallax."""
    back: list[dict] = []
    mid: list[dict] = []
    front: list[dict] = []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        z = int(layer.get("z", 1))
        if z <= 0:
            back.append(layer)
        elif z >= 2:
            front.append(layer)
        else:
            mid.append(layer)
    return [(back, 0.28), (mid, 0.58), (front, 0.92)]


def _render_layers_rgba(
    layers: list[dict],
    t: float,
    width: int,
    height: int,
    *,
    composition_balance: str = "balanced",
    composition_symmetry: str = "slight",
    lighting_preset: str = "neutral",
    texture: "np.ndarray | None" = None,
    smoothness: str = "smooth",
    shot_type: str = "medium",
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    rotate: float = 0.0,
) -> tuple["np.ndarray", "np.ndarray"]:
    """
    Render stylized layers onto a transparent canvas.
    Returns (rgb float 0-255 HxWx3, alpha float 0-1 HxW).
    Contact shadows are applied separately onto the background.
    """
    from ..creation.scene_graph import (
        apply_composition_symmetry_x,
        composition_balance_offset,
        sample_layer_at,
    )

    out_rgb = np.zeros((height, width, 3), dtype=np.float32)
    out_a = np.zeros((height, width), dtype=np.float32)
    if not layers:
        return out_rgb, out_a

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    xx = xx / max(1, width - 1)
    yy = yy / max(1, height - 1)
    xx, yy = _apply_camera_transform(xx, yy, zoom, pan_x, pan_y, rotate)
    dx, dy = composition_balance_offset(composition_balance, shot_type)
    lighting_model = get_lighting_model(lighting_preset)
    texture_mod = _sample_texture_mod(texture, xx, yy)

    sorted_layers = sorted(layers, key=lambda L: int(L.get("z", 1) if isinstance(L, dict) else 1))
    for layer in sorted_layers:
        if not isinstance(layer, dict):
            continue
        pose = sample_layer_at(layer, t, smoothness=smoothness)
        kind = pose.get("kind") or layer.get("kind") or "circle"
        cx = max(0.02, min(0.98, float(pose["x"]) + dx))
        cx = apply_composition_symmetry_x(cx, composition_symmetry)
        if layer.get("screen_path"):
            cx += pan_x
        cy = max(0.02, min(0.98, float(pose["y"]) + dy))
        scale = max(0.15, float(pose["scale"]))
        opacity = max(0.0, min(1.0, float(pose["opacity"]))) * 0.85
        if opacity < 0.02:
            continue
        color = layer.get("color") or [220, 60, 60]
        cr, cg, cb = float(color[0]), float(color[1]), float(color[2])
        radius = 0.12 * scale
        edge = 0.03
        if layer.get("directed_color"):
            # Atmospheric layers already grade the subject. Preserve the authored
            # opacity so the backdrop doesn't bleed through the solid interior.
            edge = 1.25 / width
            opacity = float(pose["opacity"])
        if layer.get("width_radius"):
            edge = 1.25 / width
            radius = layer["width_radius"] * scale
            if kind == "circle":
                radius /= min(1., height / width)
            opacity = float(pose["opacity"])
        rot = float(pose.get("rot") or 0.0)
        # Character rot is gait phase, not body heading — rotating it shears the figure.
        if kind != "character" and abs(rot) > 1e-4:
            xx_l, yy_l = rotate_into_local(xx, yy, cx, cy, rot)
        else:
            xx_l, yy_l = xx, yy

        if kind == "rect":
            half = radius * 1.1
            half_x, half_y = (radius, radius * width / height) if layer.get("width_radius") else (half, half)
            mask = _soft_box(xx_l, yy_l, cx, cy, half_x, half_y, soft=edge)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material="box_face" if layer.get("width_radius") else kind,
            )
        elif kind == "arrow":
            dxv = xx_l - cx
            dyv = yy_l - cy
            # Soft body via distance to horizontal strip
            body_m = np.clip(1.0 - np.abs(dyv) / max(1e-6, radius * 0.28), 0, 1)
            body_m = body_m * ((dxv > -radius) & (dxv < radius * 0.45)).astype(np.float32)
            head_m = (
                (dxv > radius * 0.15)
                & (dxv < radius)
                & (np.abs(dyv) < (radius - dxv) * 0.95 + 0.02)
            ).astype(np.float32)
            head_soft = head_m * np.clip(1.0 - np.abs(dyv) / max(1e-6, (radius - dxv) * 0.95 + 0.02), 0, 1)
            mask = union_masks(body_m, head_soft, k=0.018)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material=kind,
            )
        elif kind == "character":
            form = layer_form(layer, kind)
            head_r = radius * float(form.get("head_scale", 0.45))
            body_r = radius * float(form.get("body_scale", 0.7))
            head_cy = cy - radius * 0.55
            body_half_w = body_r * float(form.get("body_width", 0.55))
            body_m = _soft_box(xx_l, yy_l, cx, cy + radius * 0.15, body_half_w, body_r, soft=0.03)
            head_m = _soft_disk(xx_l, yy_l, cx, head_cy, head_r, soft=0.025)
            # Walk limbs: swing from keyframe rot (phase) or time
            limb_phase = float(pose.get("rot") or 0.0) if isinstance(pose, dict) else 0.0
            if abs(limb_phase) < 1e-6:
                limb_phase = float(np.sin(t * 8.0))
            swing = float(np.sin(limb_phase * 2.5 if abs(limb_phase) > 0.05 else t * 8.0))
            leg_len = radius * float(form.get("limb_len", 0.55))
            arm_len = radius * float(form.get("arm_len", 0.42))
            hip_y = cy + radius * 0.55
            shoulder_y = cy - radius * 0.05
            # Legs (alternating)
            leg_dx = radius * float(form.get("leg_dx", 0.18))
            left_leg = _soft_box(
                xx_l, yy_l,
                cx - leg_dx + swing * radius * 0.12,
                hip_y + leg_len * 0.45,
                radius * 0.12, leg_len * 0.55, soft=0.025,
            )
            right_leg = _soft_box(
                xx_l, yy_l,
                cx + leg_dx - swing * radius * 0.12,
                hip_y + leg_len * 0.45,
                radius * 0.12, leg_len * 0.55, soft=0.025,
            )
            left_arm = _soft_box(
                xx_l, yy_l,
                cx - radius * 0.42 - swing * radius * 0.1,
                shoulder_y + arm_len * 0.35,
                radius * 0.1, arm_len * 0.5, soft=0.02,
            )
            right_arm = _soft_box(
                xx_l, yy_l,
                cx + radius * 0.42 + swing * radius * 0.1,
                shoulder_y + arm_len * 0.35,
                radius * 0.1, arm_len * 0.5, soft=0.02,
            )
            mask = union_masks(head_m, body_m, left_leg, right_leg, left_arm, right_arm, k=0.02)
            # Inter-layer soft AO under this character onto existing draw
            if float(np.max(out_a)) > 0.05:
                ao = np.clip(np.roll(mask, max(1, int(0.018 * height)), axis=0) * 0.28, 0, 1)
                out_rgb = out_rgb * (1.0 - ao * (out_a > 0.08).astype(np.float32))[..., None]
            eye_y = head_cy - head_r * 0.15
            eye_dx = head_r * 0.35
            eye_r = head_r * 0.12
            gag = str(layer.get("gag") or "none").lower()
            wink = gag == "wink" and (int(t * 8) % 8 == 3)
            expression = str(layer.get("expression") or "neutral").lower()
            # Expression-tuned eye scale
            eye_scale = 1.0
            if expression in ("excited", "happy"):
                eye_scale = 1.2
            elif expression in ("sad", "nervous"):
                eye_scale = 0.85
            elif expression == "angry":
                eye_scale = 0.95
            left_eye_r = eye_r * eye_scale * (0.25 if wink else 1.0)
            right_eye_r = eye_r * eye_scale
            if expression == "angry":
                eye_y = eye_y + head_r * 0.04
            left_eye = _soft_disk(xx_l, yy_l, cx - eye_dx, eye_y, left_eye_r, soft=0.012)
            right_eye = _soft_disk(xx_l, yy_l, cx + eye_dx, eye_y, right_eye_r, soft=0.012)
            # Brows
            brow_y = eye_y - head_r * 0.22
            brow_h = head_r * 0.06
            if expression == "angry":
                # Slanted inward
                left_brow = (
                    (np.abs((yy_l - brow_y) - 0.45 * (xx_l - (cx - eye_dx))) < brow_h)
                    & (np.abs(xx_l - (cx - eye_dx)) < head_r * 0.22)
                ).astype(np.float32)
                right_brow = (
                    (np.abs((yy_l - brow_y) + 0.45 * (xx_l - (cx + eye_dx))) < brow_h)
                    & (np.abs(xx_l - (cx + eye_dx)) < head_r * 0.22)
                ).astype(np.float32)
            elif expression == "sad":
                left_brow = (
                    (np.abs((yy_l - brow_y) + 0.35 * (xx_l - (cx - eye_dx))) < brow_h)
                    & (np.abs(xx_l - (cx - eye_dx)) < head_r * 0.22)
                ).astype(np.float32)
                right_brow = (
                    (np.abs((yy_l - brow_y) - 0.35 * (xx_l - (cx + eye_dx))) < brow_h)
                    & (np.abs(xx_l - (cx + eye_dx)) < head_r * 0.22)
                ).astype(np.float32)
            else:
                left_brow = (
                    (np.abs(yy_l - brow_y) < brow_h)
                    & (np.abs(xx_l - (cx - eye_dx)) < head_r * 0.2)
                ).astype(np.float32)
                right_brow = (
                    (np.abs(yy_l - brow_y) < brow_h)
                    & (np.abs(xx_l - (cx + eye_dx)) < head_r * 0.2)
                ).astype(np.float32)
            brows = np.clip(left_brow + right_brow, 0, 1)
            mouth_y = head_cy + head_r * 0.35
            if expression == "happy":
                mouth = (
                    (np.abs(yy_l - (mouth_y - 0.01 * np.cos((xx_l - cx) / max(1e-6, head_r * 0.5) * 3.14))) < head_r * 0.08)
                    & (np.abs(xx_l - cx) < head_r * 0.45)
                    & (yy_l > mouth_y - head_r * 0.2)
                ).astype(np.float32)
            elif expression == "sad":
                mouth = (
                    (np.abs(yy_l - (mouth_y + 0.012 * np.cos((xx_l - cx) / max(1e-6, head_r * 0.5) * 3.14))) < head_r * 0.08)
                    & (np.abs(xx_l - cx) < head_r * 0.4)
                ).astype(np.float32)
            elif expression == "angry":
                mouth = ((np.abs(yy_l - mouth_y) < head_r * 0.06) & (np.abs(xx_l - cx) < head_r * 0.35)).astype(np.float32)
            elif expression == "excited":
                mouth = _soft_disk(xx_l, yy_l, cx, mouth_y + head_r * 0.02, head_r * 0.2, soft=0.015)
                mouth = mouth * (yy_l > mouth_y - head_r * 0.05).astype(np.float32)
            elif expression == "nervous":
                mouth = ((np.abs(yy_l - mouth_y) < head_r * 0.05) & (np.abs(xx_l - cx) < head_r * 0.2)).astype(np.float32)
            elif expression == "calm":
                mouth = ((np.abs(yy_l - mouth_y) < head_r * 0.05) & (np.abs(xx_l - cx) < head_r * 0.3)).astype(np.float32)
            else:
                mouth = ((np.abs(yy_l - mouth_y) < head_r * 0.05) & (np.abs(xx_l - cx) < head_r * 0.28)).astype(np.float32)
            blush = np.zeros_like(mask)
            if expression in ("happy", "excited"):
                blush = (
                    _soft_disk(xx_l, yy_l, cx - eye_dx * 1.15, mouth_y - head_r * 0.05, head_r * 0.14, soft=0.02)
                    + _soft_disk(xx_l, yy_l, cx + eye_dx * 1.15, mouth_y - head_r * 0.05, head_r * 0.14, soft=0.02)
                )
                blush = np.clip(blush, 0, 1)
            face = np.clip(left_eye + right_eye + mouth + brows, 0, 1)
            mask = np.clip(mask + face * 0.35, 0, 1)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material=kind,
            )
            if float(np.max(blush)) > 0.05:
                out_rgb, out_a = _blend_shaded_layer(
                    out_rgb, out_a, blush * opacity * 0.35, (255.0, 140.0, 150.0),
                    xx_l, yy_l, cx, cy, radius * 0.4, lighting_model, None, 1.0, material=kind,
                )
            feat_a = face * opacity * 0.55
            dark = (cr * 0.35, cg * 0.35, cb * 0.35)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, feat_a, dark, xx_l, yy_l, cx, cy, radius * 0.5,
                lighting_model, None, 1.0, material=kind,
            )
        elif kind == "tree":
            form = layer_form(layer, kind)
            parts = tree_parts(xx_l, yy_l, cx, cy, radius, form)
            canopy_cy = cy - radius * 0.35
            bark = (
                max(40.0, 90.0 + float(form.get("color_dr", 0)) * 0.4),
                max(28.0, 55.0 + float(form.get("color_dg", 0)) * 0.25),
                max(16.0, 30.0 + float(form.get("color_db", 0)) * 0.2),
            )
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, parts["canopy"], (cr, cg, cb), xx_l, yy_l, cx, canopy_cy, radius * 0.7,
                lighting_model, texture_mod, opacity, material=kind,
            )
            leaves = parts.get("leaves")
            if leaves is not None and float(np.max(leaves)) > 0.05:
                leaf_rgb = (cr * 0.62, min(255.0, cg * 0.88), cb * 0.45)
                out_rgb, out_a = _blend_shaded_layer(
                    out_rgb, out_a, leaves, leaf_rgb, xx_l, yy_l, cx, canopy_cy, radius * 0.7,
                    lighting_model, None, opacity * 0.55, material=kind,
                )
            if float(np.max(parts["branches"])) > 0.04:
                out_rgb, out_a = _blend_shaded_layer(
                    out_rgb, out_a, parts["branches"], bark, xx_l, yy_l, cx, cy, radius * 0.4,
                    lighting_model, texture_mod, opacity * 0.85, material=kind,
                )
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, parts["trunk"], bark, xx_l, yy_l, cx, cy, radius * 0.4,
                lighting_model, texture_mod, opacity * 0.9, material=kind,
            )
        elif kind == "fish":
            form = layer_form(layer, kind)
            mask = fish_mask(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material=kind,
            )
            eye, ex, ey = fish_eye(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, eye, (20.0, 20.0, 30.0), xx_l, yy_l, ex, ey, radius * 0.2,
                lighting_model, None, opacity * 0.85, material=kind,
            )
        elif kind == "wave":
            form = layer_form(layer, kind)
            mask = wave_mask(xx_l, yy_l, cx, cy, radius, form, t)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity * 0.75, material=kind,
            )
        elif kind == "building":
            form = layer_form(layer, kind)
            parts = building_parts(xx_l, yy_l, cx, cy, radius, form)
            flicker = 0.75 + 0.25 * float(np.sin(t * 4.7 + cx * 9.0))
            if (lighting_preset or "").lower() in ("neon", "noir", "moody"):
                flicker = 0.55 + 0.45 * (0.5 + 0.5 * float(np.sin(t * 7.3 + cx * 5.0)))
            warmth = float(form.get("win_warmth", 1.0))
            win_color = (220.0 * flicker * warmth, 200.0 * flicker, 90.0 + 40.0 * flicker)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, parts["body"], (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material=kind,
            )
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, parts["windows"], win_color, xx_l, yy_l, cx, cy, radius * 0.5,
                lighting_model, None, opacity * 0.45, material=kind,
            )
        elif kind == "cloud":
            form = layer_form(layer, kind)
            mask = cloud_mask(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity * 0.7, material=kind,
            )
        elif kind == "bird":
            form = layer_form(layer, kind)
            mask = bird_mask(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material=kind,
            )
        elif kind == "star":
            form = layer_form(layer, kind)
            mask = star_mask(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material="circle",
            )
        elif kind == "vehicle":
            form = layer_form(layer, kind)
            mask = vehicle_mask(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material="rect",
            )
        elif kind == "composed":
            form = layer_form(layer, kind)
            mask = composed_mask(xx_l, yy_l, cx, cy, radius, form)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, radius,
                lighting_model, texture_mod, opacity, material="circle",
            )
        else:
            form = layer_form(layer, kind)
            rr = radius * float(form.get("radius_mul", 1.0))
            aspect = float(form.get("aspect", 1.0))
            if kind == "circle":
                # The grid uses normalized coordinates. A circle must stay round on wide frames.
                rr *= min(1.0, height / width)
                aspect = width / height
            from .forms import _soft_ellipse
            mask = _soft_ellipse(xx_l, yy_l, cx, cy, rr, rr * aspect, soft=edge)
            out_rgb, out_a = _blend_shaded_layer(
                out_rgb, out_a, mask, (cr, cg, cb), xx_l, yy_l, cx, cy, rr,
                lighting_model, texture_mod, opacity,
                material="sphere" if kind == "circle" and layer.get("width_radius") else kind,
            )

    return np.clip(out_rgb, 0, 255), np.clip(out_a, 0, 1)


def _composite_scene_layers(
    frame: "np.ndarray",
    layers: list[dict],
    t: float,
    width: int,
    height: int,
    *,
    composition_balance: str = "balanced",
    composition_symmetry: str = "slight",
    lighting_preset: str = "neutral",
    texture: "np.ndarray | None" = None,
    smoothness: str = "smooth",
    shot_type: str = "medium",
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    rotate: float = 0.0,
) -> "np.ndarray":
    """Composite keyframed stylized layers onto an RGB float frame (over)."""
    bg = frame.astype(np.float32)
    shadow_a = _accumulate_contact_shadows(
        layers, t, width, height,
        composition_balance=composition_balance,
        composition_symmetry=composition_symmetry,
        lighting_preset=lighting_preset,
        smoothness=smoothness,
        shot_type=shot_type,
        zoom=zoom,
        pan_x=pan_x,
        pan_y=pan_y,
        rotate=rotate,
    )
    bg = _darken_with_shadows(bg, shadow_a)
    fg_rgb, fg_a = _render_layers_rgba(
        layers, t, width, height,
        composition_balance=composition_balance,
        composition_symmetry=composition_symmetry,
        lighting_preset=lighting_preset,
        texture=texture,
        smoothness=smoothness,
        shot_type=shot_type,
        zoom=zoom,
        pan_x=pan_x,
        pan_y=pan_y,
        rotate=rotate,
    )
    a = fg_a[..., None]
    out = bg * (1.0 - a) + fg_rgb * a
    return np.clip(out, 0, 255)


def _apply_background_texture(
    r: "np.ndarray",
    g: "np.ndarray",
    b: "np.ndarray",
    xx: "np.ndarray",
    yy: "np.ndarray",
    texture: "np.ndarray | None",
    intensity: float,
) -> tuple["np.ndarray", "np.ndarray", "np.ndarray"]:
    """Soft-multiply procedural texture onto background RGB (camera-warped UVs)."""
    mod = _sample_texture_mod(texture, xx, yy)
    if mod is None:
        return r, g, b
    amp = 0.18 * max(0.3, min(1.0, intensity))
    factor = 1.0 - amp + amp * (0.55 + 0.9 * mod)
    return (
        np.clip(r * factor, 0, 255),
        np.clip(g * factor, 0, 255),
        np.clip(b * factor, 0, 255),
    )


def render_frame(
    spec: SceneSpec,
    t: float,
    width: int,
    height: int,
    *,
    seed: int = 0,
    duration_seconds: float | None = None,
    t_content: float | None = None,
) -> "np.ndarray":
    """
    Generate one RGB frame (H, W, 3) uint8 from our procedural algorithms.

    t: camera / motion clock (may be per-shot + paced).
    t_content: clip-global time for script_beats, entity keyframes, and tension.
    When t_content is None, t is used for both (single-shot / short clips).
    """
    if getattr(spec, "creation_mode", None) == "solid":
        color = spec.palette_colors[0]
        instance = spec.instance or {}
        edits = instance.get("color_sequence") or [instance.get("color_edit")]
        for i, edit in enumerate(edits, 1):
            if not edit or t < edit["start"]:
                break
            target = spec.palette_colors[i]
            if t >= edit["end"]:
                color = target
            else:
                mix = (t-edit["start"]) / (edit["end"]-edit["start"])
                if edit["verb"] == "wipe":
                    frame = np.full((height, width, 3), color, dtype=np.uint8)
                    direction = edit["direction"]
                    rows = frame if direction in ("up", "down") else frame.swapaxes(0, 1)
                    if direction in ("up", "left"):
                        rows = rows[::-1]
                    # Align the moving boundary with YUV 4:2:0 chroma samples.
                    rows[:2*round(len(rows)*mix/2)] = target
                    return frame
                color = np.rint(np.asarray(color)*(1-mix) + np.asarray(target)*mix)
        return np.full((height, width, 3), color, dtype=np.uint8)
    t_motion = float(t)
    t_abs = float(t if t_content is None else t_content)
    render_engine = (getattr(spec, "render_engine", None) or "procedural").lower()
    if render_engine == "cel":
        # Stock cel kit is retired. Leftover specs become a registry field.
        spec.render_engine = "procedural"
        spec.scene_layers = None
        palette_fallback = getattr(spec, "palette_colors", None) or []
        if not (getattr(spec, "pure_colors", None) or []) and palette_fallback:
            spec.pure_colors = [tuple(int(c) for c in rgb[:3]) for rgb in palette_fallback[:8]]
        if getattr(spec, "pure_colors", None):
            spec.creation_mode = "pure_per_frame"
        render_engine = "procedural"
    creation_mode = getattr(spec, "creation_mode", "blended") or "blended"
    pure_colors = getattr(spec, "pure_colors", None) or []

    palette = getattr(spec, "palette_colors", None)
    if not palette:
        palette = PALETTES.get(spec.palette_name, PALETTES["default"])
    from .motion import motion_recipe_value
    recipe_level = getattr(spec, "motion_level", None)
    if recipe_level is not None:
        motion_val = motion_recipe_value(
            t_motion,
            level=float(recipe_level),
            std=float(getattr(spec, "motion_std", None) or 0.0),
            rhythm=getattr(spec, "motion_rhythm", "steady") or "steady",
            smoothness=getattr(spec, "motion_smoothness", "smooth") or "smooth",
        )
    else:
        motion_val = get_motion_func(spec.motion_type)(t_motion)
    directionality = getattr(spec, "motion_directionality", "none") or "none"
    smoothness = getattr(spec, "motion_smoothness", "smooth") or "smooth"
    intensity = max(0.1, min(1.0, spec.intensity))
    rhythm = getattr(spec, "motion_rhythm", "steady") or "steady"
    intensity = max(0.1, min(1.0, intensity * rhythm_modulation(rhythm, t_motion)))
    if duration_seconds and duration_seconds > 0:
        try:
            from ..narrative.story import get_tension_at
            t_norm = min(1.0, t_abs / duration_seconds)
            tension = get_tension_at(
                t_norm,
                curve=getattr(spec, "tension_curve", "standard") or "standard",
            )
            intensity = intensity * (0.7 + 0.3 * tension)
            intensity = max(0.1, min(1.0, intensity))
        except ImportError:
            pass
    gradient_type = getattr(spec, "gradient_type", "vertical") or "vertical"
    camera_motion = getattr(spec, "camera_motion", "static") or "static"
    lighting_preset = getattr(spec, "lighting_preset", "neutral") or "neutral"
    composition_balance = getattr(spec, "composition_balance", "balanced") or "balanced"
    composition_symmetry = getattr(spec, "composition_symmetry", "slight") or "slight"
    setting = getattr(spec, "setting", None)
    instance = getattr(spec, "instance", None) if isinstance(getattr(spec, "instance", None), dict) else {}
    tex_salt = int(instance.get("tex_salt") or 0)
    scene_layers = getattr(spec, "scene_layers", None) or []

    texture = None
    tex_name = texture_for_setting(setting)
    if tex_name:
        texture = get_asset_texture(tex_name, width, height, seed=seed + tex_salt)

    y = np.linspace(0, 1, height, dtype=np.float32)
    x = np.linspace(0, 1, width, dtype=np.float32)
    xx, yy = np.meshgrid(x, y)

    shot_type = getattr(spec, "shot_type", "medium") or "medium"
    shot_zoom, pan_range, handheld = get_shot_params(shot_type)
    zoom, pan_x, pan_y, rotate = get_camera_params(camera_motion, t_motion)
    zoom = zoom * shot_zoom
    subject = None
    if camera_motion == "tracking":
        from ..creation.scene_graph import sample_layer_at
        subject = primary_subject(scene_layers)
        if subject is not None:
            pose = sample_layer_at(subject, t_abs, smoothness=smoothness)
            pan_x = tracking_pan_x(float(pose["x"]))
            pan_y = 0.0
        else:
            pan_scale = 0.5 + 5.0 * float(pan_range)
            pan_x *= pan_scale
            pan_y *= pan_scale
    else:
        pan_scale = 0.5 + 5.0 * float(pan_range)
        pan_x *= pan_scale
        pan_y *= pan_scale
    sx, sy, srot = steadiness_shake(getattr(spec, "camera_steadiness", "stable") or "stable", t_motion)
    pan_x += sx
    pan_y += sy
    rotate += srot
    if handheld > 0:
        shake = np.sin(t_motion * 23.7) * handheld * 0.02
        pan_x += shake
        pan_y += np.sin(t_motion * 17.3) * handheld * 0.02
    directed_pan = instance.get("directed_pan")
    if instance.get("track_subject") and subject is not None:
        zoom, pan_y, rotate = 1., float(pose["y"]) - .5, 0.
    if directed_pan:
        pan_x, speed = directed_pan_at(directed_pan, t_abs)
        zoom, pan_y, rotate = 1., 0., 0.
    # Pairing field: motion is pixel color-change, not camera catalog motion.
    if not (creation_mode == "pure_per_frame" and pure_colors):
        xx, yy = _apply_camera_transform(xx, yy, zoom, pan_x, pan_y, rotate)
    elif camera_motion != "static" and instance.get("camera_variation"):
        # Opt-in seeded camera move on the field (LOOP_CAMERA_VARIATION; set by the builder).
        from .camera_variation import field_camera_params

        f_zoom, f_pan_x, f_pan_y, f_rot = field_camera_params(camera_motion, t_motion, seed)
        xx, yy = _apply_camera_transform(xx, yy, f_zoom, f_pan_x, f_pan_y, f_rot)

    space = setting == "space" and creation_mode == "blended"
    city = setting == "city" and creation_mode == "blended"
    mountain = setting == "mountain" and creation_mode == "blended"
    ocean = instance.get("ocean_view")
    landscape = space or city or mountain or ocean
    if ocean:
        from .ocean import ocean_view
        background = ocean_view(width, height, seed, t_abs)
    elif mountain:
        background = _mountain_background(xx, yy, seed)
    elif city:
        background = _city_background(xx, yy, seed)
    elif space:
        background = _space_background(xx, yy, seed, zoom, pan_x, pan_y, rotate)
    elif creation_mode == "pure_per_frame" and pure_colors:
        ml = float(getattr(spec, "motion_level", None) or 1.0)
        sync_raw = getattr(spec, "motion_sync", None)
        sync = 1.0 if sync_raw is None else float(sync_raw)
        inst = getattr(spec, "instance", None) if isinstance(getattr(spec, "instance", None), dict) else {}
        named_n = int(inst.get("field_named_count") or 0)
        mass_n = inst.get("field_mass_count")
        r, g, b = _render_pure_per_frame(
            xx, yy, pure_colors, t_abs, seed, intensity,
            motion_level=ml,
            motion_val=float(motion_val),
            motion_sync=sync,
            named_count=named_n,
            mass_count=int(mass_n) if mass_n else None,
        )
    else:
        v = _gradient_value(
            xx, yy, gradient_type, 0.0 if instance.get("studio_background") else motion_val,
            directionality=directionality,
            smoothness=smoothness,
        )
        idx = v * (len(palette) - 1)
        i0 = np.clip(np.floor(idx).astype(np.int32), 0, len(palette) - 2)
        i1 = i0 + 1
        frac = idx - i0
        r, g, b = lerp_palette_oklab_arrays(palette, i0, i1, frac)

        n = _hash_noise(xx, yy, seed + int(t_abs * 100.0), scale=97.0)
        amp = 0 if instance.get("studio_background") else 20 * intensity
        r = np.clip(r + (n - 0.5) * amp, 0, 255)
        g = np.clip(g + (n - 0.5) * amp, 0, 255)
        b = np.clip(b + (n - 0.5) * amp, 0, 255)

        if setting:
            r, g, b = _apply_setting_backdrop(r, g, b, yy, str(setting), intensity, instance=instance)

    if not landscape:
        r, g, b = _apply_background_texture(r, g, b, xx, yy, texture, intensity)
        background = np.stack([r, g, b], axis=-1).astype(np.float32)

    shape_overlay = getattr(spec, "shape_overlay", "none") or "none"
    overlay_palette = pure_colors if (creation_mode == "pure_per_frame" and pure_colors) else palette
    # Apply active-beat expression onto character layers (timed faces)
    beat_expression = None
    depth_parallax = bool(getattr(spec, "depth_parallax", False))
    film_look = bool(getattr(spec, "film_look", False))
    render_engine = (getattr(spec, "render_engine", None) or "procedural").lower()
    if render_engine in ("enhanced", "photoreal", "realistic"):
        film_look = True
        depth_parallax = True
    if landscape:
        # Distant geometry already follows the world-to-screen transform.
        depth_parallax = False

    script_beats_early = getattr(spec, "script_beats", None)
    if script_beats_early:
        try:
            from ..creation.narrative_script import resolve_overlay_at_time
            ov = resolve_overlay_at_time(script_beats_early, t_abs)
            beat_expression = ov.get("expression")
        except ImportError:
            pass
    if beat_expression and scene_layers:
        scene_layers = [
            ({**L, "expression": beat_expression} if isinstance(L, dict) and L.get("kind") == "character" else L)
            for L in scene_layers
        ]

    if scene_layers and depth_parallax:
        from ..depth.parallax import composite_depth_planes
        from ..depth.layers import create_depth_layers

        mid = palette[len(palette) // 2] if palette else (120, 130, 140)
        base_rgb = (int(mid[0]), int(mid[1]), int(mid[2]))
        # Contact shadows on the far background before depth planes
        background = _darken_with_shadows(
            background,
            _accumulate_contact_shadows(
                scene_layers, t_abs, width, height,
                composition_balance=composition_balance,
                composition_symmetry=composition_symmetry,
                lighting_preset=lighting_preset,
                smoothness=smoothness,
                shot_type=shot_type,
                zoom=zoom,
                pan_x=pan_x,
                pan_y=pan_y,
                rotate=rotate,
            ),
        )
        planes: list[tuple[np.ndarray, np.ndarray, float]] = []
        for img, depth in create_depth_layers(
            width, height, num_layers=2, seed=seed + tex_salt, base_rgb=base_rgb, setting=setting,
        ):
            haze_a = np.full((height, width), 0.10 * (1.15 - float(depth)), dtype=np.float32)
            planes.append((img.astype(np.float32), haze_a, float(depth) * 0.35))
        for group, depth in _partition_layers_by_depth(scene_layers):
            if not group:
                continue
            fg_rgb, fg_a = _render_layers_rgba(
                group, t_abs, width, height,
                composition_balance=composition_balance,
                composition_symmetry=composition_symmetry,
                lighting_preset=lighting_preset,
                texture=texture,
                smoothness=smoothness,
                shot_type=shot_type,
                zoom=zoom,
                pan_x=pan_x,
                pan_y=pan_y,
                rotate=rotate,
            )
            planes.append((fg_rgb, fg_a, depth))
        frame = composite_depth_planes(
            background, planes, t_motion,
            motion_scale=0.06,
            camera_pan_x=0.0,
            camera_pan_y=0.0,
        )
    elif scene_layers:
        # Explicit percentage paths specify screen coordinates. Compensate
        # for the background pan when projecting the actor and its shadow.
        screen_path = directed_pan and directed_pan.get("screen_path")
        frame = _composite_scene_layers(
            background, scene_layers, t_abs, width, height,
            composition_balance=composition_balance,
            composition_symmetry=composition_symmetry,
            lighting_preset=lighting_preset,
            texture=texture,
            smoothness=smoothness,
            shot_type=shot_type,
            zoom=zoom,
            pan_x=0. if screen_path else pan_x,
            pan_y=pan_y,
            rotate=rotate,
        )
    elif shape_overlay in ("circle", "rect") and overlay_palette:
        frame = background.copy()
        mid_i = len(overlay_palette) // 2
        cr = float(overlay_palette[mid_i][0])
        cg = float(overlay_palette[mid_i][1])
        cb = float(overlay_palette[mid_i][2])
        cx, cy = 0.5, 0.5
        from .motion import directionality_offsets
        from ..creation.scene_graph import composition_balance_offset
        odx, ody = directionality_offsets(directionality, motion_val, smoothness=smoothness)
        cdx, cdy = composition_balance_offset(composition_balance, shot_type)
        cx = (cx + odx + cdx) % 1.0
        cy = (cy + ody + cdy) % 1.0
        if shape_overlay == "circle":
            dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) * 2
            alpha = np.clip(1 - dist, 0, 1) ** 2 * 0.15
        else:
            edge = 0.25
            mx = np.maximum(np.abs(xx - cx) - (0.5 - edge), 0)
            my = np.maximum(np.abs(yy - cy) - (0.5 - edge), 0)
            dist = np.sqrt(mx * mx + my * my) * 4
            alpha = np.clip(1 - dist, 0, 1) ** 2 * 0.2
        lit = apply_spatial_layer_lighting(
            (cr, cg, cb), alpha, xx, yy, cx, cy, 0.25, get_lighting_model(lighting_preset),
        )
        a3 = alpha[..., None]
        frame = frame * (1.0 - a3) + lit * a3
    else:
        frame = background

    frame = np.clip(frame, 0, 255).astype(np.uint8)
    frame = apply_lighting_preset(frame, lighting_preset)
    frame = apply_color_temperature(frame, getattr(spec, "color_temperature", "neutral") or "neutral")
    frame = apply_style_look(frame, getattr(spec, "style", "cinematic") or "cinematic")
    setting_name = getattr(spec, "setting", None) or ""
    if setting_name in ("rain", "snow"):
        frame = _apply_weather_overlay(frame, setting_name, t_abs, seed=seed)

    text_overlay = getattr(spec, "text_overlay", None)
    text_pos = getattr(spec, "text_position", "center") or "center"
    font_size = 44
    want_callout = False
    want_arrow = False
    script_beats = getattr(spec, "script_beats", None)
    if script_beats:
        try:
            from ..creation.narrative_script import resolve_overlay_at_time
            overlay = resolve_overlay_at_time(
                script_beats, t_abs,
                fallback_text=text_overlay,
                fallback_position=text_pos,
                fallback_font_size=44,
            )
            text_overlay = overlay.get("text") or text_overlay
            text_pos = overlay.get("position") or text_pos
            font_size = int(overlay.get("font_size") or font_size)
            want_callout = bool(overlay.get("callout"))
            want_arrow = bool(overlay.get("arrow"))
        except ImportError:
            pass

    if (want_callout or want_arrow) and scene_layers:
        try:
            from ..graphics.primitives import draw_arrow, draw_callout, draw_spotlight
            from ..creation.scene_graph import (
                apply_composition_symmetry_x,
                composition_balance_offset,
                sample_layer_at,
            )
            # Ring the front-most non-prop-looking layer (highest z)
            target = None
            for layer in sorted(
                [L for L in scene_layers if isinstance(L, dict)],
                key=lambda L: int(L.get("z", 1)),
                reverse=True,
            ):
                if str(layer.get("kind") or "") not in ("cloud", "wave"):
                    target = layer
                    break
            if target is not None:
                pose = sample_layer_at(target, t_abs, smoothness=smoothness)
                cdx, cdy = composition_balance_offset(composition_balance, shot_type)
                px = apply_composition_symmetry_x(
                    max(0.02, min(0.98, float(pose["x"]) + cdx)),
                    composition_symmetry,
                )
                py = max(0.02, min(0.98, float(pose["y"]) + cdy))
                px, py = _world_to_screen(px, py, zoom, pan_x, pan_y, rotate)
                scale = max(0.15, float(pose["scale"]))
                cx_px = int(max(0.0, min(1.0, px)) * (width - 1))
                cy_px = int(max(0.0, min(1.0, py)) * (height - 1))
                rad = max(12, int(0.14 * scale * float(zoom) * min(width, height)))
                if want_callout:
                    frame = draw_spotlight(frame, (cx_px, cy_px), radius=int(rad * 1.6), darkness=0.4)
                    frame = draw_callout(frame, (cx_px, cy_px), radius=rad)
                if want_arrow:
                    # Arrow from top-center text area toward subject
                    start = (width // 2, max(20, height // 8))
                    frame = draw_arrow(frame, start, (cx_px, max(0, cy_px - rad)), thickness=3)
        except ImportError:
            pass

    if text_overlay:
        try:
            from ..graphics.text import render_text_overlay
            frame = render_text_overlay(
                frame, text_overlay, position=text_pos, font_size=font_size
            )
        except ImportError:
            pass

    if depth_parallax and not scene_layers:
        try:
            from ..depth.parallax import apply_parallax
            frame = apply_parallax(frame, t_motion, depth_layers=3, motion_scale=0.05)
        except ImportError:
            pass

    # Tier E: film camera stack (DoF, grain, motion smear) when film_look / enhanced
    if film_look:
        try:
            from .film import apply_film_look, estimate_depth_map
            # Camera pan delta for smear (finite difference)
            _z2, px2, py2, _r2 = get_camera_params(camera_motion, t_motion + 0.04)
            if instance.get("track_subject") and subject is not None:
                future = sample_layer_at(subject, t_abs + .04, smoothness=smoothness)
                px2, py2 = tracking_pan_x(float(future["x"])), float(future["y"]) - .5
            if directed_pan:
                px2 = pan_x + speed * .04
                py2 = pan_y
            depth_map = estimate_depth_map(
                height, width,
                scene_layers=scene_layers or None,
                t=t_abs,
                composition_balance=composition_balance,
            )
            # Focus near mid-ground / subject
            focus = 0.55
            if scene_layers:
                focus = 0.62
            frame = apply_film_look(
                frame,
                lighting_preset=lighting_preset,
                seed=seed,
                t=t_abs,
                depth_map=depth_map,
                focus=focus,
                pan_dx=float(px2 - pan_x),
                pan_dy=float(py2 - pan_y),
                enable_haze=not landscape,
                enable_dof=not landscape,
                # Keep the locked weather backdrop stable between particle passes.
                enable_grain=not landscape and not (setting in ("rain", "snow") and instance.get("studio_background")),
                enable_ca=not landscape,
                enable_vignette=not ocean,
            )
        except ImportError:
            pass

    return frame
