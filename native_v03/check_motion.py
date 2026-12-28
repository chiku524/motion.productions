import unittest
from motion import Ball, contact, simulate


class Dynamics(unittest.TestCase):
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
