"""Restricted English shot descriptions -> inspectable scene plans -> fitted 3D renders."""

import argparse
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
import re
import imageio.v2 as io
import numpy as np
import torch
from camera import Camera, Object, render, render_sequence
from learn import load_field
from looks import apply_grade, resolve
from motion import Ball, SpinningBall, IMPACT_FRAMES, simulate, staged_collision, sample_state
from rebound import load_controller, predict, solve
from surface import valid_fit
from reflector_guard import non_spherical_metal, save_guard
import lens
from ground import FLOORS, Ground
from environments import MAPS, EnvironmentResponse, validate_environment
from ambient import load_ambient

PALETTE = json.loads(
    (Path(__file__).resolve().parents[1] / "native_v02" / "primaries.json").read_text()
)
DISCOVERIES = json.loads(Path(__file__).with_name("discoveries.json").read_text(encoding="utf8"))
COLORS = {name: row["rgb"] for name, row in DISCOVERIES.items()} | PALETTE
FINISH = {
    "plastic": "plastic",
    "glossy": "plastic",
    "rubber": "rubber",
    "matte": "rubber",
    "metal": "metal",
    "metallic": "metal",
    "wood": "wood",
    "wooden": "wood",
    "glass": "glass",
}
CONTROLS = json.loads(Path(__file__).with_name("controls.json").read_text())
NOUN = r"(?:an? )?([a-z]+(?: [a-z]+){0,3}) (sphere|ball|cube|cylinder|cone)"
ACTION = (
    r"(?:((?:stands still|bounces left|bounces right|moves left|moves right|moves|rolls left|rolls right|rolls))"
    r"|((?:passes|rolls) (?:behind|in front of)|rolls (?:counter)?clockwise around|collides with|stands (?:directly )?(?:behind|in front of)) "
    + NOUN
    + r"(?: and (?:(behind|in front of) )?"
    + NOUN
    + r")?)"
)
CAMERA = r"(?:an? )?(fixed|static|tracking|smooth tracking|orbit|arc|dolly in|dolly out|pan left|pan right|truck left|truck right|three[- ]quarter (?:left|right)) camera"
MOVE = r"(?: moving from frame ([1-9][0-9]?) to ([1-9][0-9]?))?"
MOVING_VIEWS = ("orbit", "pan ", "truck ", "dolly ")
FOCUS_CUE = re.compile(
    r" (?:focusing on the (first|second|third) subject"
    r"|shifting focus from the (first|second|third) to the (first|second|third) subject"
    r"(?: from frame ([1-9][0-9]?) to ([1-9][0-9]?))?)$"
)
CUT = re.compile(CAMERA + r" at frame ([1-9][0-9]?)" + MOVE)
GRAMMAR = re.compile(
    NOUN
    + r" (?:(slowly|quickly) )?"
    + ACTION
    + r"(?: at frame ([1-9][0-9]?))?"
    + r"(?: with a (low|medium|high|[0-9]{1,3} percent) rebound)?"
    + r"(?: from (?:the )?(left|centre|right) to (?:the )?(left|centre|right))?"
    + r"(?: with a smooth (start and stop|start|stop))?"
    + r"(?: pausing from frame ([1-9][0-9]?) to ([1-9][0-9]?))?"
    + r"(?: on (?:(?:an?|the) )?(oak|stone|slate) floor)?"
    + r"(?: with (studio|softbox|sunset|overcast|filled sunset|sunset-fill) reflections)?"
    + r"(?: under light (?:from the (left|right|centre|front|back|back left|back right)"
    + r"|moving from (left|right|front|back) to (left|right|front|back)"
    + r"(?: from frame ([1-9][0-9]?) to ([1-9][0-9]?))?))?"
    + r"(?: with "
    + CAMERA
    + MOVE
    + r")?"
)


def progress(t, easing):
    if easing == "start":
        return t * t
    if easing == "stop":
        return t * (2 - t)
    if easing == "start and stop":
        return t * t * (3 - 2 * t)
    if easing == "linear":
        return t
    raise ValueError(easing)


def travel_progress(frame, frames, easing, pause=None):
    """Integrate a smooth speed ramp on either side of a subject hold."""
    last = frames - 1
    if pause is None:
        return progress(frame / last, easing)
    first, final = pause
    # Cover the full half-frame shutter, including both end exposures.
    left, right = first - 1.25, final - 0.75
    ramp = min(3.0, left, last - right)

    def distance(delta):
        if delta >= ramp:
            return delta - ramp / 2
        x = max(0, delta) / ramp
        return ramp * x**3 * (1 - 0.5 * x)

    before = distance(left)
    elapsed = before - distance(left - frame) + distance(frame - right)
    return progress(elapsed / (before + distance(last - right)), easing)


@dataclass(frozen=True)
class Plan:
    action: str
    objects: tuple
    camera: str
    light: tuple
    anchors: tuple | None = None
    relations: tuple = ()
    frames: int = 32
    sweep: bool = False
    rebound: float | None = None
    easing: str = "linear"
    look: dict | None = None
    cuts: tuple[tuple[int, str], ...] = ()
    impact: int | None = None
    spin: bool = False
    floor: str | None = None
    environment: str | None = None
    discovery_names: tuple[str, ...] = ()
    pause: tuple[int, int] | None = None
    camera_windows: tuple[tuple[int, int] | None, ...] = ()
    focus: str | None = None
    focus_window: tuple[int, int] | None = None
    light_window: tuple[int, int] | None = None

    def resolve_focus(self, focus):
        if focus and self.focus and focus != self.focus:
            raise ValueError("Prompt focus conflicts with --focus")
        return self.focus or focus

    def interval_time(self, frame, window):
        """Map a zero-based shutter instant to an inclusive one-based interval."""
        if window:
            a, b = window
            return min(1.0, max(0.0, (frame - (a - 1)) / (b - a)))
        return frame / (self.frames - 1)

    def focus_time(self, frame):
        return self.interval_time(frame, self.focus_window)

    def schedule(self):
        if not self.cuts and not self.camera_windows:
            return None
        rows = []
        for i, (start, mode) in enumerate(((1, self.camera), *self.cuts)):
            row = dict(first_frame=start, camera=mode)
            if self.camera_windows and self.camera_windows[i]:
                row["move_frames"] = list(self.camera_windows[i])
            rows.append(row)
        return rows

    def view_at(self, index):
        """Choose one view at shutter centre and keep its own camera clock."""
        if not self.cuts:
            return self
        i = sum(start <= index + 1 for start, _ in self.cuts)
        mode = self.cuts[i - 1][1] if i else self.camera
        window = self.camera_windows[i] if self.camera_windows else None
        return replace(self, camera=mode, cuts=(), camera_windows=(window,) if window else ())

    def camera_progress(self, frame):
        t = self.interval_time(frame, self.camera_windows[0] if self.camera_windows else None)
        return t * t * (3 - 2 * t)

    def travel(self, frame):
        return travel_progress(frame, self.frames, self.easing, self.pause)

    def stage_settings(self, floor=None, environment=None):
        """Resolve explicit options once, rejecting contradictory directions."""
        if floor is not None and self.floor is not None and floor != self.floor:
            raise ValueError("Prompt floor conflicts with --floor")
        if (
            environment is not None
            and self.environment is not None
            and environment != self.environment
        ):
            raise ValueError("Prompt reflections conflict with --environment")
        if floor is None:
            floor = self.floor
        if floor is not None and floor not in FLOORS:
            raise ValueError("Use a supported floor")
        if environment is None:
            environment = self.environment or "studio"
        validate_environment(self.objects, environment)
        return floor, environment

    def light_at(self, frame):
        if not 0 <= frame < self.frames:
            raise IndexError(frame)
        if not self.sweep:
            return self.light
        t = self.interval_time(frame, self.light_window)
        scale = 1 - 2 * t * t * (3 - 2 * t)
        x, y, z = self.light
        # Left/right sweeps have lateral offset. Front/back sweeps are centred.
        return (x * scale, y, z) if x else (x, y, z * scale)


def subject(i, modifiers, noun, default_radius):
    words = modifiers.split()
    colors = [w for w in words if w in COLORS]
    finishes = [w for w in words if w in FINISH]
    sizes = [w for w in words if w in CONTROLS["radius"]]
    spreads = [CONTROLS["metal_roughness"][w] for w in words if w in CONTROLS["metal_roughness"]]
    if (
        len(colors) != 1
        or len(finishes) > 1
        or len(sizes) > 1
        or len(spreads) > 1
        or len(sizes) + len(finishes) + len(spreads) + 1 != len(words)
    ):
        raise ValueError(f"Use one registry colour and at most one size and finish: {modifiers}")
    material = FINISH[finishes[0]] if finishes else "plastic"
    shape = "sphere" if noun == "ball" else noun
    radius = CONTROLS["radius"][sizes[0]] if sizes else default_radius
    return Object(
        i,
        shape,
        (0, radius, 0),
        radius,
        tuple(c / 255 for c in COLORS[colors[0]]),
        material,
        roughness=spreads[0] if spreads else None,
    )


def camera_name(name):
    if name:
        name = name.replace("three quarter", "three-quarter")
    return {"static": "fixed", "arc": "orbit"}.get(name, name or "fixed")


def parse(prompt, *, spin=False):
    text = " ".join(prompt.lower().strip().rstrip(".").split())
    text, look = resolve(text)
    cue = FOCUS_CUE.search(text)
    if cue:
        text = text[: cue.start()]
    text, *edits = text.split(" then cut to ")
    match = GRAMMAR.fullmatch(text)
    if not match:
        raise ValueError("Unsupported instruction. See native_v03/README.md for the grammar.")
    (
        m1,
        n1,
        pace,
        single,
        pair,
        m2,
        n2,
        second,
        m3,
        n3,
        impact,
        rebound,
        start,
        end,
        easing,
        pause_first,
        pause_final,
        floor,
        environment,
        side,
        source,
        dest,
        light_start,
        light_end,
        cam,
        camera_start,
        camera_end,
    ) = match.groups()
    if source and {source, dest} not in ({"left", "right"}, {"front", "back"}):
        raise ValueError("A light sweep requires opposite sides")
    cam = camera_name(cam)
    if environment == "filled sunset":
        environment = "sunset-fill"
    action = pair or single
    fraction = None
    if rebound:
        if not action.startswith("bounces"):
            raise ValueError("Rebound height applies only to bounces")
        fraction = (
            int(rebound.split()[0]) / 100
            if rebound.endswith(" percent")
            else CONTROLS["rebound"][rebound]
        )
        if not 0.12 <= fraction <= 0.9:
            raise ValueError("Use a rebound of 12 to 90 percent")
    circular = action.endswith(" around")
    if circular and (m3 or start):
        raise ValueError("A circular roll requires one obstacle and no travel anchors")
    passing = pair is not None and action.startswith(("passes", "rolls")) and not circular
    moving = action.startswith(("moves", "rolls"))
    collision = action == "collides with"
    if impact and (not collision or int(impact) not in IMPACT_FRAMES):
        raise ValueError("Only collisions can be timed at frames 13 to 25")
    posed = pair is not None and action.startswith("stands ")
    if (pace or easing) and not (passing or moving):
        raise ValueError("Pace applies to kinematic travel only")
    if start and (start == end or not (passing or action in ("moves", "rolls"))):
        raise ValueError("Choose distinct anchors after moves, rolls or passes")
    if action in ("moves", "rolls") and not start:
        raise ValueError("Expected from ... to ... after moves or rolls")
    if passing and start and "centre" in (start, end):
        raise ValueError("A complete pass requires opposite edges")
    if collision and m3:
        raise ValueError("Collision solver supports exactly two bodies")
    if posed and m3:
        raise ValueError("Place exactly two stationary objects")
    default = (
        0.37
        if passing
        else 0.42
        if moving
        else 0.32
        if collision
        else 0.30
        if action.startswith("bounces")
        else 0.52
    )
    objects = [subject(1, m1, n1, default)]
    relations = ()
    if pair:
        objects.append(subject(2, m2, n2, default if collision or posed else 0.62))
        if passing:
            relations = (action.split(" ", 1)[1],)
        if posed:
            relations = ("behind" if action.endswith("behind") else "in front of",)
        if m3:
            objects.append(subject(3, m3, n3, 0.62))
            relations += (second or relations[0],)
        if sum(o.material == "glass" for o in objects) > 1:
            raise ValueError("Only one glass object is supported")
    if action.startswith("rolls") and objects[0].shape != "sphere":
        raise ValueError("Only spheres can roll")
    if (action.startswith("bounces") or action == "collides with") and any(
        o.shape != "sphere" for o in objects
    ):
        raise ValueError("Dynamics require spherical bodies")
    frames = CONTROLS["frames"][pace or "normal"]
    light_window = None
    if light_start:
        a, b = int(light_start), int(light_end)
        if not 1 <= a < b <= frames:
            raise ValueError("Light timing must be within the clip")
        light_window = (a, b)
    focus = window = None
    if cue:
        focus = cue[1] or f"{cue[2]}-to-{cue[3]}"
        if focus not in lens.FOCUS or any(
            lens.TARGETS.index(k) >= len(objects) for k in focus.split("-to-")
        ):
            raise ValueError("Focus needs existing subjects and distinct pull targets")
        if cue[4]:
            a, b = int(cue[4]), int(cue[5])
            if not 1 <= a < b <= frames:
                raise ValueError("Focus timing must be within the clip")
            window = (a, b)
    pause = None
    if pause_first:
        first, final = int(pause_first), int(pause_final)
        if not (passing or moving):
            raise ValueError("Pauses apply only to moves, passes and rolls")
        if not 1 < first < final < frames or final - first + 1 > frames // 2:
            raise ValueError("Pause for 2 to half the clip's frames, leaving travel at both ends")
        pause = (first, final)
    views = [(1, cam)]
    windows = [(int(camera_start), int(camera_end)) if camera_start else None]
    for edit in edits:
        parsed = CUT.fullmatch(edit)
        if not parsed:
            raise ValueError("Expected a camera and a one-based frame number after each cut")
        camera = camera_name(parsed[1])
        frame = int(parsed[2])
        if not views[-1][0] < frame <= frames or camera == views[-1][1]:
            raise ValueError("Each cut needs a later frame in this clip and a different camera")
        views.append((frame, camera))
        windows.append((int(parsed[3]), int(parsed[4])) if parsed[3] else None)
    for i, (start_frame, mode) in enumerate(views):
        if windows[i]:
            a, b = windows[i]
            last = views[i + 1][0] - 1 if i + 1 < len(views) else frames
            if not start_frame <= a < b <= last:
                raise ValueError("Camera movement must start and finish within its shot")
            if not mode.startswith(MOVING_VIEWS):
                raise ValueError("Time only orbit, pan, truck or dolly camera movement")
        if mode in ("tracking", "smooth tracking") and action.startswith("stands "):
            raise ValueError("A tracking shot needs a moving subject")
        if mode == "orbit" and action != "stands still":
            raise ValueError("Orbits require a single stationary subject")
        if (
            pair
            and not posed
            and mode not in ("fixed", "tracking", "smooth tracking")
            and not (collision and mode.startswith("three-quarter"))
        ):
            raise ValueError("Passes and collisions support a fixed or tracking camera")
    key = side or source or "left"
    lateral = {"left": -0.8, "right": 0.8}.get(key.split()[-1], 0.0)
    light = (lateral, 0.75, -0.65 if key.startswith("back") else 0.65)
    if spin and (
        not (action.startswith("bounces") or collision)
        or not any(o.material == "wood" for o in objects)
    ):
        raise ValueError("Spin requires a bounce or collision with a wooden sphere")
    return Plan(
        action,
        tuple(objects),
        cam,
        light,
        (start, end) if start else None,
        relations,
        frames,
        bool(source),
        fraction,
        easing or "linear",
        look,
        tuple(views[1:]),
        int(impact) if impact else None,
        spin,
        floor,
        environment,
        tuple(
            word
            for phrase in (m1, m2, m3)
            if phrase
            for word in phrase.split()
            if word in DISCOVERIES
        ),
        pause,
        tuple(windows) if any(windows) else (),
        focus,
        window,
        light_window,
    )


def circular_roll(ball, obstacle, angle):
    """Roll on the ground about the origin with no slip or vertical spin."""
    footprint = obstacle.radius * (math.sqrt(2) if obstacle.shape == "cube" else 1)
    distance = max(1.45, ball.radius + footprint + 0.12)
    phase_angle = math.remainder(angle, math.tau)
    c, s = math.cos(phase_angle), math.sin(phase_angle)
    center = (distance * s, ball.radius, distance * c)
    # The rolling axis follows the radius. In the co-rotating frame the
    # angular velocity per radian is constant at (0, -1, -distance/r).
    k = distance / ball.radius
    speed = math.hypot(1, k)
    skew = np.array([[0, k, -1], [-k, 0, 0], [1, 0, 0]]) / speed
    phase = angle * speed
    local = np.eye(3) + math.sin(phase) * skew + (1 - math.cos(phase)) * (skew @ skew)
    rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]) @ local
    return replace(ball, center=center, orientation=tuple(map(tuple, rotation.tolist())))


def unframed(plan, controller=None, *, times=None):
    if plan.camera == "smooth tracking":
        from steady import follow

        base = replace(plan, camera="tracking")
        frames = list(unframed(base, controller))
        if times is None:
            yield from follow(frames, range(len(frames)), frames)
        else:
            samples = tuple(times)
            yield from follow(frames, samples, unframed(base, controller, times=samples))
        return
    action = plan.action
    direction = -1 if action.endswith("left") else 1
    states = None
    restitution, friction = 0.79, 0.02
    radius = plan.objects[0].radius
    if controller is not None and plan.rebound is None:
        raise ValueError("A learned controller requires an explicit rebound height")
    body = SpinningBall if plan.spin else Ball
    if action.startswith("bounces"):
        friction = 0.012
        speed, restitution = 1.6, 0.72
        if plan.rebound is not None:
            goal = (2.8 - radius, plan.rebound, 2.9, 0.012)
            speed, restitution = (
                solve(radius, *goal) if controller is None else predict(controller, *goal)
            )
        states = simulate(
            [body(-direction * 1.45, 2.8, direction * speed, 0, radius)],
            friction=friction,
            restitution=restitution,
        )
    elif action == "collides with" and (plan.impact or radius != plan.objects[1].radius):
        states = staged_collision(radius, plan.objects[1].radius, plan.impact or 17, spin=plan.spin)
    elif action == "collides with":
        states = simulate(
            [body(-1.45, radius, 1.7, 0, radius), body(1.45, radius, -1.7, 0, radius)],
            restitution=restitution,
            friction=friction,
        )
    for i in range(plan.frames) if times is None else times:
        u = plan.camera_progress(i)
        t = plan.travel(i)
        objects = list(plan.objects)
        if states:
            objects = [
                replace(
                    o, center=(b.x, b.y, 0), radius=b.radius, roll=b.angle if plan.spin else None
                )
                for o, b in zip(
                    objects, sample_state(states, i, restitution, friction), strict=True
                )
            ]
        elif action.startswith("stands ") and plan.relations:
            near = 1 if plan.relations[0] == "behind" else 0
            for j, obj in enumerate(objects):
                depth = 1.5 if j == near else -1.5
                # Keep each subject on its own side unless alignment is explicit.
                offset = 0 if "directly" in action else (2 * j - 1) * 1.12 * (6 - depth) / 6
                objects[j] = replace(obj, center=(offset, obj.radius, depth))
        elif action.endswith(" around"):
            angle = math.tau * t * (-1 if action == "rolls clockwise around" else 1)
            objects[0] = circular_roll(*objects, angle)
        elif action.startswith(("moves", "rolls")) and not plan.relations:
            anchors = plan.anchors or (("left", "right") if direction == 1 else ("right", "left"))
            a, b = (CONTROLS["anchor_x"][k] for k in anchors)
            x = a + (b - a) * t
            roll = -(x - a) / radius if action.startswith("rolls") else None
            objects[0] = replace(objects[0], center=(x, radius, 0), roll=roll)
        elif plan.relations:
            sign = -1 if plan.anchors == ("right", "left") else 1
            if len(objects) == 2:
                behind = plan.relations[0] == "behind"
                dz = -0.7 if behind else 0.7
                span = 1.9 if behind else 1.5
                objects[1] = replace(objects[1], center=(0, objects[1].radius, -dz))
            else:
                # Name order is encounter order, even when the direction reverses.
                span, dz = 3.6, 0
                for j, relation in enumerate(plan.relations, 1):
                    z = 1.42 if relation == "behind" else -1.42
                    x = sign * (2 * j - 3) * 1.45 * (6 - z) / 6
                    objects[j] = replace(objects[j], center=(x, objects[j].radius, z))
            x = sign * span * (2 * t - 1)
            roll = -(x + sign * span) / radius if action.startswith("rolls") else None
            objects[0] = replace(objects[0], center=(x, radius, dz), roll=roll)
        target_y = 1.5 if action.startswith("bounces") else 0.58
        eye_y = target_y + 0.58
        if action.endswith(" around"):
            eye_y = 2.1
        if action.startswith("stands ") and plan.relations:
            target_y = eye_y = 0.7
        x = aim = 0.0
        z = 6.0
        mode = plan.camera
        sign = -1 if mode.endswith("left") else 1
        if mode == "tracking":
            x = aim = objects[0].center[0]
            target_y = objects[0].center[1]
            if len(objects) == 3:
                # A longer follow distance reduces edge stretch for the two
                # foreground objects. Pan partly instead of translating fully.
                z = 12.0
                x = 0.5 * aim
        elif mode == "orbit":
            theta = (u - 0.5) * math.pi * 1.4
            x, z, eye_y = 4.2 * math.sin(theta), 4.2 * math.cos(theta), 2.25
        elif mode.startswith("dolly"):
            z = 7.5 - 3 * (u if mode.endswith("in") else 1 - u)
        elif mode.startswith("pan"):
            aim = sign * (1.25 * u - 0.625)
        elif mode.startswith("truck"):
            span = 4.8 if "directly" in action else 1.25
            x = aim = sign * (span * u - span / 2)
        elif mode.startswith("three-quarter"):
            # Rotate the camera around its aim point, preserving world-space paths.
            azimuth, elevation = math.radians(38), math.radians(24)
            horizontal = 6 * math.cos(elevation)
            x = sign * horizontal * math.sin(azimuth)
            z = horizontal * math.cos(azimuth)
            eye_y = target_y + 6 * math.sin(elevation)
        focus_z = objects[0].center[2] if mode == "tracking" and action.endswith(" around") else 0
        yield Camera((x, eye_y, z), (aim, target_y, focus_z)), objects


def timeline(plan, controller=None, *, aspect=1.0):
    """Switch synchronised full-take views without resetting the action clock."""
    if not plan.cuts:
        yield from single_view(plan, controller, aspect=aspect)
        return
    views = {}
    for index in range(plan.frames):
        view = plan.view_at(index)
        key = (view.camera, view.camera_windows)
        if key not in views:
            views[key] = list(single_view(view, controller, aspect=aspect))
        yield views[key][index]


def single_view(plan, controller=None, *, aspect=1.0):
    """Choose one lens for the whole take, retaining a 3% border on each side."""
    if not math.isfinite(aspect) or aspect <= 0:
        raise ValueError("Expected a finite positive aspect ratio")
    frames = list(unframed(plan, controller))
    # The earliest impact gives the longest post-contact travel. Frame it
    # alongside the requested timing so retakes preserve magnification.
    framing = frames
    if plan.impact is not None and plan.impact != IMPACT_FRAMES.start:
        framing = frames + list(unframed(replace(plan, impact=IMPACT_FRAMES.start)))
    eyes = np.array([cam.eye for cam, _ in framing])
    forward = np.array([cam.target for cam, _ in framing]) - eyes
    forward /= np.linalg.norm(forward, axis=1, keepdims=True)
    right = np.cross(forward, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right, axis=1, keepdims=True)
    up = np.cross(right, forward)
    basis = np.stack((right, up, forward), axis=1)
    # Axis-aligned bounding boxes are conservative for all upright script primitives.
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)])
    lens = 42.0
    for j in range(len(plan.objects)):
        cast = [objects[j] for _, objects in framing]
        centers = np.array([o.center for o in cast]) - eyes
        scales = np.array([o.radius for o in cast])
        delta = centers[:, None, :] + scales[:, None, None] * corners
        if plan.rebound is not None and plan.camera not in ("tracking", "smooth tracking"):
            # Frame the same full travel envelope for all controlled takes.
            # Keep the lens independent of peak height and impact timing.
            r = cast[0].radius
            envelope = np.array([[x, y, 0] for x in (-1.47, 1.47) for y in (r, 2.8)])
            bounds = (envelope[:, None, :] + r * corners).reshape(-1, 3)
            delta = np.concatenate((delta, bounds[None, :, :] - eyes[:, None, :]), axis=1)
        projected = delta @ basis.transpose(0, 2, 1)
        if projected[:, :, 2].min() <= 0:
            raise ValueError("Object crosses camera near plane")
        # The camera uses a vertical field of view. Horizontal space grows
        # with aspect ratio, while the vertical bound remains unchanged.
        projected[:, :, 0] /= aspect
        slope = np.abs(projected[:, :, :2] / projected[:, :, 2:]).max()
        lens = max(lens, math.degrees(2 * math.atan(slope / 0.94)))
    for cam, objects in frames:
        yield replace(cam, fov=lens), objects


RESOLUTIONS = {"256x256": (256, 256), "512x288": (512, 288), "832x480": (832, 480)}


def metal_finishes(objects, reflection, roughness, shading):
    named = any(o.roughness is not None for o in objects)
    if reflection is None:
        if named or roughness is not None:
            raise ValueError("Metal roughness requires --reflection")
        return shading
    from reflection import MetalResponse

    if not any(o.material == "metal" for o in objects):
        raise ValueError("Use --reflection with a metal object")
    if not named:
        return MetalResponse(reflection, roughness, shading)
    if roughness is not None:
        raise ValueError("Choose named metal finishes or global --roughness")
    return {
        o.identity: MetalResponse(reflection, o.roughness, shading)
        if o.roughness is not None
        else shading
        for o in objects
    }


def validate_blur(plan):
    if plan.action.startswith("stands") and not any(
        mode.startswith(MOVING_VIEWS) for _, mode in ((1, plan.camera), *plan.cuts)
    ):
        raise ValueError("Motion blur requires a moving subject or camera")


def shutter_samples(plan, index, cam, count=5, controller=None):
    """Uniform midpoint samples over half a frame. Stay in the current cut."""
    validate_blur(plan)
    if count < 1 or count % 2 == 0:
        raise ValueError("Use an odd positive shutter sample count")
    if not 0 <= index < plan.frames:
        raise IndexError(index)
    if index in (0, plan.frames - 1):
        return
    times = [index + j / (2 * count) for j in range(-(count // 2), count // 2 + 1) if j]
    poses = unframed(plan.view_at(index), controller, times=times)
    for t, (view, objects) in zip(times, poses, strict=True):
        yield t, replace(view, fov=cam.fov), objects


def expose(model, plan, index, cam, center, options, count=5, controller=None):
    # Keep the primary ID, depth and visibility measurements at shutter centre.
    result = center
    total = 1
    for t, view, cast in shutter_samples(plan, index, cam, count, controller):
        sample = render(model, view, cast, light=plan.light_at(t), **options)[0]
        result = result + sample
        total += 1
    return result / total


def focused_exposure(
    model,
    plan,
    index,
    cam,
    objects,
    options,
    controller,
    focus,
    aperture,
    motion_blur,
    preview=False,
):
    times = [(index, cam, objects)]
    if motion_blur:
        times.extend(shutter_samples(plan, index, cam, controller=controller))
    # Interleave opposed point pairs across shutter times to keep each
    # sub-exposure centred without multiplying the two sample budgets.
    count = lens.SAMPLES if len(times) == 1 else 4 * len(times)
    offsets = list(lens.disk(aperture, count))
    total = None
    for j, (t, view, cast) in enumerate(times):
        points = [xy for k, xy in enumerate(offsets) if (k // 2) % len(times) == j]
        depth = lens.distance(view, cast, focus, plan.focus_time(t))
        rgb = lens.integrate(model, view, cast, plan.light_at(t), options, depth, points, preview)
        total = rgb if total is None else total + rgb
    return total / len(times), count


def export(
    model,
    prompt,
    out,
    *,
    response=None,
    quality="baseline",
    buffers=False,
    resolution="256x256",
    framing="square",
    controller=None,
    object_shadows=False,
    object_reflections=False,
    ambient=None,
    spin=False,
    floor=None,
    environment=None,
    motion_blur=False,
    focus=None,
    aperture=None,
    lens_preview=False,
    texture=None,
    reflection=None,
    roughness=None,
):
    width, height = RESOLUTIONS[resolution]
    if framing not in ("square", "fit"):
        raise ValueError("Expected square or fit framing")
    plan = parse(prompt, spin=spin)
    focus = plan.resolve_focus(focus)
    floor, environment = plan.stage_settings(floor, environment)
    lens.validate_focus(plan, focus, aperture, lens_preview)
    if lens_preview and quality != "studio":
        raise ValueError("Lens preview requires studio quality")
    if focus and aperture is None:
        aperture = lens.DEFAULT_RADIUS
    if motion_blur:
        validate_blur(plan)
    if texture is not None:
        from grain import WoodResponse

        if not any(o.material == "wood" for o in plan.objects):
            raise ValueError("Use --texture with a wooden object")
        shading = WoodResponse(texture, response)
    else:
        shading = response
    if reflection is not None and getattr(reflection, "environment_name", "studio") != environment:
        raise ValueError("Rough reflection checkpoint does not match the environment")
    if environment != "studio":
        shading = EnvironmentResponse(shading, environment)
    shading = metal_finishes(plan.objects, reflection, roughness, shading)
    if object_shadows and quality != "studio":
        raise ValueError("Use --quality studio with --object-shadows")
    if quality not in ("baseline", "fast", "studio"):
        raise ValueError("Expected baseline, fast or studio")
    if (
        quality == "baseline"
        and (len(plan.objects) > 1 or floor is not None)
        and any(o.material == "glass" for o in plan.objects)
    ):
        raise ValueError(
            "Use --quality fast or studio for a glass pair or glass over a textured floor"
        )
    if quality != "baseline":
        valid_fit(model)
    factor = 2 if quality == "studio" else 1
    frames = []
    metadata = []
    shots = list(timeline(plan, controller, aspect=width / height if framing == "fit" else 1))
    counts = []
    ranges, instances = [], []
    options = dict(
        size=(width * factor, height * factor),
        response=shading,
        fast=quality != "baseline",
        shadows=quality == "studio",
        object_shadows=object_shadows,
        object_reflections=object_reflections,
        ambient=ambient,
        ground=Ground(floor, next(model.parameters()).device) if floor is not None else None,
    )
    if plan.sweep:
        # Fixed geometry still changes colour and shadow under a travelling key.
        outputs = (
            render(model, cam, objects, light=plan.light_at(i), **options)
            for i, (cam, objects) in enumerate(shots)
        )
    else:
        outputs = render_sequence(model, shots, light=plan.light, **options)
    for i, ((cam, objects), (rgb, ids, depth)) in enumerate(zip(shots, outputs, strict=True)):
        if focus:
            rgb, lens_count = focused_exposure(
                model,
                plan,
                i,
                cam,
                objects,
                options,
                controller,
                focus,
                aperture,
                motion_blur,
                lens_preview,
            )
        elif motion_blur:
            rgb = expose(model, plan, i, cam, rgb, options, controller=controller)
        if buffers:
            if factor > 1:
                # Pixel centres are between the four studio subrays. Trace them
                # explicitly so foreground and background depths never average.
                _, labels, depth = render(
                    model, cam, objects, (width, height), plan.light_at(i), fast=True
                )
            else:
                labels = ids
            ranges.append(depth)
            instances.append(labels.byte())
        if factor > 1:
            rgb = rgb.view(height, factor, width, factor, 3).mean((1, 3))
        if plan.look:
            rgb = apply_grade(rgb, plan.look["preset"])
        frames.append(rgb)
        counts.append(torch.stack([(ids == o.identity).sum() for o in objects]))
        metadata.append(
            dict(
                camera=asdict(cam),
                **(
                    dict(
                        focus_distance=lens.distance(cam, objects, focus, plan.focus_time(i)),
                        lens_samples=lens_count,
                    )
                    if focus
                    else {}
                ),
                objects=[{k: v for k, v in asdict(o).items() if v is not None} for o in objects],
                **({"light": plan.light_at(i)} if plan.sweep else {}),
            )
        )
    out.parent.mkdir(exist_ok=True, parents=True)
    video = torch.stack(frames).mul(255).round().byte().cpu().numpy()
    for row, sizes in zip(metadata, torch.stack(counts).tolist(), strict=True):
        row["visible_pixels"] = [round(n / factor**2) for n in sizes]
    io.mimwrite(out, video, fps=16, codec="libx264", quality=9)
    # Floor and environment names such as slate and sunset can also be colours.
    discoveries = {w: DISCOVERIES[w] for w in plan.discovery_names}
    if buffers:
        labels = torch.stack(instances)
        if object_reflections:
            save_guard(out, non_spherical_metal(labels, plan.objects))
        np.savez_compressed(
            out.with_suffix(".npz"),
            range_world=torch.stack(ranges).cpu().numpy(),
            instance_id=labels.cpu().numpy(),
        )
    out.with_suffix(".json").write_text(
        json.dumps(
            dict(
                prompt=prompt,
                frames=metadata,
                light=plan.light,
                **(dict(light_frames=plan.light_window) if plan.light_window else {}),
                neural_response=response is not None,
                **({"neural_wood": True} if texture is not None else {}),
                **({"metal_roughness": roughness} if roughness is not None else {}),
                quality=quality,
                **(dict(spin=True) if spin else {}),
                **(dict(floor=floor) if floor else {}),
                **(dict(environment=environment) if environment != "studio" else {}),
                **(dict(ambient=True) if ambient is not None else {}),
                **(dict(focus=focus, aperture=aperture) if focus else {}),
                **(dict(focus_frames=plan.focus_window) if plan.focus_window else {}),
                **(dict(lens_preview=True) if lens_preview else {}),
                **({"object_shadows": True} if object_shadows else {}),
                **({"object_reflections": True} if object_reflections else {}),
                **(
                    {"motion_blur": dict(samples=5, shutter_degrees=180, sharp_endpoints=True)}
                    if motion_blur
                    else {}
                ),
                **(
                    {"camera_schedule": plan.schedule()} if plan.cuts or plan.camera_windows else {}
                ),
                **({"look": plan.look} if plan.look else {}),
                **({"easing": plan.easing} if plan.easing != "linear" else {}),
                **({"pause_frames": plan.pause} if plan.pause else {}),
                **({"impact_frame": plan.impact} if plan.impact else {}),
                **(
                    {
                        "rebound": dict(
                            peak_fraction=plan.rebound, travel=2.9, learned=controller is not None
                        )
                    }
                    if plan.rebound is not None
                    else {}
                ),
                **({"resolution": resolution} if width != height else {}),
                **({"framing": framing} if framing != "square" else {}),
                **({"discoveries": discoveries} if discoveries else {}),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    lens.arguments(p)
    p.add_argument(
        "--spin",
        action="store_true",
        help="Rotate wooden spheres during bounces and collisions",
    )
    p.add_argument("--floor", choices=FLOORS)
    p.add_argument("--environment", choices=MAPS, help="Reflection lighting only")
    p.add_argument("--ambient", type=Path, help="Use learned floor occlusion in studio quality")
    p.add_argument("weights", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("prompt")
    p.add_argument("--response", type=Path, help="Optional learned opaque material weights")
    p.add_argument("--texture", type=Path, help="Optional learned wood grain weights")
    p.add_argument(
        "--reflection", type=Path, help="Rough reflection weights for the selected environment"
    )
    p.add_argument("--roughness", type=float, help="Metal reflection spread, 0.035 to 0.45")
    p.add_argument(
        "--controller", type=Path, help="Optional learned inverse controller for explicit rebounds"
    )
    p.add_argument("--quality", choices=("baseline", "fast", "studio"), default="baseline")
    p.add_argument(
        "--object-shadows",
        action="store_true",
        help="Cast soft shadows between objects in studio mode",
    )
    p.add_argument("--resolution", choices=RESOLUTIONS, default="256x256")
    p.add_argument("--motion-blur", action="store_true", help="Sample movement over half a frame")
    p.add_argument(
        "--object-reflections",
        action="store_true",
        help="Reflect nearby opaque objects in sharp metal, fast or studio only",
    )
    p.add_argument(
        "--framing",
        choices=("square", "fit"),
        default="square",
        help="Keep square composition or fit the full output aspect ratio",
    )
    p.add_argument(
        "--buffers",
        action="store_true",
        help="Export centre-ray range and instance ID arrays beside the video",
    )
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    if args.output.suffix.lower() != ".mp4":
        p.error("Use an MP4 destination")
    args.floor, args.environment = parse(args.prompt, spin=args.spin).stage_settings(
        args.floor, args.environment
    )
    torch.set_num_threads(4)
    response = None
    if args.response:
        from appearance import load_response

        response = load_response(args.response, args.device)
    texture = None
    if args.texture:
        from grain import load_texture

        texture = load_texture(args.texture, args.device)
    reflection = None
    if args.reflection:
        from reflection import load_environment

        reflection = load_environment(args.reflection, args.device, args.environment)
    export(
        load_field(args.weights, args.device),
        args.prompt,
        args.output,
        response=response,
        texture=texture,
        reflection=reflection,
        roughness=args.roughness,
        quality=args.quality,
        object_shadows=args.object_shadows,
        object_reflections=args.object_reflections,
        spin=args.spin,
        floor=args.floor,
        environment=args.environment,
        ambient=load_ambient(args.ambient, args.device) if args.ambient else None,
        motion_blur=args.motion_blur,
        focus=args.focus,
        aperture=args.aperture,
        lens_preview=args.lens_preview,
        buffers=args.buffers,
        resolution=args.resolution,
        framing=args.framing,
        controller=load_controller(args.controller) if args.controller else None,
    )
