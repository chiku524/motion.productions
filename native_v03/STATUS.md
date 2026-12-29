# Motion Productions · Native v0.3

**Research status · December 28, 2026**

Use this build for synthetic studio scenes, shot planning and controlled
motion tests. Start at 512×288, review the timing, then render selected
takes at 832×480. Use 256×256 for square composition checks. Keep Wan
available for photoreal scenes. This build has no production integration.

## What runs locally

A restricted English prompt produces a shot plan with stable subject IDs.
The renderer combines neural fields trained from scratch on synthetic
examples with explicit geometry constraints, dynamics, camera paths and
optics. Prompt parsing, collision rules and camera cuts are programmed.
The learned components include shape parameters, surface appearance,
a rebound controller and separate observers that analyse decoded video.
Training used no Wan weights or adapters.

The scene vocabulary covers spheres, cubes, cylinders and cones, up to
three subjects in supported arrangements, and one glass object. It supports
rolling, bouncing, timed contact, pauses, occlusion and timed camera,
lighting and focus moves. It does not model people, open environments
or unrestricted language. Reflections and refraction are approximations.

## Watch and verify

The extracted kit opens with START.md. Its 16-second reel shows eight
new briefs. Use the offline timeline to check subject motion, cuts, focus
and visibility before a full render. The draft uses reduced shading and
omits blur. It reports planned focus separately. Recorded mode shows the
decoded clip. Keep the JSON and NPZ sidecars with each buffered take.

| Size | Mean seconds per verified take | Peak allocated GPU memory | Mean RGB error relative to 832×480 |
|---|---:|---:|---:|
| 256×256 | 1.90 | 282 MiB | 1.49 |
| 512×288 | 3.00 | 587 MiB | 1.16 |
| 832×480 | 7.24 | 1,527 MiB | Reference |

A second run of the eight briefs at each size matched the original
decoded pixels, IDs and range arrays in all 24 takes on one RTX 5060 Ti
with PyTorch 2.11.0 and CUDA 12.8. Each take spans 32 frames at 16 fps.
Time includes checkpoint loading, rendering, encoding and local checks.
GPU memory is the largest PyTorch allocation peak, excluding other
processes and driver overhead. These are single-run measurements per
brief. No artistic acceptance rate or cross-device guarantee is implied.

The colour comparison aligns rays using both camera fields of view,
then samples the smaller videos at corresponding locations. It covers
4,895,167 shared interior foreground samples on the 0–255 RGB scale.
The wide preview was closer to the 832×480 render on all eight scenes.
This measures agreement with a larger render of the same synthetic scene.

## How to interpret the results

- Both v0.2 and v0.3 passed ten common direction, bounce and contact
  checks. v0.3 adds perspective and more controls at a higher render cost.
- The timeline's visible/hidden labels matched 4,512 subject-frames
  across the acceptance and occlusion sets after checking tiny silhouettes
  on the studio sampling grid. These labels use renderer state.
- The RGB shape observer recognised 33 of 54 returns within three
  scorable frames in the occlusion study. It does not recover identities
  through arbitrary occlusions. Keep ordinary temporal voting as the
  general option. Multiscale processing helped metal but hurt some glass.
- Surface vectors follow physical points. Reflections, transparency,
  focus and changing illumination can cause image features to move
  differently. Do not use RGB agreement alone to accept a shot.

## Follow-up tests

For a fixed camera and one moving subject behind an opaque obstacle,
`--temporal --stationary` improved three-frame recognition from 10/18 to
14/18 in six new scenes at three sizes. Use ordinary temporal votes for
mixed scenes, including glass. See [return tests](RETURNS.md) for the
neural trials, limitations and reproduction commands. The [private footage
pilot](FOOTAGE.md) describes how to record and review a real-world set.
No real footage was used to train these models.

## Next decision

Keep the native branch separate. Before starting real-footage training,
establish permitted use and provenance, split evaluation by shoot, and
reserve new briefs for a blind comparison. Score brief fidelity, motion,
appearance and cost including retries. The present synthetic tests do
not establish parity with a general video generator.
