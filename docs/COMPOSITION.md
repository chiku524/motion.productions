# Directed groups

The production Python planner builds a shared timeline for two to six individually colored balls, circles, spheres, boxes, cubes, squares or blocks. Name each color immediately before its subject. A registry color ID and shape identify an actor across clauses. An unqualified later action can continue the most recent actor. The planner warns about ambiguous duplicates and unsupported timing. It does not distinguish identical unnamed copies.

* “A red ball moves right, then at 1.5 seconds a blue ball moves right.” The second actor waits in its own lane. Without a time, then splits the interval evenly.
* “An orange ball bounces twice while a purple cube slides left.” Each actor has separate keyframes. Multiple bounce contacts share the sound timeline.
* “A red ball hits a blue ball with an impact sound. Fixed camera.” Equal masses transfer horizontal velocity at contact. Impact audio is scheduled at the same instant. “Silent” removes the events.
* “A red ball passes behind a blue block.” The layer order determines which subject is visible at the crossing. Try “in front of”, “follows”, “above”, “below”, “left of” or “right of”.

The procedural preview exposes actions in seconds, subject IDs, color bindings, depth ordering, poses and audio events. The group path holds a single fixed shot. Relationships are explicit instructions. Free trajectories do not implicitly collide, and complex chains, moving cameras and arbitrary natural-language references need further work.

The independent verifier decodes the MP4 and tracks two balls with distinct saturated primitive hues. For collisions it checks closest approach, motion transfer and requested impact timing. For horizontal moves, slides and rolls it checks direction and timing. Use “then” for a midpoint handoff, “then at 0.6 seconds” for an explicit time, or “while” for simultaneous movement.

For “a red ball passes behind a blue ball” it checks which color disappears and returns as the red ball changes sides. Try “in front of” to reverse the expected depth order. The [measurement limits](OUTPUT_VERIFICATION.md#depth-order-during-a-pass) cover this two-ball case. Other group instructions can still produce unsupported checks. Run `python -m pytest tests/test_composition.py tests/test_verification.py` to test overlap, separate identities, timing, motion transfer and reversed roles.
