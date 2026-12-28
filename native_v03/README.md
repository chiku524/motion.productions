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
