import unittest
import math
from itertools import product
from motion import (
    Ball,
    SpinningBall,
    IMPACT_FRAMES,
    contact,
    simulate,
    staged_collision,
    sample_state,
)


class Dynamics(unittest.TestCase):
    def test_spinning_impacts(self):
        for left, right, frame in product(
            (0.25, 0.32, 0.42, 0.66), (0.25, 0.32, 0.42, 0.66), IMPACT_FRAMES
        ):
            seq = staged_collision(left, right, frame, spin=True)
            a, b = seq[frame - 1]
            self.assertAlmostEqual(math.hypot(b.x - a.x, b.y - a.y), left + right)
            # Independent advance to contact without any inter-body impulse.
            u, v = seq[0]
            arrivals = [simulate([ball], frames=frame, friction=0.02)[-1][0] for ball in (u, v)]
            for actual, expected in zip((a, b), arrivals, strict=True):
                self.assertAlmostEqual(actual.x, expected.x)
                self.assertAlmostEqual(actual.angle, expected.angle)
                self.assertAlmostEqual(actual.omega, expected.omega)
            self.assertAlmostEqual(
                a.vx * a.mass + b.vx * b.mass, sum(s.mass * s.vx for s in arrivals)
            )
            energy = math.inf
            for i, (a, b) in enumerate(seq):
                current = sum(
                    s.mass * (s.vx**2 + s.vy**2 + 0.4 * (s.radius * s.omega) ** 2 + 2 * 9.81 * s.y)
                    for s in (a, b)
                )
                self.assertLessEqual(current, energy + 1e-8)
                energy = current
                if i != frame - 1:
                    self.assertGreater(math.hypot(b.x - a.x, b.y - a.y), left + right)

    def test_contact_spin(self):
        # Drop one metre at g=8. At t=.5 a rebound with e=.5 supplies
        # normal impulse/mass 6. Friction 0.02 removes 0.12 m/s.
        b = SpinningBall(0, 1.25, 1, 0)
        states = simulate([b], frames=13, fps=16, gravity=8, friction=0.02, restitution=0.5)
        for i, (s,) in enumerate(states):
            since = max(0, i / 16 - 0.5)
            self.assertAlmostEqual(s.angle, -1.2 * since)
            self.assertAlmostEqual(s.x, i / 16 - 0.12 * since)
        self.assertAlmostEqual(states[-1][0].omega, -1.2)
        self.assertEqual(b.angle, 0)

    def test_transition_to_rolling(self):
        for direction in (-1, 1):
            b = SpinningBall(0, 0.25, direction * 3.5, 0)
            # Sliding for one second at unit deceleration, then rolling.
            s = simulate([b], frames=33, fps=16, gravity=10, friction=0.1)[-1][0]
            self.assertAlmostEqual(s.vx, direction * 2.5)
            self.assertAlmostEqual(s.x, direction * 5.5)
            self.assertAlmostEqual(s.angle, -direction * 15)
            self.assertAlmostEqual(s.vx + s.radius * s.omega, 0)

    def test_spin_energy(self):
        for mu, omega in product((0, 0.012, 0.22, 1), (-12, 0, 18)):
            initial = SpinningBall(0, 2.8, 1.65, 0, omega=omega)
            last = math.inf
            for (s,) in simulate([initial], frames=128, friction=mu):
                e = s.vx**2 + s.vy**2 + 0.4 * (s.radius * s.omega) ** 2 + 2 * 9.81 * s.y
                self.assertLessEqual(e, last + 1e-9)
                self.assertGreaterEqual(s.y, s.radius)
                if not mu:
                    self.assertAlmostEqual(s.omega, omega)
                last = e

    def test_subframe_bounce(self):
        for r, e in product((0.25, 0.30, 0.42, 0.66), (0.36, 0.5, 0.72, 0.94)):
            states = simulate([Ball(-1.45, 2.8, 1.6, 0, r)], friction=0.012, restitution=e)
            time = math.sqrt(2 * (2.8 - r) / 9.81)
            frame = math.floor(16 * time)
            for k in (0.1, 0.2, 0.8, 0.9):
                t = frame + k
                b = sample_state(states, t, e, 0.012)[0]
                dt = t / 16 - time
                truth = (
                    2.8 - 9.81 * 0.5 * (t / 16) ** 2
                    if dt < 0
                    else r + e * 9.81 * time * dt - 0.5 * 9.81 * dt**2
                )
                self.assertAlmostEqual(b.y, truth, places=10)
                self.assertGreaterEqual(b.y, r)

    def test_subframe_impulse(self):
        for r, s, frame in product(
            (0.25, 0.32, 0.42, 0.66), (0.25, 0.32, 0.42, 0.66), IMPACT_FRAMES
        ):
            series = staged_collision(r, s, frame)
            for offset in (-0.2, -0.1, 0.1, 0.2):
                t = frame - 1 + offset
                a, b = sample_state(series, t, 0.79, 0.02)
                self.assertGreaterEqual(min(a.y - r, b.y - s), 0)
                self.assertGreaterEqual(math.hypot(a.x - b.x, a.y - b.y), r + s - 1e-8)
                if offset < 0:
                    seconds = t / 16
                    self.assertAlmostEqual(
                        a.x, -1.45 + series[0][0].vx * seconds - 0.5 * 9.81 * 0.02 * seconds**2
                    )
                else:
                    self.assertGreater(b.vx - a.vx, 0)

    def test_floor_constrained_impact(self):
        for r, s, frame in product(
            (0.25, 0.32, 0.42, 0.66), (0.25, 0.32, 0.42, 0.66), IMPACT_FRAMES
        ):
            pairs = staged_collision(r, s, frame)
            self.assertEqual(len(pairs), 32)
            first, second = pairs[0]
            a, b = pairs[frame - 1]
            t = (frame - 1) / 16
            speed = first.vx - 0.02 * 9.81 * t
            self.assertAlmostEqual(first.x + t * (speed + first.vx) / 2, a.x)
            self.assertAlmostEqual(second.x - t * (speed + first.vx) / 2, b.x)
            nx, ny = (b.x - a.x) / (r + s), (b.y - a.y) / (r + s)
            self.assertAlmostEqual((b.vx - a.vx) * nx + (b.vy - a.vy) * ny, 0.79 * 2 * speed * nx)
            self.assertAlmostEqual(a.mass * a.vx + b.mass * b.vx, (a.mass - b.mass) * speed)
            self.assertLess(
                sum(x.mass * (x.vx**2 + x.vy**2) for x in (a, b)), (a.mass + b.mass) * speed**2
            )
            self.assertEqual((a if r < s else b).vy, 0)
            for i, (a, b) in enumerate(pairs):
                self.assertGreaterEqual(min(a.y - r, b.y - s), 0)
                gap = math.hypot(a.x - b.x, a.y - b.y) - r - s
                if i == frame - 1:
                    self.assertAlmostEqual(gap, 0)
                else:
                    self.assertGreater(gap, 0)

    def test_ballistic(self):
        for g in [3.71, 9.81]:
            frames = simulate([Ball(0, 2, 1, 0)], frames=11, fps=20, gravity=g)
            b = frames[-1][0]
            self.assertAlmostEqual(b.y, 2 - 0.125 * g)
            self.assertAlmostEqual(b.x, 0.5)

    def test_bounce(self):
        # g=8, h=1 -> exact contact at .5 seconds. Height ratio equals e squared.
        for e in [0.25, 0.5, 0.75, 1.0]:
            frames = simulate([Ball(0, 1.25, 0, 0)], fps=80, frames=81, gravity=8, restitution=e)
            self.assertAlmostEqual(frames[40 + int(e * 40)][0].y - 0.25, e**2, places=5)

    def test_slide(self):
        frames = simulate([Ball(0, 0.25, 1, 0)], gravity=10, friction=0.2)
        self.assertAlmostEqual(frames[-1][0].vx, 0)
        self.assertAlmostEqual(frames[-1][0].x, 0.25)

    def test_unequal(self):
        a, b = Ball(0, 0.25, 2, 1, mass=2), Ball(0.5, 0.25, -1, 2)
        contact(a, b, 0.5)
        self.assertAlmostEqual(2 * a.vx + b.vx, 3)
        self.assertAlmostEqual(b.vx - a.vx, 1.5)
        self.assertEqual((a.vy, b.vy), (1, 2))

    def test_fast_collision(self):
        frames = simulate(
            [Ball(-1, 0.25, 20, 0), Ball(1, 0.25, -20, 0)],
            frames=5,
            fps=10,
            friction=0,
            restitution=1,
        )
        for a, b in frames:
            self.assertLessEqual(a.x + 0.5, b.x + 0.000001)
        self.assertAlmostEqual(frames[-1][0].vx, -20)

    def test_invalid(self):
        for args in [dict(gravity=0), dict(restitution=1.2), dict(friction=-1)]:
            with self.assertRaises(ValueError):
                simulate([Ball(0, 1, 0, 0)], **args)


if __name__ == "__main__":
    unittest.main()
