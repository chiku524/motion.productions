# Native v0.3 • 3D geometry experiment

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
to retain previous results. direct.py outputs 32 frames at 256 × 256 and 16 fps.
The JSON sidecar records the camera, light, stable instance IDs, motion plan and
visible pixel counts before encoding. Zero visible pixels can indicate occlusion.

The grammar takes one noun phrase and action, optional lighting and optional
camera direction. Articles are optional. Use one of the 16 registry colours
from native_v02/primaries.json, an optional material and sphere (or ball),
cube, cylinder or cone. The material can precede or follow the colour. Use
rubber (matte), plastic (glossy, default), wood (wooden), metal (metallic)
or glass. Wood uses a coloured stain. Glass is a single-object preview with
approximate studio transmission, not a refractive scene simulation.

* Actions: stands still, moves left/right, bounces left/right, passes behind,
  passes in front of, collides with. The last three need another noun phrase.
  Bounces and collisions use spheres only. Passes move the first object to the
  right across a stationary second subject. Physics and movement are scripted.
* Light: under light from the left, right or centre.
* Camera: with a fixed camera, with a tracking camera, with an orbit camera,
  with a pan left/right camera, with a truck left/right camera, or with a
  dolly in/out camera. Tracking requires movement. Orbit requires a static
  subject. Two-body clips allow fixed or tracking cameras only.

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
