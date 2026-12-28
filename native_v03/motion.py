"""Deterministic two-dimensional sphere dynamics for a fixed-depth studio."""

from dataclasses import dataclass, replace
import math

IMPACT_FRAMES = range(13, 26)


@dataclass
class Ball:
    x: float
    y: float
    vx: float
    vy: float
    radius: float = 0.25
    mass: float = 1.0

    def __post_init__(self):
        if not all(map(math.isfinite, vars(self).values())) or min(self.radius, self.mass) <= 0:
            raise ValueError("Use finite parameters and positive radius and mass.")


def contact(a, b, restitution):
    """Resolve overlap along the contact normal with an inelastic normal impulse."""
    dx, dy = b.x - a.x, b.y - a.y
    dist = math.hypot(dx, dy)
    overlap = a.radius + b.radius - dist
    if overlap < 0:
        return
    nx, ny = (dx / dist, dy / dist) if dist else (1.0, 0.0)
    approach = (b.vx - a.vx) * nx + (b.vy - a.vy) * ny
    inv = 1 / a.mass + 1 / b.mass
    impulse = -(1 + restitution) * min(0.0, approach) / inv
    for body, sign in [(a, -1), (b, 1)]:
        weight = sign / body.mass
        body.x += nx * overlap * weight / inv
        body.y += ny * overlap * weight / inv
        body.vx += nx * impulse * weight
        body.vy += ny * impulse * weight


def staged_collision(left, right, frame=17):
    """Slide two equal-density spheres to contact on a one-based frame at 16 fps."""
    if type(frame) is not int or frame not in IMPACT_FRAMES:
        raise ValueError("Choose an impact frame from 13 to 25")
    if not all(math.isfinite(r) and r > 0 for r in (left, right)):
        raise ValueError("Expected two finite positive radii")
    gravity, friction, restitution = 9.81, 0.02, 0.79
    # The centres differ in height, so the horizontal half-gap is sqrt(r1*r2).
    gap = math.sqrt(left * right)
    braking = gravity * friction
    seconds = (frame - 1) / 16
    speed = (1.45 - gap) / seconds + braking * seconds / 2
    arrival = speed - braking * seconds
    if arrival <= 0:
        raise ValueError("The spheres would stop before contact")
    approach = simulate(
        [Ball(-1.45, left, speed, 0, left, left**3), Ball(1.45, right, -speed, 0, right, right**3)],
        frames=frame - 1,
        friction=friction,
        gravity=gravity,
        restitution=restitution,
    )
    a = Ball(-gap, left, arrival, 0, left, left**3)
    b = Ball(gap, right, -arrival, 0, right, right**3)
    nx, ny = 2 * gap / (left + right), (right - left) / (left + right)
    # The smaller sphere cannot move down. The ground supplies that vertical
    # impulse, leaving only its horizontal inverse mass in the normal direction.
    inv = nx**2 * (1 / a.mass + 1 / b.mass) + ny**2 / max(a.mass, b.mass)
    impulse = (1 + restitution) * (a.vx - b.vx) * nx / inv
    a.vx -= impulse * nx / a.mass
    b.vx += impulse * nx / b.mass
    a.vy = max(0.0, -impulse * ny / a.mass)
    b.vy = max(0.0, impulse * ny / b.mass)
    return approach + simulate(
        [a, b], frames=33 - frame, friction=friction, gravity=gravity, restitution=restitution
    )


def floor_step(b, dt, g, e, mu):
    # Solve y(t)=radius before applying the rebound. Low speed contacts settle.
    h = max(0.0, b.y - b.radius)
    if h + b.vy * dt - 0.5 * g * dt * dt > 0:
        b.x += b.vx * dt
        b.y = b.radius + h + b.vy * dt - 0.5 * g * dt * dt
        b.vy -= g * dt
        return
    impact = math.sqrt(b.vy * b.vy + 2 * g * h)
    t = min(dt, max(0.0, (b.vy + impact) / g))
    b.x += b.vx * t
    remaining = dt - t
    b.y = b.radius
    b.vy = e * impact
    if b.vy <= g * dt:
        b.vy = 0.0
    braking = mu * (impact + b.vy)
    b.vx = math.copysign(max(0.0, abs(b.vx) - braking), b.vx)
    if b.vy == 0:
        elapsed = min(remaining, abs(b.vx) / (mu * g)) if mu else remaining
        b.x += b.vx * elapsed - math.copysign(0.5 * mu * g * elapsed**2, b.vx)
        b.vx = math.copysign(max(0.0, abs(b.vx) - mu * g * elapsed), b.vx)
    else:
        b.x += b.vx * remaining
        b.y += b.vy * remaining - 0.5 * g * remaining**2
        b.vy -= g * remaining


def sample_state(states, frame, restitution, friction):
    """Advance a copy from the preceding 16 fps state across part of a frame."""
    if not 0 <= frame <= len(states) - 1:
        raise IndexError(frame)
    index = math.floor(frame)
    fraction = frame - index
    if not fraction:
        return states[index]
    return simulate(
        states[index], frames=2, fps=16 / fraction, restitution=restitution, friction=friction
    )[1]


def simulate(initial, frames=32, fps=16, gravity=9.81, restitution=0.72, friction=0.05):
    if not (
        1 <= len(initial) <= 2
        and 0 <= restitution <= 1
        and 0 <= friction <= 1
        and 0 < gravity <= 100
        and fps > 0
        and frames >= 1
    ):
        raise ValueError("Expected one or two balls and valid motion parameters.")
    bodies = [replace(b) for b in initial]
    if any(b.y < b.radius for b in bodies):
        raise ValueError("Initial bodies must be above the floor")
    if len(bodies) == 2:
        a, b = bodies
        if math.hypot(a.x - b.x, a.y - b.y) < a.radius + b.radius - 1e-8:
            raise ValueError("Bodies overlap at start")
    # Bound travel per substep using total available mechanical energy.
    energy = sum(b.mass * (b.vx**2 + b.vy**2 + 2 * gravity * b.y) for b in bodies)
    speed = math.sqrt(energy / min(b.mass for b in bodies))
    sub = max(1, math.ceil(max(240, 8 * speed / min(b.radius for b in bodies)) / fps))
    if sub > 4096:
        raise ValueError("Requested speed or scale exceeds the solver range")
    dt = 1 / (fps * sub)
    result = [[replace(b) for b in bodies]]
    for _ in range(frames - 1):
        for _ in range(sub):
            for b in bodies:
                floor_step(b, dt, gravity, restitution, friction)
            if len(bodies) == 2:
                contact(*bodies, restitution)
                for b in bodies:
                    b.y = max(b.radius, b.y)
        result.append([replace(b) for b in bodies])
    return result
