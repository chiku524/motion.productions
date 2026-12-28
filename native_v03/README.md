# Native v0.3 • 3D geometry experiment

Read the [current capabilities and measured limits](STATUS.md) for the
latest results. The sections below preserve the development sequence,
including earlier checkpoints and experiments that were set aside.

Standalone synthetic reference and independent scratch-trained implicit field. Run from
this folder with PyTorch 2.6+, imageio and imageio-ffmpeg. No external data or model weights.

```sh
python check_geometry.py
python geometry.py ../output/native-v03
python learn.py ../output/native-v03/field
python validate.py ../output/native-v03/field
```

Use a fresh training directory. To continue an interrupted run after step 500 repeat
the training command with --resume. Use the same step count and device. Load only
trusted local checkpoints. CUDA is selected if available.

For a single command with automatic checkpoint selection, see
[the research kit quickstart](QUICKSTART.md). From a source checkout,
pass --weights pointing to your trusted native-v03 output directory.
Checkpoints are local research artifacts and are excluded from git.

The analytic reference traces zero sets of four conservative fields. A shared network
maps reflection-symmetric coordinate features to four signed values. Training samples
4,096 positions per step from the cube [-1.6,1.6]^3 and gives extra weight to the
surface region. After 5,000 updates, reloading the weights and classifying 131,072
held-out positions produced occupancy IoU of 99.46% (sphere), 98.70% (cube),
99.08% (cylinder) and 97.42% (cone).

views.mp4 pairs analytic surfaces above learned surfaces. The validation samples
24 poses per shape at 96 × 96 with a shared orthographic camera and directional light.
Mean silhouette IoU was 99.92%, 95.97%, 97.92% and 94.98% respectively. Depth MAE
on shared foreground was 0.00283, 0.00780, 0.00536 and 0.01058 in object coordinates.
Thin silhouettes may be missed by the sample spacing. Cube edges and the cone apex
are visibly softened. This experiment learns geometry only. Camera angles and lighting
are prescribed. v0.2 remains the separate motion and prompt benchmark.

## Edge refinement and procedural surfaces

The baseline commands above still load the original field. Use --coarse with validate.py
for the original 65-sample evaluation. By default the renderer now refines misses near
each ray's minimum to preserve thin edges, then bisects the first surface crossing.

```sh
python learn.py ../output/native-v03/edges2 --piecewise --steps 8000
python validate.py ../output/native-v03/edges2
python validate.py ../output/native-v03/edges2 --holdout
python validate.py ../output/native-v03/field --holdout
python check_studio.py ../output/native-v03/edges2/geometry.pt
python materials.py ../output/native-v03/edges2
```

The compact field learns 17 scales and offsets for a fixed family of intersecting
constraints. Its geometry prior supplies symmetry, radial terms and the intersection
topology. A first trial produced 43.58% cube occupancy IoU because some randomly
initialised faces never won the max operation. Overlapping initial constraint ranges
and 8,000 updates raised cube occupancy IoU to 99.99%. This is a specialised fit.

The same refined sampler on both checkpoints gave the following results for 24
random rotations per shape (seed 67220, independent of the regular camera sweep).
Depth is measured on shared foreground in object coordinates. The original reference
uses finite marching steps, so it too can miss grazing rays.

| Shape | Baseline silhouette IoU | Piecewise IoU | Baseline depth MAE | Piecewise depth MAE |
| --- | ---: | ---: | ---: | ---: |
| Sphere | 99.93% | 100.00% | .00285 | .00014 |
| Cube | 95.92% | 99.59% | .00754 | .00021 |
| Cylinder | 97.85% | 99.83% | .00525 | .00014 |
| Cone | 94.68% | 99.64% | .00976 | .00017 |

studio.mp4 uses the fitted geometry and five explicit shaders, left to right:
rubber, plastic, metal, glass and wood. Rows show sphere, cube, cylinder and cone.
The simulated studio has directional lighting, stylised reflections, single-interface
refraction against a striped background and object-space wood grain. This is an
appearance reference, not a learned material model or a physically accurate glass
simulation. The 32-frame sheet has twenty 128-pixel tiles. CPU checks include a
separate camera pose, changing lights, reflection, transmission and local grain.

## Gravity, impact and floor friction

Run check_motion.py, then motion_demo.py and verify_motion.py with the same
edges2 directory as the studio demo. The deterministic 2D solver integrates
gravity, solves floor impact time, applies restitution and sliding friction,
and handles up to two spheres via normal impulses and bounded substeps. It
does not model spin, complex stacking or arbitrary meshes. Resting contacts
settle below a small velocity threshold. Each 256 × 256 panel uses the learned
sphere as an orthographic sprite. Motion and contact shadows are scripted.

In motion.mp4 the upper panels vary restitution (0.76 vs 0.42). The lower
panels vary friction (0.025 vs 0.105) at matched restitution of 0.76. Initial
tests exposed dark-side segmentation bias and a sphere leaving the shot.
The final composition uses diffuse fill and a lower rebound for both pairs.
On 32 frames per panel at 16 fps the measured colour centroids tracked the
planned centres with 0.52 px mean and 0.78 px maximum error across 192
observations, with no masks touching the image border. This measures visible
tracking on these colours. Six numerical tests cover physics independently.

## Perspective shots

From native_v03, using the trained piecewise field above:

```sh
python check_camera.py ../output/native-v03/edges2/geometry.pt
python check_direct.py
python direct.py ../output/native-v03/edges2/geometry.pt demo.mp4 "A red rubber ball passes behind a cyan cube under light from the right."
python camera_demo.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/camera
python shot_suite.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/directed
python compare_motion.py ../output/native-v02/native-v02.pt ../output/native-v03/edges2/geometry.pt ../output/native-v03/matched
```

Use NumPy alongside the dependencies above. These tools run locally and write
MP4s, shot plans and evaluation data to the chosen destinations. Use new paths
to retain previous results. direct.py defaults to 32 frames at 256 × 256 and 16 fps.
The JSON sidecar records the camera, light, stable instance IDs, motion plan and
visible pixel counts before encoding. Zero visible pixels can indicate occlusion.

The grammar takes a subject and action followed by optional floor,
reflections, key lighting and camera directions. Articles are optional. Use a registry colour from
native_v02/primaries.json or discoveries.json, an optional material and sphere (or ball),
cube, cylinder or cone. The material can precede or follow the colour. Use
rubber (matte), plastic (glossy, default), wood (wooden), metal (metallic)
or glass. Wood uses a coloured stain. Baseline glass is a single-object preview.
Use fast or studio for transmission through one glass object in a pair.

* Actions: stands still, moves left/right, bounces left/right, passes behind,
  passes in front of, collides with. The last three need another noun phrase.
  Bounces and collisions use spheres only. Passes move the first object to the
  right across a stationary second subject. Physics and movement are scripted.
* Light: under light from the left, right or centre.
* Camera: with a fixed camera, with a tracking camera, with an orbit camera,
  with a pan left/right camera, with a truck left/right camera, or with a
  dolly in/out camera. Tracking requires movement. Orbit requires a static
  single subject. Passes allow fixed or tracking cameras only.
  A three-quarter left or right camera supports a single subject,
  two stationary subjects or a collision.
  Use "stands behind" or "stands in front of" for two stationary objects.
  These can use a fixed camera, pan, truck or dolly. Add "directly" after
  "stands" to align them in depth.

Examples:

- A pink metal cylinder stands still with a dolly in camera.
- A red sphere bounces right with a tracking camera.
- An orange wooden cube stands still with an orbit camera.

The camera casts pinhole rays with perspective from world coordinates. A convex
line search and front-root bisection evaluate the fitted field per instance.
Nearest depth determines visibility. The stage uses a world-space floor and
approximate contact shadows. Planning selects one lens per take with margin
from projected bounding boxes. Stable IDs are assigned by the scene plan.
This demonstrates depth ordering and appearance continuity in synthetic shots,
not identity recognition from real footage. The parser is deterministic.

### Decoded video checks

Six camera studies showed near/far lateral displacements of 72.91 and 44.82 px
(maximum deviation from the point approximation 0.42 px), tracking within
0.51 px of centre, 3.10× dolly area growth and a pan of 111.42 px. The red
subject disappeared behind the cube for eight frames and returned with a
0.37% visible area difference. Tests also compare off-axis sphere silhouettes
and ranges to independent ray geometry and reverse instance submission order.

Twelve additional integration shots passed encoded checks. The tracking bounce
stayed within 0.58 px of centre. With a fixed camera the red sphere disappeared
for eight frames behind a cube and stayed visible on the foreground pass.
With a wider tracking lens the cylinder hid it for six frames. The visibility
check uses projected area and decoded-vs-buffer agreement because lens choice
changes apparent size. Some cases only check for movement and correct dimensions.
These examples were used during development.

On ten common instructions (five actions × two light directions), both v0.2
and v0.3 passed 10/10 decoded direction, bounce, contact or overlap checks.
The reel pairs v0.2 on the left with v0.3 on the right. The older output
is repeated spatially and temporally for playback only. At native settings
v0.2 exported ten clips in 0.95 s and v0.3 in 12.70 s on the local GPU,
including encoding and first-call overhead. v0.3 renders eight times the
pixel samples, uses different staging and adds perspective. This test does
not establish a general quality or per-pixel speed ranking.

For a separate 12-shot camera stress set, run:

```sh
python holdout_camera.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/camera_holdout cuda
```

Seed 61528 varies the camera offset, distance, focal angle, light direction and
depth separation. The camera translates parallel to the image plane. The
independent projection for a sphere at horizontal offset X, forward distance Z
and radius r predicts a silhouette centre offset f X Z / (Z² − r²). Across 768
decoded horizontal positions, mean absolute error was 0.31 px and the maximum
was 0.66 px. The nearer sphere travelled farther in all 12 shots. This test
covers these two contrasting spheres, not general recognition. The committed
checks use ordinary Python assertions, so run without optimisation flags.

## Optional learned appearance and studio quality

All paths below are relative to native_v03. Use fresh training and export
destinations if a previous result already exists. The geometry checkpoint
must be a fitted piecewise model from the edges2 run, not the earlier MLP.

```sh
python appearance.py ../output/native-v03/appearance --steps 6000
python check_response.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt
python compare_appearance.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance
python check_surface.py ../output/native-v03/edges2/geometry.pt
python compare_surface.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt sampling.json
python direct.py ../output/native-v03/edges2/geometry.pt glass.mp4 "A red ball passes behind a cyan glass cube under light from the left." --quality studio --response ../output/native-v03/appearance/response.pt
```

direct.py, shot_suite.py and compare_motion.py accept --quality and --response.
Omit --response to retain procedural shading. Baseline remains the default
for replay. Use --quality fast for interactive rendering and --quality studio
for final previews. Neither setting requires the optional neural weights.

* Fast intersects rays directly with the fitted scales and offsets, including
  the learned cone slope and base. It replaces iterative root finding for these
  four primitives only. CPU tests compare depths and silhouettes for 32 poses.
* Studio adds a 13-direction disk light for floor shadows and averages a 2 × 2
  grid per pixel. It keeps the camera still within each frame and never blends
  frames. Visible pixel counts in sidecars are rounded from sample coverage.
* Fast and studio trace glass entry and exit with refractive index 1.5, tint
  along the path and trace to the floor or an opaque neighbour. IDs indicate
  the first surface, even when an object is visible through it. Reflection and
  total internal reflection use the studio map. No caustics, recursive bounces
  or multiple glass bodies. Shadows affect the floor only.

### What the appearance network learns

The 3,228-parameter network learns angular response from 6,000 batches of
4,096 randomly sampled normals, views, lights and colours. It predicts four
coefficients per material for constant, base, studio reflection and tinted
reflection terms. It uses a hand-specified reflection map and angular features.
Targets are the project's synthetic shader, without photographs, Wan weights
or network access. Wood and glass keep their procedural shaders. The network
is a research option for future calibration. The analytic teacher remains
faster and exact for its own synthetic task. To recover interrupted training
repeat the command with --resume on the original device using the same step
count. A 520-step interruption test reproduced uninterrupted weights exactly.

| Finish | Initial sample MAE | Reloaded sample MAE | Rendered foreground MAE | Frame-change MAE |
| --- | ---: | ---: | ---: | ---: |
| Rubber | .1710 | .00055 | .00068 | .00081 |
| Plastic | .3406 | .00105 | .00101 | .00132 |
| Metal | .6449 | .00066 | .00063 | .00086 |

Samples use 65,536 held-out directions and colours before display clamping.
Rendered errors compare 384 frames (three finishes × four shapes × 32 views)
before video encoding. Frame-change MAE compares RGB differences over adjacent
frames on their shared visible foreground. In response.mp4, the reference
is on the left, the learned response in the middle and absolute error at
32× gain on the right. The scores measure imitation of the shader only.

### Sampling and speed

On the local RTX 5060 Ti the mean render time across 128 frames was 28.43 ms
for the iterative baseline, 3.93 ms for fast, 6.72 ms for studio and 8.11 ms
for studio with neural shading. Those numbers exclude encoding. The comparison
uses a warm-up and GPU synchronisation. On moving 128-pixel silhouettes, the
2 × 2 grid reduced mean edge coverage error from .246–.317 to .078–.153 versus
a 4 × 4 reference. Errors in coverage changes fell from .269–.294 to .085–.140.
This measures silhouette sampling, not full-scene temporal consistency.

All 12 original integration shots and all ten paired actions passed in studio
with learned response. The ten v0.3 exports took 3.59 s versus 12.70 s in the
earlier baseline run. On the original 12-camera stress set the mean horizontal
position error was .32 px versus .31 px previously. On a separate 12-shot set
(seed 63823) it was .31 px with .73 px maximum. Replay the latter by adding
--seed 63823 --studio-response ../output/native-v03/appearance/response.pt to
the holdout_camera.py command, using a separate output folder.

## Position, duration and ordered crossings

Try "A small red sphere slowly moves from left to centre" or "A small glossy
red ball slowly passes behind a large cyan cube and in front of a large yellow
cylinder from right to left." In the latter shot the cube is encountered first.
Omitting the second relation repeats the first. Passes span opposite sides.
Use a fixed or tracking camera for a pass. A collision accepts two
spheres of the same or different sizes and also supports three-quarter views.

The local controls.json defines world radii (small, medium, large), horizontal
anchors and durations. For moves and passes, quickly gives 24 frames and slowly
gives 64. The simulator determines bounce and collision timing. The parser and
path planner are deterministic. The learned fields still supply the geometry.

Run from this directory, using fresh output paths as appropriate.

    python check_composition.py
    python composition_suite.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/composition --response ../output/native-v03/appearance/response.pt
    python holdout_composition.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt ../output/native-v03/composition/held

All 12 development and 16 held-out shots passed (568 and 704 decoded frames).
For the same move the three sizes covered 608, 1,688 and 4,264 red pixels.
Slow, default and quick motion measured 21.09, 42.85 and 57.74 pixels/s.
Across 503 sufficiently visible held-out samples the mean horizontal deviation
from a line joining measured endpoints was 0.169 pixels. This checks straightness
and cannot establish absolute position by itself.

## Optional colour visibility check

    python observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer
    python observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer-chroma --chroma
    python check_observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer-chroma ../output/native-v03/composition/held
    python check_observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer-chroma ../output/native-v03/composition/held --previous ../output/native-v03/observer/observer.pt --seed 65291
    python observe.py ../output/native-v03/observer-chroma/observer.pt ../output/native-v03/composition/double_left.mp4 red ../output/native-v03/composition/observed --device cpu

Each CNN trained from scratch for 2,500 steps on 768 synthetic 80 × 80 frames.
The chroma variant adds normalised colour differences. Repeat the comparison
with seeds 65291 through 65294 to cover 1,024 independent test draws.
A detection requires 12 predicted pixels. We exclude 20 tiny partial masks
from presence scoring and average intersection over union on visible targets.

| Method | Mean mask IoU | Detected of 847 | False positives of 157 absent |
|---|---:|---:|---:|
| Cosine colour similarity | 82.37% | 840 | 28 |
| RGB CNN | 90.08% | 835 | 20 |
| Chroma CNN | 97.44% | 846 | 15 |

On the 16 encoded high-contrast clips all three methods detected all 558
frames with at least 24 reference pixels and stayed silent on all 132 fully
hidden frames. Fourteen partials were excluded. The sidecar supplies reference
counts for evaluation. The standalone observer only needs the requested
colour and decoded native video. Inspect masks.mp4 and visibility.json.
It segments each frame independently and can confuse similar colours or join
two objects of one colour. Use it for review only. It cannot establish identity
after occlusion or reliably reject a shot.

## Fixed-camera passes through similar colours

Purple and magenta have the same RGB proportions, as do teal and cyan. Light
and surface orientation can therefore make their pixels indistinguishable.
For **one moving subject in a static shot**, use the chroma model with
`--fixed-pass`. It compares decoded frames against a temporal median and
keeps changed regions within the predicted mask. The subject must vacate
each pixel for most of the clip. The observer uses no scene metadata.

White shows the mask. The amber cross shows a robust linear fit to the
larger visible masks. The JSON keeps fit_xy and its supporting frame indices
separate from the measured center_xy, which stays null below 12 pixels.
The fit uses the whole clip, including frames after reappearance. It can
abstain if support is weak. Use only for straight horizontal crossings,
3–64 frames, fixed camera and constant lighting. Multiple moving objects,
large shadows, panning or long stationary intervals can invalidate it.

    python test_visibility.py
    python observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer-context --context --steps 4000
    python compare_visibility.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt ../output/native-v03/observer-chroma/observer.pt ../output/native-v03/observer-context/observer.pt paired --seed 65510
    python compare_visibility.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt ../output/native-v03/observer-chroma/observer.pt ../output/native-v03/observer-context/observer.pt repeated --repeated
    python observe.py ../output/native-v03/observer-chroma/observer.pt repeated/02.mp4 magenta example --device cpu --fixed-pass

The experimental context CNN uses a wider receptive field and 768 extra
paired examples (1,536 training frames in total). On seeds 65510–65513
with 1,024 draws per group, paired still IoU rose from 60.78% to 72.17%
and false alarms fell from 347 to 152 of 364 absent targets. But detections
fell from 649 to 622 of 649. Random still IoU fell from 97.75% to 96.17%.
Keep the chroma checkpoint as the general baseline.

Each video group uses 12 different 256 × 256 shots. In review.mp4 the panels
show input, chroma, context and chroma with fixed-pass filtering. The masks
are compared with pre-encoding instance IDs (at least three of four subpixels).
Visibility requires 12 reference pixels. Zero means hidden. Four tiny partials
are excluded from the second group. A detection alone may cover the wrong object.

| Scene | Method | Mean visible IoU | Detected | False alarms while hidden |
|---|---|---:|---:|---:|
| Similar colour, one blocker | Chroma | 21.55% | 252/252 | 132/132 |
| Same shots | Context | 36.19% | 237/252 | 86/132 |
| Same shots | Fixed pass | 88.76% | 252/252 | 2/132 |
| Identical then similar colour, two blockers | Chroma | 2.47% | 268/268 | 208/208 |
| Same shots | Context | 2.53% | 268/268 | 208/208 |
| Same shots | Fixed pass | 82.16% | 268/268 | 0/208 |

On hidden frames the fitted position differed from the projected object
centre by 0.62 px on average in the first group and 0.29 px in the second.
These are estimates under a constant velocity assumption. They do not
demonstrate learned identity or direct observation behind opaque objects.

## Reusing fixed surfaces

Direct exports now reuse hits, opaque colour and ground shadow factors only
for unchanged opaque objects in a fixed camera take in fast or studio mode.
The cache ends with the take. Visibility is resolved anew at every frame
and refracted views are recomputed. Export reads back counts together to
avoid waiting for the GPU once per object per frame.

    python check_sequence.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt timing.json

On the local RTX 5060 Ti this checks exact RGB, instance ID and depth equality
against independent rendering on five 32-frame shots. Then it measures four
synchronised passes per method in alternating order. Median studio render
times in ms/frame exclude encoding and downsampling.

| Shot | Independent | Sequence |
|---|---:|---:|
| Moving sphere | 5.46 | 5.15 |
| One fixed opaque blocker | 10.94 | 5.16 |
| Two fixed opaque blockers | 17.85 | 5.26 |
| Glass blocker | 14.44 | 14.96 |
| Tracking camera | 12.55 | 12.43 |

Expect the largest gains with stationary opaque objects. The 12 development
and 16 held-out composition clips, JSON sidecars and four review and metrics
files reproduced byte for byte on the same machine.

## Changing the light and exporting depth

    python direct.py ../output/native-v03/edges2/geometry.pt lit.mp4 "A cyan sphere bounces left under light moving from right to left with a dolly in camera." --quality studio --response ../output/native-v03/appearance/response.pt --buffers
    python check_lighting.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt light-test1 --seed 66021

A horizontal key light sweeps smoothly between left and right. Reverse the two
words to reverse the sweep. The JSON records the initial direction and the
per-frame vectors for moving lights. The renderer normalises these vectors.

With --buffers, lit.npz contains range_world (float32 distance along unit camera
rays in scene units, positive infinity for sky) and instance_id (uint8, zero for
floor or sky). Each array has shape (frames, height, width). Glass records its
first surface. Studio uses a separate centre ray at each output pixel. The
visible_pixels count in JSON instead measures coverage over the four studio
subpixels, so counts can differ at edges.

The development set used seed 66000. Repeat the check above with seed 66022
and a fresh folder for the second evaluation. Of 16 evaluation prompts, 15
were new. In 512 matched frames, fixed and moving lighting gave identical
ranges, IDs, camera poses, objects and visibility counts. The brightness
centroid on the stationary spheres shifted 7.72–7.91 pixels to the right.
For the 12 sphere shots, back-projecting centre rays into world coordinates
gave a maximum radial error below 0.000043 scene units. Cosine similarity of
mean decoded object RGB to requested colour was at least 0.995. This measures
average hue direction and can miss local artefacts. The review shows fixed
light, moving light and a range preview side by side.

## Local research archive

From native_v03 in a Git checkout, run the command below with the parent of the
three training output directories. It packages committed native source from
HEAD and the named local inference artifacts in bundle.py. Training snapshots
and unrelated files stay outside the archive. Choose a fresh destination.

    python bundle.py ../output native-kit.zip

See QUICKSTART.md for the standalone CPU replay.

## Named registry colours and controlled edits

    python registry_snapshot.py
    python check_direct.py
    python check_recolour.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt registry-edit

The standalone renderer accepts 16 primaries and 79 additional names, including
slate, lilac and coral. The frozen February 21, 2026 export contains 244 colour
discoveries with 82 distinct names. Native primary values take precedence for
cyan, teal and olive. For other duplicates we select the highest recorded count,
then the lexicographically first key. The JSON sidecar retains the selected key
and RGB values. Only the snapshot verification command needs the original export
in the repository. The visibility CNN remains limited to its 11 trained colours.

The canonical camera names static and arc select the existing fixed view and
orbit path. Try "A softlilac cylinder stands still with an arc camera."
For eight matched pairs, including a red-to-blue edit, the planner changed
only the first subject’s colour. All 256 paired centre-ray frames had identical
depth and IDs. The maximum absolute RGB change outside the subject was zero
before compression. Encoded clips were checked separately for shape and a
visible difference. These cases use opaque materials. Glass transmission
can carry a colour change into another object's visible region.

## Widescreen validation

    python direct.py ../output/native-v03/edges2/geometry.pt wide.mp4 "A small glossy coral sphere passes behind a large cyan cube and in front of a yellow cylinder under light moving from left to right." --response ../output/native-v03/appearance/response.pt --resolution 832x480 --quality studio --buffers
    python check_resolution.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt res-b --seed 66292 --resolutions 256x256 512x288
    python check_resolution.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt res-large-b --seed 66292 --resolutions 832x480

Repeat with seed 66293 and fresh destinations. The lens preserves vertical
field of view and extends the horizontal view. The central square uses exactly
the same rays as a square camera at that height. The renderer samples the
fitted scene directly at the requested resolution. Existing square shots
default to 256 × 256. The optional observer accepts all three native resolutions.

Twelve matched single-sphere shots per resolution, 32 frames each, passed the
in-frame, mean silhouette IoU ≥ 0.92 and maximum centroid error ≤ 2 px checks.
The reference is independent ray/sphere intersection against the scripted pose.
Decoded red masks measure outline detail and motion. Timings on the local RTX
5060 Ti include studio rendering and encoding after one warm-up per resolution.
Memory is peak allocated PyTorch GPU memory. No retries or optional buffers
were used for timing.

| Output | Mean IoU | Worst centroid error | Peak MiB | Seconds per passing clip |
|---|---:|---:|---:|---:|
| 256 × 256 | 95.25% | 0.71 px | 174 | 0.226 |
| 512 × 288 | 95.91% | 0.71 px | 385 | 0.399 |
| 832 × 480 | 97.31% | 0.72 px | 1,007 | 0.974 |

A separate 832 × 480 studio crossing exported full range and instance arrays
and showed the sphere disappearing behind the cube for seven frames before
passing in front of the cylinder. The original 12 square composition clips
and their metadata still reproduced byte for byte. These checks cover simple
synthetic shapes. They do not measure photorealism or general visual quality.

## Tracking a sphere through moving-camera occlusions

Use the specialised observer when the camera follows one small opaque sphere
passing large cubes or cylinders of the same colour. For a unique colour,
the chroma observer remains useful. For a stationary camera and one moving
subject use --fixed-pass. Both options work at the three native resolutions.

    python test_visibility.py
    python observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer-sphere --sphere --steps 3500
    python observer.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/observer-sphere-plus --sphere --varied --steps 5000
    python check_tracking.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt ../output/native-v03/observer-chroma/observer.pt ../output/native-v03/observer-sphere-plus/observer.pt track-d --intermediate ../output/native-v03/observer-sphere/observer.pt --seed 67053
    python observe.py ../output/native-v03/observer-sphere-plus/observer.pt track-d/832x480-3.mp4 blue demo --tracking-pass --device cpu

Repeat the comparison with seed 67054 and a fresh output folder. The panel
order is input, chroma, first sphere model, varied sphere model. The white
pixels mark the mask. The amber marker follows a fitted path across gaps.
A tracking camera can keep the subject almost stationary within the frame,
so this mode allows a zero slope and omits background subtraction.

Each 40,921-parameter encoder-decoder started from random weights. Training
used 2,048 synthetic frames with varied shapes, viewing angles and occlusion.
The second run added 1,536 examples with longer camera distances, antialiasing
and shadows, plus deliberately mismatched colour queries during optimisation.
The model sees RGB and the requested colour. It has no camera, trajectory
or ID inputs. Training uses 96 rows. On the six development clips at 256 × 256,
144 rows at inference improved visible mask overlap from 75.7% to 89.1%.
Use --sphere-height 96 in check_tracking.py to replay the smaller grid.

The evaluation below uses 12 new prompts rendered at all three resolutions,
32 frames per clip. For each frame, the reference mask is the sphere's
centre-ray ID buffer. A frame with at least 24 reference pixels counts as
visible, zero counts as hidden and the other partials are excluded. Detection
requires 12 predicted pixels. A return counts when IoU reaches 0.5 or more
within the first three scorable frames after full occlusion. The control query
asks for a contrasting colour absent from the scene.

| Observer | Mean visible IoU | Detected / 894 | False alarms / 216 hidden | Returns / 42 | Wrong query alarms / 1,152 |
|---|---:|---:|---:|---:|---:|
| Chroma | 5.65% | 894 | 216 | 0 | 0 |
| Sphere | 84.64% | 856 | 0 | 42 | 34 |
| Varied sphere | 84.01% | 877 | 0 | 42 | 0 |

For tracking shots use the varied checkpoint. It recovered 21 additional
visible frames and eliminated the 34 control-query failures, with a 0.63
percentage point reduction in mean overlap versus the first sphere model.
The original chroma detector often highlighted the blocker. A positive area
does not establish a correct detection.

The offline fit used visible masks before and after each gap. Its mean
distance from the projected centre over 216 hidden frames was 0.17 px
(maximum 0.46 px). This measures a constrained straight pass. Results across
resolutions share the same 12 prompts. Forty-two tiny partials were excluded
from presence scoring. This observer does not resolve identity among multiple
matching spheres, infer arbitrary trajectories, or establish real-video accuracy.

## Directing a lower rebound

    python direct.py ../output/native-v03/edges2/geometry.pt lower.mp4 "A medium red sphere bounces right with a 35 percent rebound." --quality studio --response ../output/native-v03/appearance/response.pt

Change only the percentage. The target is the maximum sampled clearance of
the bottom of the sphere above the floor after contact, expressed as a fraction
of its initial clearance. Use integers from 12 through 90, or low (25%),
medium (50%) and high (80%). Colour, size, start and horizontal endpoint
stay fixed. Horizontal launch speed adjusts slightly to compensate for
friction over different contact sequences. The shot lasts 32 frames at 16 fps.
The centre travels 2.9 scene units horizontally. It may still be airborne
on the last frame. The camera follows its requested path with common framing
across retakes, except that a tracking camera follows the changing subject.

The default controller solves the sampled height directly. For each frame after
contact it computes the upward speed needed to reach that clearance and takes
the smallest of these speeds. A forward simulation supplies the friction
correction. Original prompts without an explicit height keep their original
launch speed and restitution. All 12 earlier studio videos reproduced byte for byte.

### Learned controller experiment

    python rebound.py ../output/native-v03/rebound --seed 68310
    python rebound.py ../output/native-v03/rebound-timing --timing --seed 68310
    python check_rebound.py --controller ../output/native-v03/rebound-timing/controller.pt
    python check_rebound.py --compare --geometry ../output/native-v03/edges2/geometry.pt --response ../output/native-v03/appearance/response.pt --controller ../output/native-v03/rebound-timing/controller.pt --out rebound-256 --resolution 256x256

Use distinct output folders for 512x288 and 832x480. To resume training, repeat
the relevant training command with --resume. To use the learned controller in
direct.py add --controller ../output/native-v03/rebound-timing/controller.pt.

Two CPU networks trained from scratch on 8,192 simulated examples for 8,000
updates each. They estimate corrections to a frictionless continuous solution
given drop height, desired peak fraction, horizontal distance and friction.
The timing variant also sees the predicted offset of the apex from a frame
and the remaining time after three possible later impacts. Both feed the
same forward physics simulator. No real footage was used.

On 1,024 new parameter combinations (seed 68310), mean absolute errors in
scene units were as follows. The peak is measured at the 16 fps sample times.

| Launch calculation | Peak height | Horizontal endpoint |
|---|---:|---:|
| Continuous, ignoring friction | 0.001577 | 0.295533 |
| Learned, 1,282 parameters | 0.001227 | 0.002400 |
| Learned with timing, 1,410 parameters | 0.000094 | 0.000903 |
| Direct sampled solution | < 1e-12 | < 1e-12 |

Keep the direct solution for exact retakes. The timing network is the stronger
learned variant. Across 632 size, direction and percentage combinations its
trajectory stayed within 0.005 scene units of the reference and peak heights
increased monotonically. Nine retakes with both methods at three resolutions
produced 54 clips. Back-projecting decoded colour centroids gave a maximum
peak error of 1.01 percentage points and endpoint error of 0.031 units.
Silhouette centroids introduce perspective bias, especially for large spheres.
In retakes.mp4 the upper panels use the direct solution and the lower panels
use learned timing. Height increases from left to right.

## Varying travel speed within a shot

    python direct.py ../output/native-v03/edges2/geometry.pt path.mp4 "A small red sphere passes behind a large red cube from left to right with a smooth start and stop." --quality studio
    python observe.py ../output/native-v03/observer-chroma/observer.pt path.mp4 red timing --fixed-pass --infer-easing
    python check_easing.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt ../output/native-v03/observer-chroma/observer.pt ease-256 --seed 68400 --resolution 256x256

For moves or passes add "with a smooth start", "with a smooth stop" or
"with a smooth start and stop" after the action and optional anchors.
The first two use quadratic acceleration or deceleration. The last uses
cubic smoothstep. Endpoints and duration stay the same. Combine with slowly
or quickly to change the duration. The controls do not retime the light,
independent camera paths, gravity or collisions. A tracking camera follows
the retimed subject.

Add "pausing from frame 13 to 20" after any easing and before stage
or camera settings. Moves, passes and rolls support one pause of two
frames to half the clip. Leave at least one frame at either end.
The interval uses inclusive one-based frames. The subject slows to
rest over up to three frames, holds through the full shutter interval,
then accelerates again. Position and roll use the same clock.
Travel outside the hold speeds up to preserve the shot duration.
Light sweeps, cuts and independent camera moves keep their original
timing. Smooth tracking may settle during the hold. Bounces and
collisions reject pauses so their dynamics remain intact.

With --infer-easing, the fixed-camera observer fits the four supported timing
curves to the visible mask centres, selects the smallest capped residual and
can abstain without enough support. The JSON motion_track records the selected
curve and fit. The fit uses the complete clip and assumes a single horizontal
pass. The amber marker during occlusion is an estimate. This procedure cannot
identify arbitrary changes of speed.

Repeat check_easing.py with seeds 68401 at 512x288 and 68402 at 832x480 using
fresh paths. Across all 36 videos, the selected profile matched all 36 prompts.
Each resolution covered three durations and four timing curves. Over 475
fully hidden frames, mean projected position error was 0.19 pixels. Maximum
error over all frames was 0.67 pixels. The observer only receives the video
and requested colour. The benchmark uses the camera and scripted position
for scoring. It exercises the same family of curves used by the generator.

## Mood and colour grading

End a shot description with a mood or an explicit grade. For example, try
"A coral cube moves left with a tracking camera in a dreamy mood."
Add "with noir grading" to override the mood's default. "With neutral grading"
restores the ungraded image. A colour such as calm in "a calm sphere" belongs
to the subject. Only the mood suffix selects an interpretation.

| Mood | Default project grade |
|---|---|
| bright, calm | documentary |
| dark | noir |
| dreamy | golden hour |
| energetic | neon |
| moody | moody |

The local looks.json snapshot joins the semantic mood vocabulary to the
project's tone defaults in src/creation/builder.py and contrast, saturation,
lift, gamma and gain in src/lighting/grading.py. registry_snapshot.py verifies
both the palette and these mappings in the source checkout. The JSON sidecar
records the chosen preset, whether it was explicit and aggregate counts from
the frozen interpretation registry. Those records are sparse and sometimes
disagree. For example, bright has eight observations across three presets.
The explicit instruction wins, followed by the project default. No prompt
records are copied into the kit. This is deterministic interpretation.

Grading affects display RGB after rendering. It leaves material colour,
light direction, geometry, pose and visibility counts intact. The native
studio has a dark floor. Full noir pushed 48.5–63.0% of pixels below 5 in
all three 8-bit channels in the comparison. Blending 55% grade with 45%
original retained shadow detail. Golden hour also uses a warm channel tint.

    python check_direction.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt looks-dev --seed 69100 --resolution 256x256

Repeat at 512x288 with seed 69101 and 832x480 with 69102 in new folders.
All 18 distinct combinations passed (54 clips). Neutral overrides matched
the original MP4 byte for byte. No graded clip had pixels below the stated
threshold. grades.mp4 shows original, full grade applied to decoded original,
and the adapted native export. The measurements check implementation and
shadow retention. They cannot establish subjective mood preference.

## Cutting between camera views

    python direct.py ../output/native-v03/edges2/geometry.pt edit.mp4 "A blue ball bounces right with a low rebound then cut to a tracking camera at frame 12 then cut to a fixed camera at frame 24 in a bright mood." --quality studio --response ../output/native-v03/appearance/response.pt --buffers
    python check_direction.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt cuts-256 --cuts --seed 69200 --resolution 256x256

The first view is fixed unless specified. Each "then cut to" names a camera
and the first frame seen from that camera, counting from one. The second
view in the example contributes frames 12 through 23. Use increasing frame
numbers within the take. Camera eligibility is checked for every view.
Each camera follows the entire action clock, so cutting back resumes that
camera at the current instant. The motion, lighting and grade stay continuous.
The JSON camera_schedule uses the same frame numbers as the prompt. This
supports hard cuts within one action. It does not join unrelated scenes.

Repeat with seed 69201 at 512x288 and 69202 at 832x480. Each run tests six
edited clips with two cuts each against twelve independently rendered full
views. Across the 18 edits, all 576 frames matched the designated camera,
object state and visibility counts exactly. The largest frame-wise mean
absolute RGB difference after independent MP4 encoding was 0.216 on a 0–255
scale. The tests vary cut points and mood across a common set of actions.

## Soft shadows between objects

    python compare_surface.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/appearance/response.pt shadows.json --object-shadows --clips paired --resolution 256x256

Use --quality studio --object-shadows in direct.py for this optional lighting
pass. The renderer traces a fixed disk of light directions from each lit
opaque surface towards other objects. It attenuates the estimated direct
term and leaves the fill and reflected environment in place. The ground
uses shared coverage to avoid applying the same shadow twice. Glass blocks
24% of the light on each covered ray. Glass highlights and caustics are
outside the scope of this approximation. All weights were frozen.

For four moving shapes over a plane, 61 rays reduced mean absolute error in
partly shadowed regions from 0.0290–0.0327 with 13 rays to 0.0104–0.0107.
Error in frame-to-frame visibility changes fell from 0.0331–0.0379 to
0.0135–0.0143. The reference uses the same fitted geometry with a separate
1,020-ray grid. These figures measure sampling accuracy under one light.

Six paired 32-frame shots per size cover occlusion, tracking, glass, moving
light and a camera cut. Frame metadata matched in every pair. The comparison
video shows floor only, both, and positive darkening amplified 4× after
encoding. Local GPU means in seconds per clip include encoding and metadata.

| Size | Floor only | Both | Peak PyTorch allocation with both |
|---|---:|---:|---:|
| 256×256 | 0.404 | 0.549 | 243 MiB |
| 512×288 | 0.814 | 0.974 | 536 MiB |
| 832×480 | 2.128 | 2.343 | 1403 MiB |

As a compatibility check, the existing chroma observer averaged 0.9275 vs
0.9310 mask IoU across the 15 opaque pairs. We compared decoded video with
centre-ray IDs for the first object except in the moving-light shot, where
we used the blue cylinder. Glass was excluded because the visible colour
through glass can differ from the first surface ID. The sample is too small
to infer a general tracking improvement. With the option off, all 12 earlier
studio videos reproduced byte for byte.

## Teaching the individual lighting terms

The optional components objective teaches the network four coefficients for
each opaque finish. These represent highlights, base colour, untinted reflection
and tinted reflection. The synthetic shader supplies exact labels for each.
The RGB objective sees only the resulting pixel. Both use the same architecture,
angles, base colours and optimization schedule. The new loss uses extra
information that would generally be unavailable in real footage.

    python appearance.py relight-632-rgb --seed 632 --objective rgb
    python appearance.py relight-632-components --seed 632 --objective components
    python relight.py ../output/native-v03/edges2/geometry.pt test --pair relight-632-rgb/response.pt relight-632-components/response.pt --seed 88139

Use a fresh folder per run. For interrupted training, repeat the command
with --resume, keeping the device, seed, objective and total step count.
The default remains RGB training with seed 631. Older checkpoints without
the new fields use these defaults. Only the training state includes the
optimizer and random stream. Use response.pt for inference.

We first tried randomizing half the studio reflections during RGB training.
In a pilot with seed 631, mean foreground error on compare_appearance.py
rose from 0.000775 to 0.001042. Teaching the components separately reduced
it to 0.000671. We retained the component approach for a fresh comparison.

We trained matched pairs from scratch with seeds 632 and 633 for 6,000
updates each. To reproduce the full reports, append two more --pair options
in order for seed 633 and the seed 631 pilot (appearance and relight-components).
Run again into a fresh folder with evaluation seed 88140. The kit includes
all six checkpoints under output/native-v03. Metrics list models in pair
order and finishes in rubber, plastic, metal order. The preview shows the
first pair only, with compressed brightness and two 64-fold error panels.

For each evaluation seed we measured 65,536 angular samples and four moving
shapes with three finishes in four reflection environments. The two sets
share the shape and light types. They vary pigments and path phases.
Each shape travels for 32 frames at 256×256. Errors use floating-point RGB
before clipping or encoding. Foreground values are averaged per frame and
temporal errors compare frame differences where the object remains visible.
The table excludes the pilot and averages the two new training seeds equally.

| Environment | RGB foreground MAE | Component foreground MAE | RGB temporal MAE | Component temporal MAE |
|---|---:|---:|---:|---:|
| Studio | 0.000796 | 0.000753 | 0.001035 | 0.001023 |
| Softbox | 0.000965 | 0.000740 | 0.001237 | 0.001019 |
| Sunset | 0.000894 | 0.000757 | 0.001086 | 0.001026 |
| Overcast | 0.001816 | 0.000956 | 0.001870 | 0.001212 |
| Mean | 0.001118 | 0.000802 | 0.001307 | 0.001070 |

Foreground MAE fell in 42 of 48 environment, finish and seed combinations.
Five regressions involved metal at training seed 633. Across all conditions,
angular MAE fell from 0.001033 to 0.000700. In the bright overcast environment
it fell from 0.001804 to 0.000894. The visual differences are subtle.

For experiments with opaque materials use relight-632-components/response.pt.
It had the lower mean validation MAE of the two new component checkpoints on
the fixed studio sample before testing. Its ten decoded bounce, pass and
collision checks passed, as did v0.2 on those controls. The original response
reproduced all twelve studio clips byte for byte. The alternate environments
are evaluation fixtures. The shot renderer defaults to studio reflections
and offers display-adjusted alternatives described below.
These results measure agreement with the synthetic shader and say little
about the look of real materials.

## Collisions between different sizes

    python direct.py ../output/native-v03/edges2/geometry.pt impact.mp4 "A small red ball collides with a large cyan sphere with a tracking camera" --quality studio --object-shadows --response ../output/native-v03/relight-632-components/response.pt

For two different radii the planner chooses approach speeds so the surfaces
touch exactly one second into the take, on frame 17 of 32. The horizontal
distance between centres at impact is twice the geometric mean of the radii.
The impulse follows the inclined line joining the centres. The floor prevents
downward motion of the smaller sphere. Both spheres have the same density,
so the larger one has more mass and can continue in its original direction.
Surface finishes are visual only. The simulator omits spin and tangential
impact friction. Equal radii keep the earlier timing and impulse solver.

CPU checks cover all twelve ordered pairs including the implicit default
radius. They verify horizontal momentum at impact, normal restitution,
energy loss, floor support and a single instant of contact. To repeat the
decoded tests from native_v03 in Python, use fresh output folders.

    from pathlib import Path
    from appearance import load_response
    from compare_motion import unequal, load_field
    root = Path("../output/native-v03")
    field = load_field(root / "edges2/geometry.pt", "cuda")
    response = load_response(root / "relight-632-components/response.pt", "cuda")
    for size in ("256x256", "512x288", "832x480"):
        unequal(field, response, Path("impact-" + size), size)

All 18 clips placed the closest horizontal colour centroids on frame 17.
The measured areas preserved size order, and both colours stayed in frame.
Separation recovered 63.5–65.6% of the initial closing distance by frame 32.
This relative measure accounts for the wider tracking view. An initial
absolute threshold of 15% of image height rejected a correctly timed
tracking shot. These checks use red and cyan cues in a controlled studio.

## Two stationary objects and a moving camera

    python direct.py ../output/native-v03/edges2/geometry.pt view.mp4 "A red sphere stands behind a cyan cube with a truck right camera" --quality studio --buffers
    python direct.py ../output/native-v03/edges2/geometry.pt hidden.mp4 "A small red ball stands directly behind a medium red cube with a truck left camera" --quality studio --response ../output/native-v03/relight-632-components/response.pt
    python observe.py ../output/native-v03/observer-sphere-plus/observer.pt hidden.mp4 red review --tracking-pass --infer-easing
    python camera_demo.py ../output/native-v03/edges2/geometry.pt posed-256x256 --parallax ../output/native-v03/relight-632-components/response.pt --seed 95330 --resolution 256x256

With "stands behind" or "stands in front of", the first subject starts on
the left of the composition and the second on the right. They stay fixed in
world space, three scene units apart in depth. "Directly" puts both on the
centre line. A truck moves the camera sideways, covering more ground for
aligned pairs so the rear subject can come into view. Visibility still
depends on relative sizes. A pan turns the camera from a fixed point.

Repeat the benchmark with seeds 95331 and 95332 at 512x288 and 832x480.
In the 12 offset truck shots the nearer sphere travelled 1.667–1.700 times
as far across the screen as the distant one. For all 18 offset shots,
including pans and dollies, the largest horizontal error in colour centroids
from decoded video was 0.71 pixels against the ideal projected silhouette.
Back-projecting object pixels from all 24 depth exports gave a maximum
surface distance below 0.00008 scene units. In the six aligned shots the
ball disappeared for six to eight frames and reappeared on the opposite side.
The count varies with resolution because IDs are sampled at pixel centres.
The original twelve studio clips reproduced byte for byte.

### Estimating motion while the sphere is hidden

    python check_tracking.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/relight-632-components/response.pt ../output/native-v03/observer-chroma/observer.pt ../output/native-v03/observer-sphere-plus/observer.pt truck-test --truck --seed 86452 --sphere-height 192

Repeat into another folder with --existing truck-test --sphere-height 144
to re-score the same clips. The existing weights were frozen. We chose 192
inference rows after testing grids from 144 to 256 on earlier scenes.
The combination --tracking-pass --infer-easing uses this grid. Ordinary
tracking still uses 144 rows. The fit uses only video masks and tests four
horizontal speed curves. It estimates screen position offline, without
attributing the motion to a particular camera or object.

Six fresh prompts at three resolutions tested same-colour blockers and
orange distractors. All 18 fits selected a smooth start and stop. A linear
fit alone failed the support test on every clip. At 192 rows the mean
distance from the projected centre over 116 fully hidden frames was
0.173 pixels and the largest error was below 0.411 pixels.

| Observer | Visible IoU | Detected / 436 | False positives / 116 hidden | Returns / 18 | Wrong colour / 576 |
|---|---:|---:|---:|---:|---:|
| Chroma | 44.2% | 436 | 58 | 9 | 32 |
| Sphere at 144 rows | 87.3% | 429 | 0 | 18 | 0 |
| Sphere at 192 rows | 90.2% | 433 | 0 | 18 | 0 |

The 24 frames with 1–23 reference pixels are excluded from presence scoring.
The three misses at 192 rows came from one prompt. The test covers a single
small sphere, one cube or cylinder, and a camera translating at constant
height. Keep using the ordinary tracking mode for a camera following a ball.

## Checking a sphere against the full colour palette

The original varied sphere model can return the same mask for both cyan
and teal. A wrong query with a very different hue misses this failure. We
trained a second sphere observer from scratch for 5,000 updates on the same
3,584 synthetic frames. The new negative examples ask for the closest other
pigment and require an empty mask. The choice uses Euclidean distance in
normalized RGB plus one quarter of the distance in original RGB. Sixteen
percent of training queries use that neighbour. Another 14% are candidates
for dissimilar negative queries. No input clip supplies its own labels.

    python observer.py ../output/native-v03/edges2/geometry.pt hard --sphere --varied --hard-negatives --steps 5000
    python check_tracking.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/relight-632-components/response.pt ../output/native-v03/observer-sphere-plus/observer.pt hard/observer.pt palette-final --palette --seed 88082
    python observe.py ../output/native-v03/observer-sphere-plus/observer.pt palette-final/256x256-1.mp4 cyan checked --tracking-pass --verifier hard/observer.pt

Use a fresh folder for training or repeat the same training options with
--resume. The packaged verifier is observer-hard-pilot/observer.pt. For a
stationary sphere filmed with a sideways camera move add --infer-easing
to the observation command. For a camera following the sphere, omit it.

The optional verifier checks all eleven cues on the full clip. A cue earns
one vote per frame with at least 12 predicted pixels. The leading cue must
appear on at least a quarter of frames and lead by at least one eighth of
the clip, with minimums of three and two frames respectively. This rejects
ties and weak evidence. A prior rule requiring twice the runner-up count
abstained on five of 33 positive clips at development seed 88081. After
switching to the margin rule we tested a fresh seed, 88082.

Only an accepted query keeps the original observer's masks and trajectory.
Check verification.selected in visibility.json. A null selection means
insufficient evidence, which can also occur with a fully hidden sphere.
The verifier assumes a single small opaque sphere of constant colour.
It sees no prompt, ID mask, geometry or camera metadata.

### Results on 39 synthetic clips

The same eleven positive prompts and two no-sphere controls were rendered
at 256×256, 512×288 and 832×480 for 32 frames. The controls contain a cube
and cylinder. The positive scenes mix tracking and truck shots with similar
colours and varying lights. The comparison video shows the original frame,
the original and new observers on the strongest wrong cue for the original
observer, and the original mask for the selected cue. All wrong cues count
in the table, including every cue on the controls.

| Method | Detected / 796 | Visible IoU | Returns / 33 | Wrong detections / 12,672 frame queries |
|---|---:|---:|---:|---:|
| Original varied sphere | 792 | 89.9% | 33 | 629 |
| Hard negatives alone | 693 | 76.0% | 27 | 73 |
| Original masks with verifier | 768 | 87.3% | 32 | 0 |

The combined method selected the correct colour on 32 of 33 positive
clips and abstained on all six controls. It also abstained on a purple
sphere against magenta at 512×288, with 12 votes versus nine. That cost
24 correct detections. All methods had zero false positives during 236
fully hidden frames for the requested true colour. The verified result
includes zero overlap for rejected clips. These tests cover few independent
scenes. A clean result on these wrong cues cannot guarantee future accuracy.

Use verification when colour confusion is costly and the whole take is
available. Use the original observer alone for maximum sensitivity or
ambiguous colours. Reusing resized inputs preserved all 858 per-clip cue
counts for both models. Median extra GPU time for the eleven verifier
queries on a decoded clip was 119, 226 and 218 ms respectively. These local
measurements include input transfer and exclude video decoding and writing.

## Verifying colour in graded native footage

    python observe.py ../output/native-v03/observer-sphere-plus/observer.pt ../output/native-v03/grade-hold/256x256-0-noir.mp4 cyan review --tracking-pass --infer-easing --verifier ../output/native-v03/observer-hard-pilot/observer.pt --grade noir
    python check_tracking.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/relight-632-components/response.pt ../output/native-v03/observer-sphere-plus/observer.pt ../output/native-v03/observer-hard-pilot/observer.pt grade-hold --grades --seed 88105

Use --grade only when the native preset is known. The names are neutral,
documentary, golden_hour, moody, neon and noir. The observer never reads the
shot plan. It estimates the pre-grade colour of each distinct RGB triplet by
reapplying the known 55% blend and correcting the residual 16 times. Both
the mask and the optional verifier use those estimated colours. The display
retains the graded footage and visibility.json records the requested preset
as analysis_grade. The estimate cannot recover information lost to compression.

In development we also trained a separate 5,000-step sphere verifier from
scratch, alternating ungraded batches with the five non-neutral presets.
Both verifiers matched 76 of 78 expected selections. The new model turned
a cyan abstention into a teal selection and still confused magenta and
purple. We kept the earlier weights. A CPU check on 43,815 random 8-bit
colours per grade recovered each channel within one level before video encoding.

For the fresh comparison we rendered 11 sphere prompts and two negative
controls, each for 32 frames. All six grades ran at 256×256 and the neutral
and noir pair also ran at 512×288 and 832×480. Each graded clip matched the
neutral frame metadata. The comparison video shows the decoded neutral,
decoded noir and compensated analysis images from left to right.

| Noir input, all three sizes | Expected selections / 39 | Foreground error / 255 | Visible mask IoU |
|---|---:|---:|---:|
| As decoded | 33 | 19.21 | 87.04% |
| Compensate noir | 39 | 1.21 | 89.90% |
| Incorrectly compensate neon | 32 | 31.39 | 82.48% |

Selections include six no-sphere controls. The original six misses were
five abstentions and one purple selection for magenta. Error measures the
mean absolute difference from the decoded neutral clip over visible object
pixels, weighting clips equally. IoU evaluates the requested colour mask
before the verifier can suppress it. The compensated mask detected 790 of
796 visible frames and stayed empty by the detection threshold for all
236 hidden frames. At 832×480 the median extra cost for compensation was
0.57 seconds per decoded clip on this machine.

Across the other four non-neutral grades, all 52 selections already matched.
Compensation reduced average foreground colour error for each preset, but
mask overlap improved slightly for some and declined slightly for others.
Use it for known noir shots. Keep it off by default. The controls are
synthetic and the same subjects recur at different sizes and grades.

## Rolling and learned grain

Use `rolls left`, `rolls right` or `rolls from right to centre` with a
sphere. Pace, easing and camera cuts use the same timeline as `moves`.
Travel determines rotation in radians about world Z by the no-slip rule
−Δx/r. This is prescribed motion along the floor. Only the material
coordinates turn. Texture makes rotation visible, while a uniformly shaded
sphere looks the same. For bouncing and colliding spheres see
Angular motion on contact below.

From native_v03, use fresh directories for training and comparison.

```sh
python grain.py wood
python check_grain.py wood/texture.pt
python grain_views.py ../output/native-v03/edges2/geometry.pt wood/texture.pt comparison
python direct.py ../output/native-v03/edges2/geometry.pt ball.mp4 "a large orange wooden ball rolls right with a tracking camera" --texture wood/texture.pt --quality studio
```

The teacher is our procedural shader. The network predicts scalar grain,
with stain, lighting, shadows and refraction computed separately. Analytic
grain remains the default. The optional texture works alongside --response
for other materials. Training saves model, optimizer and sampling state
every 500 steps. Restart with --resume and the same options.

Four fits from scratch used 6,000 updates of 8,192 points each. The first
two map XYZ directly. The last two use a known warped radius and height,
with sine and cosine features at seven frequencies. The uniform variant
samples the entire radial range. All use the same 65,536 random validation
points in the unit cube.

| Training mode | Mean absolute grain error |
|---|---:|
| silu | 0.10546 |
| sin | 0.06174 |
| volume | 0.001135 |
| uniform | 0.001119 |

Use uniform for the optional learned path. On separate cube surface samples
it reduced maximum error from 0.223 to 0.00614 or less. Sphere mean error
rose slightly from 0.00104 to 0.00110. Only the two radial models support
the direct CLI. The network approximates one synthetic pattern with an
explicit geometry prior. Real timber and unseen grain families are untested.

Four 32-frame studio pairs at each of 256×256, 512×288 and 832×480 cover
tracking, reverse travel, changing light and a cube behind glass. Before
encoding, the worst clip mean RGB error was 0.000313 on foreground pixels
and the worst mean error in frame differences was 0.000480 on overlapping
foreground. Instance IDs and ranges matched exactly on all 384 paired
frames. The comparison reel shows analytic, learned and 64× absolute
error. In the decoded 256×256 tracking shot the central 46×46 pixels
changed by 6.73 levels per frame on average, versus less than 0.001 for
sliding. This measures visible motion. All twelve
prior studio clips reproduced byte for byte.

## Measuring visible rotation

For a single centred wooden sphere with the standard tracking camera and
a registered size, run `python spin.py ball.mp4 large`. The CPU tool reads
the decoded RGB clip and the requested size. It uses the known camera
geometry, an ideal sphere and the analytic grain pattern to estimate angle
independently of the script and learned checkpoint. It correlates local
contrast against 360 orientations, interpolates the peak and unwraps the
sequence. A weak match on any frame or inconsistent motion yields unknown.
Implied travel is the signed arc length under the no-slip assumption.
Translation alone cannot be inferred from a centred crop.

```sh
python spin_views.py ../output/native-v03/edges2/geometry.pt wood/texture.pt held
```

After 24 development clips, nine new scripts at three sizes gave 936
decoded frames. The tool identified direction in 12 rolling takes, found
stationary grain in six sliding takes and abstained on all nine glass,
rubber and cube controls. All 27 wrong-size queries abstained. Across 18
matched wood spheres the average of clip mean angular errors was 0.112°.
The worst frame missed by 1.034° or less and endpoint travel error stayed
below 0.00218 world units. These tests reuse the same grain family at
different speeds, lighting and colours. Occlusion, camera cuts, other
textures and off-centre shots fall outside this calibration.

## Rolling through occlusion

Replace `passes` with `rolls` to rotate a sphere on the same path. For
example, try “a medium red wooden ball rolls behind a large red wooden
cube with a smooth start with a tracking camera”. The other objects may
be any supported shape. Reverse travel, easing, two obstacles and camera
cuts retain one continuous angle. Travel during hidden frames still
counts. Add --texture for the learned pattern. Rotation remains scripted.

```sh
python check_roll_pass.py ../output/native-v03/edges2/geometry.pt wood/texture.pt paired
```

The test uses a calibrated pair tracking camera and the first sphere
position and radius to predict a fixed crop. It measures orientation
from decoded pixels by matching ideal grain averaged over four subrays.
It scores against travel only after estimating the angles. Confidence
below 0.65 produces no reading. A stricter 0.75 threshold missed six
unobstructed frames in 24 development clips.

On 24 new studio clips covering four prompts, two actions and all three
sizes, the measured phase matched the expected phase to within 1.03°.
The observer returned 561 readings across 768 frames, skipped all 96
fully hidden frames and abstained on 111 partially visible frames.
All frames with at least 98% of peak visibility were measured. Across
18 gaps, the largest error in the change of angle from last confident
reading to first return was 1.014° (0.796° for rolling alone).
This tests phase modulo a full turn. Hidden rotations cannot be counted
from the pixels alone. The general spin.py command still expects one
centred sphere.

In 576 additional raw frame pairs, removing the obstacles preserved
the visible sphere's range exactly and RGB within 0.000001. This check
used the fast solver without shadows and included two double passes.

## Learned rough metal

Use --reflection with --roughness between 0.035 and 0.45. Higher values
broaden the reflected studio lights on every metal object. The spread is
a standard deviation on the tangent plane around the mirror ray. It has
no calibration to real materials. Metal keeps its original sharp finish
when these options are omitted. With both --response and --reflection,
the reflection model takes precedence for metal. Wood can still use
--texture in the same shot.

```sh
python reflection.py rough
python check_reflection.py rough/reflection.pt
python reflection_views.py ../output/native-v03/edges2/geometry.pt rough/reflection.pt metal-tests
python direct.py ../output/native-v03/edges2/geometry.pt metal.mp4 "a large yellow metal sphere stands still with an orbit camera" --quality studio --reflection rough/reflection.pt --roughness 0.18
```

Three models trained from scratch for 5,000 updates each on batches of
2,048 random directions and spreads. Training targets averaged 128 studio
samples with randomized angular offsets. Use --mode basic or --mode bands
for the two baselines. The default informed model predicts a correction
to an approximate blur of the studio lights. Every 500 steps the trainer
saves optimizer and sampler state. Use --resume with the original settings.

On 8,192 fresh directions compared to 4,096 samples per ray, mean absolute
RGB errors before tint and clipping were 0.00959 for direct regression,
0.00673 with Fourier features and 0.00207 for learned correction. The
approximation alone scored 0.01584. Correction helped most for broad
reflections and slightly worsened the narrowest range below 0.08.
Direct integration with 128 samples still scored better at 0.00142.
The correction model is specific to our fixed studio. It never sees
nearby objects in reflections. The key highlight is broadened analytically.

In 128 orbit views the correction model had the lowest spatial and
frame-difference errors of all three learned variants on every shape.
The held.mp4 panels show sharp, 1,024-sample reference, basic, bands,
informed and 32× informed error. A separate fast-solver check compared
384 frames at 256×256, 512×288 and 832×480 against a 512-sample reference.
Clip mean foreground RGB error ranged from 0.00124 to 0.00234, compared
with 0.01584 to 0.11418 for leaving the finish sharp. IDs and range stayed
identical. These comparisons test reproduction of a requested rough finish.
They do not measure preference or realism.

## One finish per metal object

With --reflection, choose polished, satin or rough on each metal object
independently. An unqualified metal keeps its usual shading. The words
resolve to 0.08, 0.21 and 0.42 in controls.json. On a horizontal sweep of
the studio light at y = 0.32, the learned peak-to-trough RGB contrast
fell from 0.845 through 0.507 to 0.179. The values are creative presets.
To set one spread globally instead, omit the finish words and supply
--roughness. Mixing these two modes raises an error.

```sh
python direct.py ../output/native-v03/edges2/geometry.pt pair.mp4 "a large polished yellow metal sphere stands behind a satin blue metal cylinder with a truck right camera" --quality studio --reflection rough/reflection.pt
python finish_edits.py ../output/native-v03/edges2/geometry.pt rough/reflection.pt wood/texture.pt edits
```

Five scripted scenes, three finishes and three sizes produced 45 takes
of 32 frames each. Changing one word preserved IDs and range exactly
and changed zero raw pixels outside the edited surface. Mean absolute
RGB change on that surface ranged from 0.0276 to 0.0686 between adjacent
presets. The test uses one ray per pixel with shadows, seed 71948 for
registry colours and opaque objects only. Glass can show changes to a
surface behind it. In a separate studio glass shot, satin produced a
byte-identical MP4 to the numeric 0.21 setting.

## Scheduling a collision

Add `at frame 20` just after the second sphere in a collision prompt.
Use one-based frames 13 through 25 of a 32-frame clip at 16 fps. This
range keeps at least seven frames after contact and avoids the extreme
wide-angle views required by faster early impacts. Camera cuts can be
scheduled independently.

```sh
python direct.py ../output/native-v03/edges2/geometry.pt timed.mp4 "a medium red ball collides with a large cyan sphere at frame 20 then cut to a tracking camera at frame 22" --quality studio
```

The solver adjusts both launch speeds to cover the distance to contact
in the available time under floor friction. It then applies the existing
equal-density impact law. The set of timed retakes shares the same lens
for each camera and radius pair, allowing room for the earliest rebound.
An untimed shot still uses its original framing and dynamics. Six earlier
unequal-size clips reproduced byte for byte.

All 208 combinations of four radii per ball and 13 timings passed the
physics checks. On 78 studio clips at the three native sizes, the red
and cyan horizontal centroids were closest on the requested frame in
every decoded clip. Both colours remained visible and separated again.
Each time was tested in fixed and tracking views with rotating size pairs.
These measurements depend on contrasting colours and a frontal view.
To replay, call the unequal function in the collision example above with
a fresh directory and the extra argument `timed=True`.

## Widescreen composition and automatic model selection

The low-level direct.py command keeps square framing by default. Add
--framing fit to let the horizontal camera bound use all available width.
The vertical bound, minimum 42° vertical field of view and 3% safety
margin still apply. There is one lens per camera for the entire take,
including cuts and explicitly timed collision retakes. An object can
remain small when vertical motion or the minimum field of view dominates.

The take.py command uses fit by default. It selects the geometry field,
the component response for opaque materials, learned grain for wood,
learned studio reflections for named metal finishes and the learned
controller for explicit rebound heights. It enables studio quality and
casts object shadows on multi-object shots. In an extracted kit it verifies
the manifest. With an explicit local --weights directory, it records the
loaded file hashes without requiring a kit manifest.

```sh
python take.py "a medium red ball collides with a large cyan sphere at frame 20" sample --weights ../output/native-v03 --resolution 512x288 --buffers
```

A successful verified.json means the video decoded at the expected shape,
frame count and playback rate, with the planned number of objects in its
metadata. Optional range and instance buffers are checked for matching
dimensions and finite, positive subject distances. This check cannot
guarantee that a viewer will recognize a subject or an action.

For a matched comparison, run check_tracking.py with the argument order
below, then repeat with --framing square and a fresh output directory.

```sh
python check_tracking.py ../output/native-v03/edges2/geometry.pt ../output/native-v03/relight-632-components/response.pt ../output/native-v03/observer-chroma/observer.pt ../output/native-v03/observer-sphere-plus/observer.pt wide --seed 81283 --sphere-height 192 --framing fit
```

Six tracking shots per seed (81283 and 81284) used matching subject and
blocker colours. At 512×288 the mean of the two visible mask IoUs rose
from 83.3% to 89.2%. At 832×480 it rose from 87.0% to 89.3%. Mean visible
sphere area ratios were 2.06 and 2.09 respectively. All 28 reappearances
were found in both modes, with no false detections on 144 hidden frames.
Hidden centre estimates became slightly less precise in pixel units.
Their worst error with fit was 0.474 px. The six 256×256 pairs on seed
81283 were byte-identical.

A separate set of 24 automatic exports included 24-, 32- and 64-frame
clips. All decoded successfully. Object paths and camera positions were
unchanged compared with the square controls. Two 512×288 frames of a
cone behind glass gained two directly visible pixels each. At 832×480
the largest recorded peak was 1,567 MiB allocated by PyTorch. These are
local synthetic tests, with no live registry, network or Wan dependency.

## Inspecting small spheres with learned finishes

The standard sphere observer was trained on rubber and plastic. We
trained two more 40,921-parameter observers from scratch. Both use
3,584 synthetic examples, 5,000 updates, and the existing near-colour
negative queries. A separate random stream changes the sphere finish to
metal in 35% of draws and wood in 25%. It also varies some blockers.
The second model adds small cubes, cones and cylinders to the 10% of
training scenes with no sphere. These objects have the requested colour
but their target masks are empty.

```sh
python observer.py ../output/native-v03/edges2/geometry.pt observer-finishes --steps 5000 --sphere --varied --hard-negatives --finishes wood/texture.pt rough/reflection.pt
python observer.py ../output/native-v03/edges2/geometry.pt observer-foils --steps 5000 --sphere --varied --hard-negatives --finishes wood/texture.pt rough/reflection.pt --shape-negatives
python check_finishes.py ../output/native-v03 audit --resolution 832x480 --seed 130152
```

The audit expects the kit layout, including observer-sphere-plus,
observer-finishes and observer-foils under the weight directory. To resume
new training runs keep both finish weights, training options, geometry and
schedule unchanged. A short CPU interrupted run reproduced all 22 tensors.

The experimental --median-evidence flag for observe.py requires a
--verifier and --tracking-pass. It ranks colours by the lower median
across frames of the mean strongest pixel logits. The area is 24 pixels
at 256 rows and scales with the square of image height. Ties and
nonpositive winners abstain. The usual frame-count rule stays available
and remains the default. This ranking assumes a single small sphere
visible for more than half the clip. Treat the logits as uncalibrated
model scores.

We used seed 130135 at 512×288 during development. Held-out seed 130152
produced the same 51 briefs at both 256×256 and 832×480. Per size, each
of the three surface groups contained 11 colours and six matched controls
without spheres. The mask tests below give the true colour to each
observer and use 540 scorable frames per group across the two sizes.
IoU measures overlap with centre-ray labels. A return requires at least
50% IoU in one of the first three scorable frames after a gap.

| Surface | Original IoU | Mixed finishes IoU | Mixed with shape negatives IoU | Returns in that order |
|---|---:|---:|---:|---|
| Plastic or rubber | 88.30% | 84.99% | 78.02% | 22, 22, 19 of 22 |
| Wood | 70.34% | 80.79% | 79.44% | 20, 19, 20 of 22 |
| Satin metal | 13.34% | 81.44% | 83.57% | 4, 22, 21 of 22 |

In the separate colour selection test, the model with shape negatives
made 92 correct decisions out of 102 with median ranking, up from 76
using positive frame counts. It abstained correctly on all 36 no-sphere
controls. Fixed and scaled pooling areas made identical decisions here.
The mixed model without shape negatives made 88 correct decisions with
the median. It falsely selected a colour on ten absent targets.

For a known small satin metal sphere, try observer-finishes for masks and
observer-foils for median verification. This pairing retained all 22 metal
returns and selected correctly on the 34 metal takes including controls.
Keep observer-sphere-plus for rubber and plastic. Wood masks improved on
average but the mixed model missed one more return. Automatic colour
selection still confuses cyan with teal and purple with magenta. These
controlled results do not establish reliability on arbitrary objects,
materials or footage.

## Reflections of nearby objects

Use --object-reflections in fast or studio quality for an opaque cast
with sharp metal. The renderer traces one reflected ray per visible
metal sample into the other fitted shapes, shades the nearest hit with
its own material and substitutes this light for the studio environment.
The highlight remains. Object shadows, if enabled, affect both surfaces.
Miss rays still see the studio environment. The ground, recursion,
glass and rough finishes are outside this mode. Existing geometry and
material weights are reused. No additional training is required.

Run mirror_views.py with the geometry checkpoint, component response
checkpoint and a new folder. The panels show the default, reflection
enabled and absolute RGB change amplified four times. A red ball passed
a white sphere and cylinder in fixed views and a cube and cone with
tracking. At each size all four 32-frame segments decoded with a moving
difference signal. Maximum changed pixel counts per frame, threshold
above 1/255 in any channel, using one camera sample with shadows:

| Size | Sphere | Cylinder | Cube | Cone |
| --- | ---: | ---: | ---: | ---: |
| 256×256 | 95 | 302 | 126 | 35 |
| 512×288 | 140 | 456 | 160 | 45 |
| 832×480 | 396 | 1262 | 450 | 122 |

All 384 pairs had identical primary ID and range tensors with no RGB
change outside visible metal before encoding. The cylinder shows the
effect most clearly. The cube reflection is often hidden behind the
ball. Coverage alone does not measure perceived quality. A separate
832×480 studio take with a rolling wooden sphere and cylinder used
1193 MiB peak allocated CUDA memory with centre-ray buffers. All twelve
previous studio videos reproduced byte for byte with the option off.

## Distinguishing reflections from direct views

The sphere observer can see a convincing ball where only a reflection
exists. For native takes with buffers and object reflections, direct.py
now exports a separate boolean mask of **visible non-spherical metal**.
The observer checks its video digest and dimensions before use. It
reads no target IDs, depth, cue names or visibility labels from the
renderer. The guard is an assisted measurement. RGB-only inference
remains the default and is still needed to assess the network itself.

With --tracking-pass --reflector-guard, the primary mask excludes the
reflector exactly. Colour verification additionally excludes a margin
of about two pixels per 256 rows to suppress edge spill from highlights.
A preliminary 256-square run (seed 92848) had three spurious pink votes
on eleven backlit reflection-only takes without this margin. A direct
metal sphere remains eligible, including any reflection on its surface.
This assumes a single sphere of interest surrounded by other shapes.

Reproduce the final comparison using check_reflectors.py with the kit
weight root, a fresh output root, --seed 93149 --edge-margin and each
combination of --lighting front or back and --resolution 256x256 or
832x480. Each group uses eleven colours and a randomly angled metal
cube. The same 33 layouts are reused across conditions, yielding 132
decoded 32-frame clips. Camera rays are checked for zero direct target
pixels in the reflection-only group and a visible target in every frame
of the two positive groups. The masks use the supplied colour cue.
The separate palette vote chooses a colour or abstains.

Across 1,408 reflection-only frames the original sphere-plus observer
reported 1,339 false detections and observer-foils reported 878.
With the auxiliary mask both reported zero. Observer-foils abstained
on 44 of 44 reflection-only colour votes, up from 16 of 44.

| Direct subject and light | Mask network | RGB IoU | Assisted IoU | Correct RGB / assisted votes out of 22 |
|---|---|---:|---:|---:|
| Rubber, front | sphere-plus | 82.65% | 88.19% | 16 / 18 |
| Rubber, back | sphere-plus | 14.54% | 16.25% | 16 / 4 |
| Sharp metal, front | foils | 51.46% | 56.87% | 12 / 12 |
| Sharp metal, back | foils | 43.96% | 49.13% | 12 / 10 |

All votes use observer-foils with median evidence. Reflections can supply
a strong colour cue even when the directly visible subject is poorly
lit. Use the guard for native masks and review backlit shots manually.
An accepted colour alone is weak evidence for correct localization.

## Lighting along the depth axis

Use "under light from the front", "under light from the back", "under
light from the back left" or "under light from the back right". These
directions are relative to the stage. Front is positive Z. Centre is an
alias for front. A light moving from front to back passes overhead, with
a smooth start and stop. The reverse path uses the same positions in
reverse. Only opposite directions can be paired in a sweep.

check_light_depth.py renders both directions on orange rubber, wood and
metal spheres. Across twelve 32-frame studio exports at 256×256 and
832×480, IDs and range stayed identical. Mean absolute differences in
decoded foreground RGB after reversing playback were 0.32 to 0.59 on
a 0 to 255 scale. The two lighting endpoints differed by 7.14 to 56.42.
The strongest change was on rubber. Studio reflections dominate metal.

## Returning from occlusion in backlight

Two 40,921-parameter sphere observers were trained from scratch for
5,000 steps on 5,120 synthetic frames each. Both include 1,536 extra
frames with reflective metal, varied lighting and some offscreen targets.
The combined variant also uses learned wood, rough metal, small distractor
shapes and reverses the depth component of the key light with probability
0.35 in the original scene generator. Geometry and colour draws stay
paired. To reproduce from native_v03, set W to the native-v03 weight
directory and use fresh output folders.

    python observer.py "$W/edges2/geometry.pt" spec --sphere --varied --hard-negatives --reflections --steps 5000
    python observer.py "$W/edges2/geometry.pt" combined --sphere --varied --hard-negatives --reflections --backlight --steps 5000 --finishes "$W/wood-uniform/texture.pt" "$W/frost-informed/reflection.pt" --shape-negatives

The kit names these checkpoints observer-spec-dev and observer-combined.
The first used a pilot script. All 48 CPU examples checked against the
integrated generator matched exactly. A small interrupted run reproduced
all 22 parameter tensors on resume.

check_return.py used development seed 740149 and held-out seed 740382.
For the held-out comparison run with --candidate observer-combined and
--seed 740382 for each of --resolution 256x256 and --resolution 832x480.
The camera moves sideways and forward while a backlit sphere crosses
behind a foreground cube in front of a reflective cylinder. Eleven
colours, three finishes and two sizes produce 66 clips. Each finish
has 544 scorable frames and 136 fully hidden frames. RGB-only IoU below
uses the known colour. Returns require 50% overlap within the first
three scorable frames after the gap.

| Network | Rubber | Sharp metal | Wood | Returns / 66 | Hidden false detections / 408 |
|---|---:|---:|---:|---:|---:|
| Sphere plus | 18.47% | 5.14% | 6.64% | 30 | 36 |
| Finishes | 51.49% | 64.76% | 47.57% | 47 | 11 |
| Foils | 15.58% | 63.35% | 38.53% | 43 | 56 |
| Reflection pilot | 75.80% | 55.11% | 2.35% | 23 | 0 |
| Combined | 79.51% | 63.92% | 77.72% | 61 | 2 |

On the earlier 102 material clips the combined observer scored 86.00%
IoU on rubber and plastic, 86.01% on wood and 82.66% on satin metal.
It recovered 64 of 66 returns. Its median colour vote got 87 of 102
correct with two false selections on 36 absent takes. Foils still has
the stronger colour result at 92 of 102. Try combined for known-colour
masks under backlighting and keep the separate colour verifier.

A separate regression on the 44 reflection-only takes is essential.
The combined network reported the reflected sphere on all 1,408 frames
in RGB-only mode. With --reflector-guard all 44 colour votes abstained
and no frame had a false detection. A good return score does not imply
reliable separation of mirrors from real objects.

## Circular rolls

"A medium orange wooden ball rolls clockwise around a large white metal
cylinder" describes one full turn. Counterclockwise is also supported.
The ball starts nearest the camera at positive Z. Clockwise, as seen
from overhead with positive X to the right and positive Z down, starts
towards negative X. A fixed camera watches the path. A tracking camera
follows the ball in depth and sideways. Travel anchors and additional
obstacles are excluded. Pace, easing and cuts preserve the same path.

The ball rolls without slipping. The path radius clears the obstacle's
footprint, including a cube's corners, by at least 0.12 scene units
after accounting for the ball radius. Each frame stores a 3×3 local to
world orientation. A full circuit returns the centre to its initial
position. Material orientation generally changes. Only the wood shader
has directional surface detail that shows the rotation.

check_circle.py compares the analytical pose with rotations integrated
along 128 short chords per frame interval. Mean Frobenius distance was
0.00000346, versus 2.295 for rolling only along X and 2.344 for a frozen
texture. Independently, the material point at floor contact stayed below
1e-7 scene units of slip per radian in the CPU tests.

Eight studio prompts per size covered four sharp metal obstacles with
object shadows and reflections, a fixed clockwise orange take and a
tracking counterclockwise green take. At 256×256, 512×288 and 832×480,
all 24 clips decoded with 32 frames each, clear borders and identical
first and last depth and ID buffers. On 722 scorable frames, combined
RGB sphere masks reached 81.51% IoU versus 35.03% for finishes. Both
recovered all 18 returns. Combined made six false detections in 42
fully hidden frames, even with the guard. These tests couple camera,
colour and direction and cannot isolate their individual effects.

All six false detections came from the orange take around a white metal
sphere. The guard deliberately leaves spherical metal eligible. The
twelve earlier studio clips reproduced byte for byte.

## Optional motion blur

Use --motion-blur with take.py or direct.py for moves, rolls, passes,
bounces and collisions.
The renderer samples a half-frame exposure at five equally spaced midpoint
times. It recomputes body pose, camera, light, shadows and reflections
at those times and averages the rendered RGB before grading. This is an
approximation in renderer colour space. Cuts keep one camera per frame.
The first and last frames stay sharp to retain the requested endpoints.
Depth, object labels and visibility counts refer to the centre instant.
A blurred edge can extend beyond the labelled silhouette.

check_shutter.py tested a fixed and a tracking circular roll, an eased
pass under moving light and a straight roll with a camera cut. On 28
selected frames at 256×256, mean absolute full-image RGB error against
48 time samples fell from 0.300 to 0.031 on a 0–255 scale. Every sampled
frame improved. The reference uses the same renderer and one ray per
pixel. This measures temporal sampling error.

The eight paired studio takes at 256×256 and 832×480 had identical
centre labels and ranges, with 128 decoded comparison frames per size.
Four 832×480 takes took 13.5 seconds in total for loading and rendering
on the local GPU with blur disabled and 40.5 seconds with it enabled.
Keep blur optional. It softens fast grain rotation visibly.

For bounces and collisions each sample advances from the previous
integer state using the existing contact solver, including the chosen
rebound controller. This avoids drawing a straight segment across a
bounce. The 64 samples around first floor impacts matched ballistic
heights within 1e-10 scene units. Straight interpolation had mean
absolute height error 0.0475 on the same samples. The four shutter
offsets around each of 208 scheduled impacts kept spheres separated
and above the floor. Unscheduled contact times still depend on the
solver's finite time steps.

check_shutter.py --impacts compares two collisions and two bounces,
including a learned high rebound with a tracking camera. Full-image
RGB error against 48 samples fell from 0.137 to 0.038 on the 0–255
scale across 28 selected 256×256 frames. All 28 improved. The highest
residuals occurred during tracking. Sharp and blurred exports use
the same underlying motion and centre buffers.

## Thin-lens focus

Choose --focus first, second or third to follow a named subject in
prompt order. To pull focus between subjects use --focus first-to-second
or another ordered pair. The lens follows the subject even if it is
temporarily hidden. The focus plane is perpendicular to the optical
axis. We estimate a visible face at the centre depth minus one radius
(0.7 radii for a sphere). This is approximate for angled and curved
faces. Pulls interpolate reciprocal distance with smooth endpoints.
--aperture controls the radius in scene units, default 0.16, maximum
0.25. Omit both options for the original pinhole render.

The renderer traces new primary and secondary rays from points on the
aperture. Each ray for a pixel converges on its pinhole intersection
with the focal plane. Six inner and ten outer samples are held stable
across frames. With motion blur, four lens points form two perpendicular
pairs at each of five exposure times. Endpoints keep the ordinary 16
samples. The centre ray still supplies the ID and depth buffers. At
defocused edges, RGB may include other surfaces. Take metadata records
the focus distance and aperture sample count for each frame.

check_aperture.py measures RGB error against 96 lens points per exposure
time on four held-out views with two target choices each. Mean absolute
error on foreground pixels at 384×224 fell from 1.728 levels with pinhole
rays to 0.379 with opposed spiral samples and 0.269 with two rings at the
same sampling budget. Rings improved all eight cases. These values use
the same scene renderer and measure sampling accuracy only.

check_focus.py generated paired 32-frame studio shots. The fixed shot
pulls focus from a wooden sphere to a wooden cube. At 832×480, the mean
absolute difference from the decoded pinhole view grew from 0.63 to 8.96
levels on the sphere and fell from 6.50 to 0.78 on the cube. The same
direction held at 256×256 and 512×288. Loading and rendering at 832×480
took 24.0 seconds with the lens versus 3.1 seconds without it on this
GPU. At 256×256 we also tested a tracking shot through occlusion and
a circular roll with simultaneous motion blur and reflections. All
five pairs had identical centre ID and range buffers. Inspect the
included 512×288 pull and 256×256 combined take under focus-rings.

For faster previews, add --lens-preview to a focused studio take. It
assigns different aperture positions to the four spatial samples of each
pixel. Each pixel still covers the same aperture, with fewer rays per
aperture point. The centre buffers were identical in all five paired
shots. Decoded foreground mean RGB differences ranged from 0.69 to
1.32 levels out of 255 compared with full lens sampling. On this GPU
the 832×480 focus pull took 7.65 seconds including loading, down from
24.02 seconds. Use full sampling for final shots when fine silhouettes,
thin reflections or defocused grain matter. Preview has the largest
frame-to-frame discrepancies in the tracking shot.

## Ambient light at floor contact

Add --ambient in take.py for opaque upright objects. The feature
darkens the ambient component of the floor near an object. It uses
the union of direct shadow rays for the 68% key component and estimates
how much of the remaining 32% fill is blocked. It does not model indirect
colour transfer, transparent materials or occlusion on other objects.

The two networks learn from scratch using 65,536 local points and 1,024
cosine-weighted directions per point. The 3,000-step candidate adds
angular edge features, radial symmetry for round objects and wider hidden
layers. Checkpoints save weights, optimizer, sampling state and training
configuration every 500 steps. A reduced CPU run interrupted at step 500
and resumed to 503 matched all six tensors of the uninterrupted run.

    python ambient.py "$W/edges2/geometry.pt" ambient-run --previous "$W/ambient-pilot/ambient.pt"
    python check_ambient.py "$W" ambient-test.json --seed 91705
    python check_ambient.py "$W" paired --resolution 256x256

The held-out test used 4,096 points per shape and 4,096 reference rays
per point. Absolute error is measured as a fraction of blocked fill.

| Shape | Pilot mean | Candidate mean | Candidate 99th percentile |
|---|---:|---:|---:|
| Sphere | 0.00130 | 0.00097 | 0.01056 |
| Cube | 0.00335 | 0.00138 | 0.01171 |
| Cylinder | 0.00155 | 0.00089 | 0.00872 |
| Cone | 0.00150 | 0.00095 | 0.01168 |

Use the analytical expression for spheres, which scored 0.00037 mean
error against finite ray sampling. Other shapes blend to that approximation
between four and five radii along the largest local coordinate. Errors
can concentrate near contact edges. Peak cylinder error rose from 0.079
to 0.087 despite its lower mean.

On 24 held-out two- and three-object layouts, adding and capping the
blocked fractions gave mean error 0.00372, compared with 0.00427 for
independent transmission and 0.01512 for taking the maximum. Addition
can double-count overlaps. For the 12 paired shots covering three sizes,
all 384 decoded frame pairs had identical centre ranges and instance
IDs. The effect is subtle. The comparison reel shows the original,
ambient enabled and positive darkening amplified twelve times.

### Contact edge refinement

A sideways camera test exposed an error of 0.37 in estimated blocked
fill just below a cone rim. The gap between the fitted base and floor
can be smaller than the smallest training gap. For the narrow band
within 4% of the radius of a base edge and within 8% of the radius of
the ground, the renderer now blends in a 512-ray estimate. The largest
weight is at contact. This extra work applies to cubes, cones and
cylinders only.

check_ambient.py --contact compares 11,100 locations per shape to 4,096
rays. The grid deliberately concentrates on the boundary and includes
both sides of the footprint. Mean absolute error on that grid fell
from 0.0844 to 0.0012 for cubes, 0.0653 to 0.0016 for cylinders and
0.0578 to 0.0019 for cones. The grid was used to tune the correction.
The separate 24-layout comparison above uses seed 91705.

## Studio floor materials

Use --floor oak, stone or slate in take.py or direct.py. These synthetic
patterns repeat every six world units. The renderer prefilters them once
per shot and samples two adjacent detail levels along an eight-point
line per ray. A fixed camera reuses the unlit floor. Soft shadows and
optional ambient occlusion still update with moving objects. The default
grid and the trained weights remain unchanged. The fitted solver supports
one glass object over these surfaces. Specular environment lighting
does not include these patterns.

Run from native_v03 with a fresh destination and a trusted weight folder.

    python check_ground.py ../output/native-v03 study --resolution 256x256 512x288 832x480

Against 8×8 supersampling on four 256×256 translated views, mean channel
errors in 8-bit levels on the floor within 16 units were as follows.
Temporal error measures the mismatch in consecutive frame differences.

| Floor | Single sample | Filtered | Temporal single | Temporal filtered |
|---|---:|---:|---:|---:|
| Oak | 4.22 | 0.67 | 2.61 | 0.64 |
| Stone | 2.21 | 0.36 | 3.06 | 0.57 |
| Slate | 1.88 | 0.33 | 2.67 | 0.53 |

Four paired shots per resolution covered tracking behind a reflective
cylinder, orbiting a wooden cylinder, a travelling light and a circular
roll. All 384 paired frames had identical instance and depth buffers.
Three single-frame probes also had identical raw foreground samples.
Antialiasing at boundaries and video encoding can change decoded colours.

| Resolution | Mean grid seconds | Mean textured seconds | Peak grid / textured MiB |
|---|---:|---:|---:|
| 256×256 | 0.99 | 1.03 | 253 / 275 |
| 512×288 | 1.50 | 1.72 | 558 / 581 |
| 832×480 | 3.32 | 3.67 | 1481 / 1500 |

Local GPU measurements include loading and writing each 32-frame take
with buffers. Peaks measure tensors allocated by PyTorch. Single runs
are indicative. The existing sphere observer can misidentify a wooden
cylinder or miss a red wooden sphere against oak. Prefer the exported
instance masks for ground truth.

## Recognizing spheres over textured surfaces

The older verifier missed a red wooden sphere rolling over oak and
sometimes treated a wooden cylinder as a sphere. We trained a separate
40,921-parameter sphere observer from random initialization on 3,584
synthetic images for 5,000 updates. An independent random stream selects
the grid with probability 40% and each procedural floor with probability
20%. The geometry, camera, colour and material draws follow the existing
shape-negative recipe. Keep --floors unchanged on resume.

    python observer.py weights/edges2/geometry.pt observer-floors --steps 5000 --sphere --varied --hard-negatives --finishes weights/wood-uniform/texture.pt weights/frost-informed/reflection.pt --shape-negatives --floors
    python check_finishes.py weights trial --resolution 256x256 --seed 130152 --floors
    python check_finishes.py weights trial-wide --resolution 512x288 --seed 130191 --floors

For evaluation, place observer-floors alongside observer-foils under
weights. Each set uses 33 small spheres behind blockers and 18 controls
without a sphere. The score counts correct colour decisions and correct
abstentions using median evidence over a resolution-scaled area. Mask
IoU is averaged across frames with at least 24 visible target pixels.
A return needs IoU of at least 0.5 within three scorable frames after
complete occlusion. Scores compare observer-foils with observer-floors.

| Set | Correct / 51 | Mean IoU | Returns / 33 |
|---|---:|---:|---:|
| Grid 256×256 | 47 → 48 | .804 → .829 | 31 → 31 |
| Textured 256×256 | 40 → 46 | .667 → .796 | 26 → 31 |
| Textured 512×288 | 42 → 42 | .761 → .805 | 24 → 31 |
| Grid 832×480 | 45 → 48 | .803 → .808 | 29 → 31 |
| Textured 832×480 | 43 → 42 | .730 → .789 | 25 → 31 |

Use the new checkpoint for masks of known small spheres on these
floors. Keep colour verification experimental. At 512×288 correct
positive identifications rose from 26 to 30 but false positives on
the 18 controls rose from two to six. At 832×480, false colours rose
from one to five and the model returned a mask on eight completely
hidden frames. No defaults changed. The 832×480 shots reuse seed
130152. The 512×288 set uses a different seed. These scores do not
cover general footage or large subjects.

In floor-cues/textured/256x256/comparison.mp4, each row shows the decoded
crop, old mask and new mask. Green marks overlap, pink missed pixels and
orange extra pixels. Examples 5, 23, 26 and 41 include a dark wooden
sphere that both observers struggle to locate.

## Separating pale spheres from cast shadows

All six false colours in the textured 512×288 set above were white
votes on stone. Inspecting the masks showed responses near shadows.
A second model, observer-pairs, adds 768 pairs of crops to the 3,584
training images. Each pair keeps the cue, light, camera, floor and
blocker fixed and swaps a sphere for a cube, cylinder or cone. Only
visible sphere pixels have positive labels. Two thirds of floor draws
use stone in expectation. Every third pair asks for white. The remaining
pairs sample the palette. Both inference heights are represented in the
96×96 crops. Training used 5,000 updates from a fresh initialization.

    python observer.py weights/edges2/geometry.pt observer-pairs --steps 5000 --sphere --varied --hard-negatives --finishes weights/wood-uniform/texture.pt weights/frost-informed/reflection.pt --shape-negatives --floors --paired-shadows
    python check_finishes.py weights hold --floors --candidate observer-pairs --seed 130223 --resolution 512x288
    python shadow_review.py weights trial-wide review

Put both checkpoints under weights for evaluation. The review video
shows decoded crops, observer-floors and observer-pairs in that order,
using the earlier mask colours. Every query asks for white. The
comparison below uses the scaled median vote. The first three sets
informed development. The fourth uses 51 new prompt and floor
combinations with the same shot templates.

| Textured set | Correct / 51 | False colours / 18 | Mean IoU | Returns / 33 | False frames while hidden |
|---|---:|---:|---:|---:|---:|
| 256×256 | 46 → 41 | 1 → 2 | .796 → .772 | 31 → 30 | 0 → 0 |
| 512×288 | 42 → 45 | 6 → 2 | .805 → .813 | 31 → 30 | 0 → 12 |
| 832×480 | 42 → 41 | 5 → 3 | .789 → .780 | 31 → 31 | 8 → 3 |
| New 512×288 | 42 → 44 | 6 → 0 | .834 → .821 | 31 → 31 | 6 → 1 |

Keep observer-floors for masks and hue. The paired model removed all
six false colours in the new set but confused several nearby hues.
Use it as an optional second check for the presence of any sphere.
When it abstains, discard the first colour vote and its track. A
positive vote cannot recolour the target or override an abstention
by the first model. This adds another palette evaluation.

    python observe.py weights/observer-floors/observer.pt hold/23/take.mp4 cyan cyan-review --tracking-pass --infer-easing --verifier weights/observer-floors/observer.pt --median-evidence --presence-verifier weights/observer-pairs/observer.pt

The combined rule scored 45, 46, 44 and 48 correct out of 51 in the
four rows above. In the new set it retained all 30 correct positive
decisions and rejected all 18 absent targets. Run without --infer-easing
for tracking-camera examples at the 144-row analysis height. For the
truck camera in example 23 the 192-row check retained cyan despite the
second model voting teal. Example 13 correctly rejected a false white
vote on stone. The gate applies to entire clips. It cannot repair
individual masks during occlusion. Small synthetic tests support
experimentation only. Existing analysis defaults remain unchanged.

## Angular motion on contact

The optional --spin control in take.py and direct.py applies to bounces
and collisions with at least one wooden sphere. The existing learned
geometry, grain, appearance and rebound weights are unchanged. The new
motion comes from a solid-sphere simulation. Its angle in radians is
recorded as roll in each frame. Omit the flag for the earlier behaviour.

A body starts without spin. At the floor, slip equals horizontal
velocity plus radius times angular velocity. The normal impulse limits
how much friction can change the horizontal speed. With inertia
2 m r² / 5, the slip changes by 3.5 times that velocity change. Friction
stops at zero slip. The solver integrates to the end of sliding and then
continues rolling at constant speed. Spin stays constant in flight.
Sphere-to-sphere impulses are normal only. There is no torsional
friction or rolling resistance. For staged collisions the solver adjusts
launch speed when rolling begins before the requested impact frame.
These shots can change translation as well as texture orientation.

Tests cover 208 size and impact-frame combinations, checking contact
time, momentum, energy and spin continuity. A separate sweep of 632
learned rebound requests compared both directions, four sizes and all
integer percentages from 12 to 90. Centres changed by less than 1e-12
world units. Worst horizontal travel error was below 0.00336 units and peak
height fraction error was below 0.000284. The measured travel is the
horizontal displacement to the final sample.

    python check_spin_contact.py weights bounce --resolution 256x256 512x288 832x480
    python check_spin_contact.py weights collision --collisions --resolution 256x256 512x288 832x480
    python check_spin_contact.py weights extra --blur --held --resolution 512x288 832x480

We rendered 36 pairs of 32-frame shots, including 12 pairs with motion
blur. The decoded grain check matches ideal wood templates to an inner
patch of each wooden sphere. It uses known camera calibration, centres
and radii. It receives no angle until scoring. The results measure
consistency with the requested rotation on visible synthetic spheres.
They do not establish real-world rotation tracking.

| Spinning shots | Sphere frames | Mean absolute angle error | Maximum |
|---|---:|---:|---:|
| Bounces at three sizes | 384 | 0.12° | 0.54° |
| Collisions at three sizes | 576 | 0.14° | 2.42° |
| Blurred bounces at 256×256 | 128 | 0.18° | 0.82° |
| Blurred collisions at 256×256 | 192 | 0.33° | 2.92° |

Single-instant matching on a blurred small sphere initially missed
by 66.83°. The revised evaluator averages candidate texture projections
at the five shutter positions using the camera and centre path. It
approximates spin as constant within each exposure. In two further
shot designs at 512×288 and 832×480, all 192 spinning observations
were within 0.71°. All bounce pairs preserved instance and range buffers.
The earlier 24-clip rolling and occlusion regression also passed.

The archive includes spin-samples.png, showing control and spinning
crops for a bounce followed by the same comparison for an impact.
In the two 256×256 shutter folders, metrics.json records the initial
single-instant test and matched.json records the revised measurements,
alternating control and spinning clips for each prompt.

## Smooth tracking through impacts

Use “with a smooth tracking camera” for a moving subject. Ordinary
tracking follows changes of direction immediately. Smooth tracking
allows some movement within the frame so the view can ease through
a bounce or collision. It uses the whole shot, including future poses.
Both modes follow the same action and retain the same underlying model
weights. The lens is fitted separately to each camera path.

The smoother minimizes squared deviations from the original eye and
aim positions plus 24 times the sum of squared third differences. A
natural cubic interpolates between output frames for shutter samples.
Each camera in an edit gets its own trajectory on the action clock.
The filter never blends camera positions across a cut.

    python check_steady.py weights study
    python check_steady.py weights study --resolution 256x256 512x288 832x480

The first command checks 632 rebound requests and 208 scheduled impacts
at each of the three aspect ratios. We project three fixed landmarks
at ground level three units behind the scene origin. For each shot the
peak second and third differences of the projected positions measure
screen acceleration and jerk. These are geometric estimates. The
table reports the largest smooth-to-ordinary ratios and largest
first-subject offsets across the entire sweep.

| Action | Peak acceleration ratio | Peak jerk ratio | Offset as % of picture height |
|---|---:|---:|---:|
| Bounce | 0.305 | 0.100 | 8.26% |
| Collision | 0.262 | 0.069 | 3.01% |

The second command renders five paired 32-frame shots at each size.
The two held-out sizes reuse the same five prompts. All 480 paired
frames preserved object poses, with no geometry in the outer two
pixels. All 30 encoded clips matched the prototype byte for byte.
At 832×480 a cut to a 90% rebound reduced peak background acceleration
from 66.42 to 12.74 pixels per frame squared, with a maximum subject
offset of 39.66 pixels. For the 512×288 eased move, peak jerk slightly
increased from 0.050 to 0.054 pixels per frame cubed. Prefer ordinary
tracking for constant-speed travel and tests needing centred crops.

## Recognizing visible shapes from decoded RGB

The separate shape observer predicts one of five labels per pixel.
It reads the video without prompt text, camera information, colour
queries, depth or instance buffers. Use it to check what is visible
in an opaque native shot. It does not count individual objects, assign
identities or reconstruct the hidden portions of occluded objects.
The existing renderer and its trained weights stay unchanged.

Both observers started from random weights and trained for 5,000
updates on 3,072 synthetic views from the existing native renderer.
We used the same random layouts, camera poses, lighting and materials.
The pilot has 113,385 parameters and directly predicts five classes.
The second model has 227,941 parameters. It learns a foreground mask,
then classifies its soft silhouette into four shapes. This limits
the effect of grain and reflections on shape recognition. The second
model also uses group normalization, a foreground overlap loss and
the most frequent instance per 2×2 block when downsampling labels.
The comparison measures all these changes together.

    python shape_net.py weights experiment-pilot --pilot
    python shape_net.py weights experiment-stage
    python test_shapes.py
    python check_shapes.py weights validation --resolution 256x256 512x288 832x480

In the archive, weights means output/native-v03, containing both
semantic-pilot and semantic-stage. Each training command expects a new
destination. After an interruption repeat it with --resume, the same
step count, device, training inputs and model option. The latest.pt
snapshot saves the model, optimizer and sampling state every 250
steps. In a short CPU test both resumed models reproduced all tensors
of their uninterrupted counterparts.

We selected 96 rows for inference after comparing four settings on
54 development clips. The observer preserves the aspect ratio up to
rounding the analysis width to a multiple of eight. Scores below use
12 further shot descriptions rendered at each size. Each clip has 32
frames. For each class we pooled the pixel intersection and union
across all shots at a resolution, then averaged the four foreground
IoUs equally. Background is excluded from that average.

| Size | Pilot | Two stages | Sphere | Cube | Cylinder | Cone |
|---|---:|---:|---:|---:|---:|---:|
| 256×256 | 44.78% | 90.64% | 87.30% | 94.91% | 86.44% | 93.90% |
| 512×288 | 44.80% | 84.29% | 82.88% | 87.63% | 73.47% | 93.16% |
| 832×480 | 44.98% | 87.85% | 86.60% | 91.72% | 79.22% | 93.87% |

The four right columns describe the second model. Individual shots
can be much worse. The small red wooden ball behind a red cube scored
0.18 IoU at 512×288, and the small teal cylinder scored 0.41 at
832×480. Treat predictions as experimental diagnostics. Continue
using the renderer buffers for exact labels. The included comparison
video shows input and reference on top, pilot and two-stage estimates
below. These results cover synthetic scenes only.

## Reducing shape label changes across frames

Use inspect_shapes.py --temporal with the two-stage checkpoint for
short native shots. It uses up to eight earlier and eight later frames.
Nearby frames with similar local RGB have more influence. It changes
the class vote only where the current frame predicts foreground.
The algorithm uses screen positions without optical flow. Same-colour
objects crossing one another can still borrow the wrong label.
Give it the first frame of each new shot with --cut, counting from one.
It cannot infer the edit list. Single-frame analysis remains the default.

A separate model trained with boundary labels and 1,536 additional
overlap examples reduced mean foreground IoU on both development sets
at every size. We retained the two-stage model and compared temporal
windows of two, four and eight frames on each side, with and without
colour weighting. The eight-frame colour-weighted option improved
foreground IoU across all six development comparisons.

    python check_temporal.py weights held --resolution 256x256 512x288 832x480

The held-out test uses 12 further prompts per size including two
camera edits. The change rate counts predicted label changes at screen
pixels whose ground-truth foreground class stayed the same between
adjacent frames. It includes switches to and from background. A stable
wrong answer also scores well on this measure, so review both columns.

| Size | Mean foreground IoU before → after | Change rate before → after |
|---|---:|---:|
| 256×256 | 85.72% → 88.04% | 5.34% → 3.29% |
| 512×288 | 86.91% → 89.74% | 5.79% → 3.02% |
| 832×480 | 86.63% → 88.90% | 4.83% → 2.87% |

All 1,152 frames preserved the original predicted foreground mask.
The comparison video shows the source and reference above the
single-frame and temporal labels. Use the numerical label arrays
for analysis as the preview compresses boundaries.

## Floors viewed through glass

Fast and studio quality trace the refracted exit ray to the floor.
Only rays that reach a visible part of the floor contribute to its
texture footprint. The sampler estimates slopes from the same aperture
origin and uses a one-sided difference at silhouettes and large jumps.
The existing opaque subject can still occlude this floor through glass.
Total internal reflection uses studio lighting. There are no caustics,
recursive bounces or learned ambient occlusion on glass.

    python check_transmission.py weights glass-floor --resolution 256x256 512x288 832x480

For each of three materials, four shapes and two camera positions,
compare 128-square images to 64 point samples per pixel using the same
fitted geometry. Measure RGB absolute error in 8-bit units only where
all reference rays hit glass. This tests sampling, not physical accuracy.

| Shape | Point | Standard gradients | Masked gradients |
|---|---:|---:|---:|
| Sphere | 2.431 | 0.532 | 0.522 |
| Cube | 2.686 | 1.124 | 1.073 |
| Cylinder | 3.068 | 1.035 | 1.001 |
| Cone | 1.724 | 1.653 | 1.653 |
| Mean | 2.477 | 1.086 | 1.062 |

Filtering accounts for most of the gain. The masked estimate helps
the cube and cylinder most. Cone error increased by 0.0004 against
standard gradients. Reflected areas and face boundaries still limit
accuracy.

Nine matched grid and material pairs covered a moving glass sphere
with shutter blur, an orbit around a cube with tiled lens preview,
and a wooden sphere passing behind a glass cylinder. All 18 clips
decoded to 32 frames. Centre-ray range and identity matched exactly
across 288 paired frames. At 832×480, load and export took 6.57 s
for oak, 10.30 s for stone and 4.20 s for slate on the test GPU.
The moving sphere on the default grid and the opaque wooden cylinder
on stone each reproduced their prior 256×256 MP4 and NPZ byte for byte.
The research archive includes a 256-square comparison reel under
glass-floor and the per-resolution measurements.

## Checking a take against its controls

Before writing verified.json, take.py replays the timeline from the
requested scene and compares the saved camera, ordered object attributes,
light and focus distance at each frame. It checks the requested framing,
shutter, lighting options and other settings alongside video decoding
and optional buffer validation. The report now includes the prompt and
ambient switch. This catches mismatched sidecars and export mistakes.
The replay shares the planner with the renderer, so it cannot determine
whether a viewer would interpret the prompt or motion the same way.

Checked 42 grid and floor takes across all three sizes, then two 512×288
smooth tracking shots with learned rebound, spin and shutter blur. The
regression suite also tests missing fields and swapped identities.

## Matched lighting review

Compare the earlier appearance checkpoint with relight-632-components
on six synthetic briefs. The analytic material shader supplies a separate
reference. All three share the fitted geometry, shadow solver and camera.
This isolates the lighting model within the native renderer. It does
not compare against Wan or measure real-world fidelity.

    python compare_checkpoints.py weights matched --resolution 512x288
    python blind_review.py build matched/comparison.json panel
    python blind_review.py score panel/private.json scores.json

Use fresh folders for each run. The standalone review randomises brief
order, balances which checkpoint appears on the left, and checks lossless
WebP against the original decoded RGB for each of 192 paired frames.
The private key maps individual shots and records all attempt durations.
The score reader rejects mismatched review IDs and incomplete ratings.
Browser fixture tests covered navigation, playback, seeking, rating
retention and export data. Human scores remain blank.

All 54 clips decoded at 16 fps for 32 frames. Instance and distance
buffers matched the analytic reference exactly. Mean absolute RGB
errors use 8-bit decoded foreground values, averaging briefs equally.
Temporal error measures changes in the residual where the visible ID
stays the same at the same pixel. It does not track surface points.

| Output | Checkpoint | RGB error | Temporal error | Peak MiB | Seconds per clip |
|---|---|---:|---:|---:|---:|
| 256×256 | Earlier | 0.623 | 0.649 | 252 | 0.663 |
| 256×256 | Current | 0.588 | 0.616 | 252 | 0.650 |
| 512×288 | Earlier | 0.576 | 0.618 | 555 | 1.326 |
| 512×288 | Current | 0.520 | 0.567 | 555 | 1.233 |
| 832×480 | Earlier | 0.488 | 0.526 | 1466 | 2.929 |
| 832×480 | Current | 0.446 | 0.492 | 1466 | 2.905 |

Timings include studio rendering, encoding and buffer export with both
models resident. They exclude loading and verification. Candidate order
alternates after each analytic render. All clips passed on the first
attempt. One run per brief cannot resolve small timing differences.

Keep the current checkpoint as the default. It reduced mean foreground
error at all three sizes and on 14 of 18 brief-size pairs. The white
metal cone regressed at every size. Most differences are below a single
RGB level on average, so an improvement in perceived quality remains
unproven. The front-facing cube also reads as a flat square at mid-shot.

## Fitting compact lighting functions

The white metal cone regression motivated an optional fit constrained
to the known synthetic shading family. For each finish, learn a highlight
amplitude and exponent, a diffuse bias and slope, and a constant, scale
and exponent for both clear and tinted grazing reflections. These 30
parameters replace 3,228 in the default response network. This tests
recovery of a known function from synthetic samples. It gives no evidence
of generalisation to real footage or unknown material families.

    python appearance.py compact-634 --objective lobes --seed 634 --steps 1500
    python appearance.py compact-635 --objective lobes --seed 635 --steps 1500
    python relight.py weights/edges2/geometry.pt compact-light --seed 88152 --pair weights/relight-632-components/response.pt compact-634/response.pt --pair weights/relight-633-components/response.pt compact-635/response.pt
    python compare_checkpoints.py weights comparison --pair relight-632-components compact-634 --resolution 832x480

Train from scratch on component targets with mean squared error. The
first pilot had rubber MAE 0.000883 at seed 634. Reducing the initial
highlight amplitude fivefold brought both seeds below 0.00000008 on
each finish. Checkpoints include optimiser and sampling state every
500 updates. The tests cover exact interrupted CPU replay.

Across four environments and two seeds, mean unencoded foreground MAE
fell from 0.000818 to 1.72e-8 and temporal MAE from 0.001075 to 1.89e-8.
Seed 634 had the lower validation mean. Repeating the six matched briefs
at each size gave these decoded results. This is a regression set used
in development. The independent angular and moving-view check above
used a fresh evaluation seed.

| Size | Default RGB MAE | Compact RGB MAE | Default seconds | Compact seconds |
|---|---:|---:|---:|---:|
| 256×256 | 0.5880 | <0.0001 | 0.693 | 0.657 |
| 512×288 | 0.5195 | <0.0001 | 1.180 | 1.096 |
| 832×480 | 0.4455 | 0.0168 | 2.905 | 2.639 |

Fifteen of 18 compact MP4s matched the analytic exports byte for byte.
The 832×480 cone improved from 0.715 to 0.100. Geometry stayed identical.
Peak allocated GPU memory at 832×480 remained 1466 MiB. Single-run times
include encoding and buffers. Use --compact-response for close synthetic
shader matching. Keep the general neural response as the default while
exploring less constrained lighting.

## Three-quarter camera views

    python check_quarter.py weights quarter --resolution 256x256 512x288 832x480

A three-quarter left or right camera sits six units from its target,
38 degrees off the front axis and 24 degrees above level. The side
describes camera position. This changes perspective while preserving
the original animation. The existing bounds check selects a single
field of view per camera. Cuts preserve the action clock. Passes
retain the original camera restrictions to preserve overlap.

Four matched 32-frame scenes at three resolutions produced 24 clips.
The violet cube from the lighting comparison showed at most two faces
from the front. Angled views showed three in every frame. Reconstructing
hits from the range buffer, the smallest face occupied at least 16.78%
of the moving cube and 23.19% of the stationary wooden cube. In decoded
frames the mean per-channel range across face colours was 91–93 levels
and 44–46 levels respectively. The minimum frame margin across the
angled takes was 3.125%. Both subjects remained directly visible in the
angled glass and collision scenes. The frontal glass shot shows the ball
by refraction, so its pixels there carry the glass ID. The paired shots
retained identical object states throughout.

## Optional reflection environments

    python check_environment.py weights env-balanced --resolution 256x256 512x288 832x480

Use --environment softbox, sunset or overcast with take.py or direct.py.
The shared synthetic probes also serve relight.py. The benchmark still
uses their original intensities. For generation, softbox adds fill and
overcast reduces exposure below the horizon. Sunset uses the raw probe.
These maps supply reflected light on plastic, glass and metal.
Nearby object hits override the distant map. Refracted views and the
indirect part of key shadows use the same setting. This is a surface
control. It leaves the stage, floor texture and key unchanged. The
original rough metal network remains specific to studio reflections.
Alternate lighting uses a separate network described below.

A raw overcast pilot turned the white metal cylinder almost completely
white. At 256 square, 88.21% of visible subject pixels had all decoded
channels at or above 250. Adjusting exposure reduced that fraction to
zero while retaining the shape of the horizon. This check measures
near-white pixels, so individual channels can still saturate.

Across three resolutions, all 12 pairs retained identical scene metadata
apart from environment, and identical instance, reflection and range
buffers for all 384 matched frames. At 832×480, mean foreground changes
in 8-bit RGB were 38.23 for softbox on orange metal, 8.63 for sunset on
the glass crossing, 51.30 for overcast on the reflective pair and 2.22
for sunset on violet plastic. These differences measure the strength
of the effect. No human preference test was performed.

## Learned rough reflections under alternate lighting

    python reflection.py weights/maps-basic --mode maps-basic --seed 561 --steps 3500
    python reflection.py weights/maps-sky-long --mode sky --seed 561 --steps 7000
    python check_maps.py weights held --resolution 256x256 512x288 832x480

Use fresh training directories. For inference, take.py selects the kit
checkpoint. With direct.py pass --reflection weights/maps-sky-long/reflection.pt
for softbox, sunset or overcast and weights/frost-informed/reflection.pt
for studio. Nearby object reflections still require sharp metal.

The new network predicts three RGB triples from reflected direction and
spread. Each target averages 128 perturbed directions per ray. The basic
model uses four inputs. The selected model adds projected strip width,
horizon and sky features. At 3,500 steps the projected and sky models
reduced angular MAE from 0.00631 to 0.00360 and 0.00315 respectively
against 4,096 samples per ray. At 7,000 steps the sky fit reached 0.00207.
A fresh GPU replay reproduced all parameters exactly. The comparison
below combines the feature and training-duration changes.

We evaluated three new scene briefs at three resolutions, 32 frames each.
All 27 exports preserved their respective camera, object, range and ID
data. The reference integrated 1,024 directions per ray. RGB errors use
directly visible rough-metal pixels in decoded frames, averaged over each
clip. Temporal error is the change in residual on pixels that remain on
the metal. The metric excludes the view through glass.

| 832×480 shot | Basic RGB | Selected RGB | Basic temporal | Selected temporal |
|---|---:|---:|---:|---:|
| Satin cylinder under softbox | 1.502 | 0.364 | 2.374 | 0.606 |
| Polished cube at sunset | 1.598 | 0.944 | 0.353 | 0.314 |
| Rough sphere behind glass under overcast | 1.104 | 0.798 | 1.494 | 1.129 |

Across all nine combinations RGB MAE fell from 1.435 to 0.767 and
temporal MAE from 1.486 to 0.788. The sunset cube still showed very
dark side faces in the reference and both fits. Studio collision video,
scene metadata and buffers reproduced the preceding kit byte for byte.

## Sunset reflection fill

    python check_environment.py weights fill-final --fill --resolution 256x256 512x288 832x480
    python check_environment.py weights fill-independent --hold --resolution 256x256 512x288 832x480

The optional sunset-fill environment mixes 55% of the sunset probe
with 20% of the cloudy probe and adds 0.12 neutral radiance. Averaging
over the roughness kernel commutes with this affine transform. The same
mix works on the predicted RGB triples without training another network.
The original sunset setting remains available.

We compared 32-frame shots with identical poses and buffers, measuring
the fraction of visible subject pixels below 16 in decoded Rec.709
weighted RGB and the fraction reaching 250 in any colour channel.
Values below are averages of frame percentages. They are diagnostic
thresholds, not measurements of physical exposure.

At 832×480 the initial blend raised bright-channel coverage on the
satin white sphere from 15.47% to 24.06%. Reducing the sky contributions
brought it to 6.96%. On the sharp yellow cone the final mix reduced
the same measure from 22.30% to 13.57%. The polished orange cube
dropped from 71.36% dark pixels to zero. All four development shots
showed under 1% dark pixels with fill at all three resolutions.

Three further shots at each size tested the selected mix without
retuning. At 832×480, the cyan cylinder went from 53.49% dark pixels
to zero. A tracked collision went from 30.74% to 11.73% with bright
channels dropping from 6.06% to 0.95%. The green cone showed neither
extreme with either setting. The fill reduces contrast and can mute
the sky colour. It does not guarantee shadow detail on every subject.

## Prompt-driven stage settings

    python check_stage.py weights stage-verified --resolution 256x256 512x288 832x480

Use "on an oak floor" or "with softbox reflections" individually or
together after easing and before the light or camera. The phrase
"with filled sunset reflections" selects --environment sunset-fill.
Explicit flags and prompt values must agree. Only subject modifiers
supply colour provenance, because stone, slate and sunset are also
registered colours.

Four briefs at three sizes produced twelve pairs of 32-frame takes.
Prompt and flag variants chose the same weights, produced identical
MP4 and buffer bytes and agreed on scene metadata except for the
prompt text. The 256-square cube reproduced the preceding kit via
flags. Its prompt version also matched the direct.py CLI including
the JSON sidecar. This checks the defined grammar, not free-form text.

## Recognising glass and alternate lighting from decoded RGB

    python shape_net.py weights semantic-mixed --mixed --steps 5000
    python check_mixed.py weights mixed-validation --resolution 256x256 512x288 832x480

Use a fresh training folder under the weights root. Keep the earlier
semantic-stage checkpoint for comparison. To reuse the original opaque
suite, add --previous followed by the temporal-held folder.

Trained a new 227,941-parameter observer from scratch. The original
3,072 synthetic views were supplemented with 2,048 views including
clear or tinted glass, sharp or rough metal, alternate reflection
lighting and empty stages. The architecture and step count stayed
fixed. Training saves model, optimiser and sampling state every 250
updates. The resume test checks exact CPU recovery and rejects a
different training set.

Both observers used the same temporal votes and camera cuts. Each
resolution included eight new glass shots, four new metal shots and
twelve previous opaque controls, all 32 frames each. Ground truth is
the first surface ID converted to shape. Input is decoded RGB alone.
The table gives mean intersection over union across the four foreground
shape classes, pooling pixels within each suite.

| Size | Glass old | Glass mixed | Metal old | Metal mixed | Controls old | Controls mixed |
|---|---:|---:|---:|---:|---:|---:|
| 256×256 | .464 | .863 | .694 | .893 | .880 | .867 |
| 512×288 | .434 | .859 | .722 | .905 | .897 | .881 |
| 832×480 | .457 | .883 | .646 | .906 | .889 | .888 |

The mixed observer improved binary foreground overlap and reduced label
changes on stable foreground pixels in all nine comparisons. At 832×480
the glass suite change rate fell from 5.02% to 2.38%. The opaque controls
lost up to 1.60 percentage points of mean shape overlap. Prefer mixed
for glass and reflective scenes. Keep the original for opaque controls.
A transparent cube over a green ball still produced holes and incorrect
shape labels. Use renderer buffers for authoritative identity and depth.

## Comparing two observers and voting at several scales

    python check_mixed.py weights paired-heads --joint --resolution 256x256 512x288 832x480
    python check_mixed.py weights scale-validation --multiscale --resolution 256x256 512x288 832x480

First we averaged the class logits of semantic-mixed and semantic-stage
on the same mixed silhouette. This improved all three development suites
at 256 square. On 18 fresh briefs at three sizes, widescreen glass
accuracy fell substantially. In the 832×480 glass group the mean shape
intersection over union dropped from .749 to .640. On one glass cylinder
the class overlap fell from .657 to .029. The joint approach remains
a benchmark only.

Next we compared additional input heights of 80, 112 and 128 pixels
on those 54 development clips. We chose to use all three alongside
the existing 96-row pass. Each scale pools temporal evidence separately
within camera cuts. The votes are combined at 112 rows. Final foreground
membership comes exclusively from the 96-row pass.

A further 18 new briefs, each rendered for 32 frames at three sizes,
compared the mixed observer using temporal votes at one or four scales.
All 1,728 foreground masks matched. Each score averages the four
foreground class overlaps across a group of six shots.

| Size | Glass one | Glass four | Metal one | Metal four | Opaque one | Opaque four |
|---|---:|---:|---:|---:|---:|---:|
| 256×256 | .914 | .917 | .814 | .831 | .889 | .932 |
| 512×288 | .899 | .883 | .793 | .835 | .842 | .837 |
| 832×480 | .908 | .894 | .802 | .837 | .884 | .848 |

Four scales helped the mixed observer on metal at every size. The older
semantic-stage observer still led the metal suite at the two smaller
sizes. Widescreen glass and opaque cases favoured one scale. Mean overlap
over the nine comparisons rose from .860 to .868. On the last metal shot
at 832×480, median GPU inference time over five warm runs rose from 44.6
to 160.8 ms per clip, excluding decoding. Peak allocated memory went
from 159 to 161 MiB. Keep single-scale analysis as the default.

## Shape recognition after disappearance

Run from native_v03 with a fresh destination.

    python check_returns.py ../../output/native-v03 new-returns --resolution 256x256 512x288 832x480

We repeated 16 held-out scenes at three sizes (32 frames each).
For each internal gap with no first-surface pixels, we checked for a
correct shape label on at least half the subject's visible pixels in
any of its next three scorable frames. A scorable frame requires
round(24 x (height / 256)^2) visible pixels. Intervals must have
scorable frames on both sides before another gap. Frame numbers start
at one. For unique shapes, we also counted hidden subject-frames with
at least that many pixels incorrectly carrying the missing shape.

| Size | Returns within three, frame / temporal / extended | False hidden labels, same order | Mean shape IoU, same order |
|---|---|---|---|
| 256x256 | 7 / 8 / 8 of 18 | 12 / 12 / 12 of 170 | .7855 / .8248 / .8231 |
| 512x288 | 11 / 12 / 12 of 18 | 15 / 15 / 23 of 168 | .7742 / .8260 / .8194 |
| 832x480 | 11 / 13 / 12 of 18 | 14 / 13 / 26 of 168 | .7911 / .8227 / .8149 |

Keep ordinary temporal voting for review. It recognized 33/54 returns,
including only 11/54 on the first scorable frame. Doubling the voting
radius and increasing colour sensitivity gave 32/54 with 61 false
hidden labels versus 40. Foreground masks were identical. The extended
variant stays experimental. The 54 events include repeated scenes at
different scales. The observer uses future frames within a shot and
predicts shape classes. Instance IDs come from reference buffers for
scoring only. A gap can also mean a camera exit or an intervening glass
surface. These scores do not establish independent identity tracking.

Each returns.mp4 shows decoded RGB, first-surface reference, ordinary
temporal and extended predictions from left to right. See QUICKSTART.md
for a frame-by-frame visibility review.

## Matched pause comparison

    python check_pause.py ../../output/native-v03 new-pauses --resolution 256x256 512x288 832x480

Six 32-frame pairs per resolution covered a blurred wooden roll, a
hidden sphere, moving light and camera, a circular roll, a cut during
a pass and a reflective subject under smooth tracking. All 18 pairs
preserved initial and final subject poses. Only the specified intervals
repeated poses. The sphere behind the cube remained fully hidden for
18 frames versus 12 at each size. In the blurred roll, mean absolute
change between decoded frames during the requested interval fell from
0.627, 0.350 and 0.357 to below 0.001 at each size on the 0–255 scale.
The comparisons use the same weights on both sides. This is a scripted
trajectory control. It does not teach the observer to infer a pause.

## Timing from a decoded clip

    python check_timing.py ../../output/native-v03 new-timing --resolution 256x256 512x288 832x480
    python check_timing.py ../../output/native-v03 new-boundaries --boundaries --resolution 256x256 512x288 832x480

The estimator uses the existing mixed-material observer on RGB. It
fits horizontal foreground centroids to a library of native travel
curves with free offset and scale. The shot plan is used only to score
the result. A pause must reduce RMS error by 0.45 pixels at 256 rows,
scaled by height. Unstable area, separated subjects, excessive vertical
travel and poor fits can return null. Use one visible subject and a
fixed camera. A camera move can mimic subject motion and overlapping
silhouettes can look like one object.

Eight new pairs of uninterrupted and paused 32-frame takes were
repeated at three sizes. All 48 fits recovered direction, easing and
the exact pause interval or its absence. On the paused cases, mean
horizontal RMS error in pixels dropped from 9.33 to 0.15 at 256x256,
10.68 to 0.20 at 512x288 and 17.80 to 0.31 at 832x480 relative to the
best continuous fit. Four additional pairs of 24- or 64-frame takes
tested two-frame and half-clip holds. All 24 fits matched. These are
controlled examples drawn from the same timing grammar, with repeated
scenes across sizes. They do not establish accuracy on natural video.

One tracking shot with two subjects initially yielded a false pause.
After adding a split-silhouette check, all 72 original estimates were
unchanged. The estimator declined all 24 multi-subject clips from
check_pause.py. It still reported apparent leftward travel in three
uninterrupted truck shots, so a fixed camera remains a prerequisite.
In timing-validation compare.mp4, orange marks fitted horizontal
position and a teal strip marks frames classified as paused.

### Screen for camera movement

    python check_floor_stability.py ../../output/native-v03 new-camera-test --resolution 256x256 512x288 832x480

Before fitting, inspect_timing now compares floor detail across frames
in the bottom 15% of the video. It removes mean brightness by row and
requires every frame to reach median cosine similarity of at least 0.8
against the clip. This also catches a cut on the last frame.
Six new pairs at three sizes preserved all 18 fixed-camera fits and
reduced accepted moving or edited shots from seven of 18 to zero.
The check can reject a static view if a shadow or subject covers the
floor or the floor lacks texture. It cannot prove the camera was fixed.

## Camera timing within each shot

Append "moving from frame 8 to 25" to an orbit, dolly, truck or pan.
After a cut, place it after the cut frame. Use one-based frame numbers
within that shot. The camera uses smoothstep between the two endpoint
poses and holds outside the interval. Untimed shots keep the original
full-clip clock. The shutter uses the view at the frame centre for all
subsamples. Motion blur now also supports moving cameras looking at
stationary subjects. A fixed camera has no travel to time. Tracking
follows the subject, so use subject timing for tracking shots.

    python check_camera_timing.py ../../output/native-v03 new-camera-clock --resolution 256x256 512x288 832x480

Each comparison shows continuous travel on the left and timed travel
on the right. Six 32-frame pairs per size preserved subject and light
states at every frame. Camera changes matched the selected intervals
and cuts in all 18 timed takes, including repeat visits to a truck view.
With the shorter truck move, the cyan ball was fully hidden on frames
14–19 instead of 12–21 at all sizes. On the blurred orbit, mean decoded
frame change over the first six frames fell from 4.06, 3.74 and 3.91
to below 0.001 on the 0–255 scale. The underlying weights are unchanged.

## Timed focus pulls

    python check_focus_timing.py ../../output/native-v03 new-focus-clock --resolution 256x256 512x288 832x480

Specify "focusing on the second subject" or "shifting focus from the
first to the second subject from frame 12 to 21" after the final camera
direction and before a grade. A conflicting --focus is rejected.
The lens interpolates inverse distance from frame 12 to 21, inclusive,
and follows the corresponding target outside that interval. A cut
changes the view used to measure depth without resetting the focus
clock. All shutter samples use their own subframe timing.

Nine pairs of 32-frame takes had identical centre-ray depth and
identity buffers, object poses, camera paths and endpoint focus
distances. Each comparison shows the full-duration pull on the left
and the timed pull on the right. The stationary pair used full samples.
The camera move and three-subject cut used lens preview, with shutter
blur on the cut. On the stationary pair at 832x480, mean absolute
horizontal RGB difference between neighbours inside the ball fell
from 2.54 to 1.11 as focus left it. Inside the cube the same measure
rose from 1.04 to 3.14. This measures local texture contrast in the
decoded clips. It does not rate the artistic quality of the transition.

## Independent light timing

    python check_light_timing.py ../../output/native-v03 new-light-clock --resolution 256x256 512x288 832x480

Follow a light sweep with "from frame 10 to 23" to set its endpoints.
The interval uses the clip clock, including through camera cuts.
A shutter sample evaluates the light at its own time. Omitting the
interval retains the original full-duration sweep.

All 12 continuous and timed pairs across three sizes preserved object
poses, camera, focus distance, centre-ray identity and range at all
32 frames. Each timed sweep changed direction only inside its requested
interval. The opening frame-to-frame RGB change on a stationary yellow
sphere shot fell from 0.066 to 0.00025 at 832x480. The sphere's mean
visible RGB level fell from 126 to 60 as the light moved behind it.
The comparison also covers an oak floor, a subject pause during a pan
with motion blur, and a cut during a focus pull with lens preview.

## Offline shot timeline

    python storyboard.py plan.html --weights ../../output/native-v03 --prompt "A red ball bounces right with a low rebound with a dolly in camera moving from frame 6 to 22"
    python storyboard.py review.html --clip ../../output/native-v03/light-clock/832x480/3-1/take.mp4
    python check_storyboard.py ../../output/native-v03 new-coverage.json --device cuda

Draft mode runs the fitted geometry and the rebound controller when
needed, with the same fitted framing as take.py. It uses basic studio
shading and a grid floor. Use recorded mode to inspect actual texture,
light response, graded colour and lens effects. The overhead diagram
represents subject centres and footprints, with no height dimension.
A recorded timeline trusts the paired MP4 and JSON. Keep matching files
together. All previews include the prompt in the generated HTML.

Five 32-frame comparisons at each of three output sizes matched
camera, subject pose, light and focus metadata in all 480 frames.
Visible versus hidden agreed for 864/864 subject-frames on those shots.
The draft samples a coarser pixel grid and can miss tiny visible areas.
This is renderer visibility, independent of the RGB shape observer.

## Eight-shot validation reel

    python showcase.py ../../output/native-v03 new-reel --resolution 256x256 512x288 832x480
    python showcase.py ../../output/native-v03 new-reel --recheck --resolution 256x256 512x288 832x480
    python check_preview_visibility.py ../../output/native-v03 ../../output/native-v03/return-validation new-holdout.json

Recheck uses existing takes. The last command uses the scene folders
from check_returns.py. In the distributed kit, metrics.json records
the original preview comparison and recheck.json the refined preview.
Times include model loading, generation, encoding and take verification,
excluding storyboard comparison and reel assembly. They describe one
local GPU run. Reveal and Handoff used lens preview. Impact and Rebound
used spin. Exit used shutter blur.

| Size | Time for 8 takes | Initial visibility matches | After refinement |
|---|---:|---:|---:|
| 256x256 | 16.01 s | 415/416 | 416/416 |
| 512x288 | 25.83 s | 416/416 | 416/416 |
| 832x480 | 59.47 s | 416/416 | 416/416 |

All 768 decoded frames had matching planned and recorded pose, camera,
light and focus states. The comparison now carries the recorded spin
setting into the draft. In Crossing, frame 26, the square draft missed
the returning sphere. The sidecar reported six equivalent studio pixels
and the separate centre-ray buffer contained four pixels. When a subject
covers at most 12 draft pixels, the timeline now rechecks its visibility
using the target studio ray grid without shading. Only the chart changes.
Small glimpses may still be invisible in the 180-row image.

The independent set of 48 earlier occlusion clips had five such misses
of one to five studio pixels. The refined check matched all 3,264 binary
subject-frame visibility labels. This tests consistency with the renderer.
It says nothing about whether an RGB observer can identify the subject.

## Surface motion and temporal checks

    python check_vectors.py new-reel new-vectors

Run after showcase.py at all three sizes. For a single buffered take
use motion_vectors.py as in the quickstart. The export is a float32
array named flow with axes [transition, row, column, component].
Components are displacement in pixels right and down from the source
pixel centre to the next frame. The boolean valid array excludes
background, cuts and unsupported correspondences. Zeros without the
mask are ambiguous. Transition zero links frames 1 and 2.

The tool back-projects the centre-ray range and maps the point through
object translation, rotation and the next camera. It rejects points
outside the next view and checks identity and range at the nearest
pixel. The tolerance is twice the projected pixel footprint at the
estimated range. This approximates occlusion, especially at grazing
angles. Surface motion is derived from the native scene. It cannot
identify objects from external footage.

Across the 24 acceptance clips, decoded RGB error compares the same
valid source pixels against the following frame at the original pixel,
after translating the object and projecting through the next camera,
or after also rotating the material point. Fractional positions use
bilinear sampling. Errors below are mean absolute differences on a
0–255 scale, pooled by pixel. Cuts are excluded.

| Size | Valid foreground samples | Fixed pixel | Translation and camera | Full rigid motion |
|---|---:|---:|---:|---:|
| 256x256 | 1,082,263 / 1,117,738 | 10.25 | 4.80 | 5.01 |
| 512x288 | 1,811,015 / 1,862,971 | 11.65 | 4.02 | 4.15 |
| 832x480 | 4,967,490 / 5,110,942 | 11.85 | 3.98 | 4.06 |

At 832x480, including spin reduced Rebound error from 4.85 to 3.64
and Impact from 4.95 to 4.08. Translation alone had lower pooled
error. Neither method preserves the apparent motion of reflections
or refraction. In Reflection, fixed pixels scored 2.57 versus 5.28
for surface motion. Changing light, focus, highlights and occlusion
also affect these scores. Use the rigid vectors for physical geometry.
Photometric error alone should not decide whether motion is correct.

## Profile and replay the eight briefs

    python replay_showcase.py ../../output/native-v03 repeat --reference new-reel
    python replay_showcase.py ../../output/native-v03 repeat --check
    python compare_detail.py repeat detail.json

The first command repeats all 24 takes. Omit --reference when the
original per-shot folders are unavailable. The second command checks
existing decoded frames and buffers against replay-profile/summary.json
without rendering. The third compares decoded object interiors at the
same viewing directions. The profile excludes reference decoding,
hash calculation and the separate storyboard check. See STATUS.md
for hardware, timings and interpretation. A difference on another
machine warrants investigation, especially for codec or GPU changes.
