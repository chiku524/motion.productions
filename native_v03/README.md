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
