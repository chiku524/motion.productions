# Motion native v0.2

A small synthetic renderer trained from random weights. No Wan, adapters, web service or
external training data. The photoreal code and native_v01 are unchanged.

## Try it

Use Python 3.10+, PyTorch 2.6+ (tested with 2.11.0+cu128), imageio and imageio-ffmpeg.
From the native_v02 directory in the extracted package, run:

```sh
python check.py native-v02.pt
python render.py native-v02.pt demo.mp4 "A glossy red ball collides with a matte blue square under light from the left."
python render.py native-v02.pt pass.mp4 "A cyan diamond passes behind a glossy orange ball"
python render.py native-v02.pt drop.mp4 "A pink square bounces right"
```

The parser accepts one complete sentence. Use a colour from primaries.json and a ball,
square or diamond. Optional finish is matte (default) or glossy. Actions are "bounces left",
"bounces right", "passes behind", "passes in front of" or "collides with". Pair actions
require the second object. Optional suffix "under light from the left/right/centre" takes
one direction. Unknown words raise an error. Colours use a 16-entry snapshot of the
repository's 2026-02-21 registry export, verified by check.py when present.

## Reproduce from source

From this folder in the repository, use a new output directory and the original v0.1 weights.
Weights are local artifacts. Use trusted checkpoints only.

```sh
python train.py ../output/native-v02 --device cuda --steps 10000
python check.py ../output/native-v02/native-v02.pt
python compare.py ../output/native-v01/native-v01.pt ../output/native-v02/native-v02.pt ../output/native-v02 --device cuda
```

For the downloadable package, use `python compare.py ../native_v01/native-v01.pt native-v02.pt results`.
CPU works with --device cpu but gives different sample streams. To resume after an interruption,
repeat the training command with --resume and the same device and step count. latest.pt stores
weights, optimizer and sampling RNG every 500 updates via atomic replacement. Training uses
seed 202 for initialization and 20202 for scene sampling. Training and validation run separately.

## How it works

* The path MLP learns 16 centres for a single bounce from horizontal endpoints, drop height,
  radius and rebound coefficient. Time runs from release through the second contact.
* A second MLP uses local coordinates, radial, max and Manhattan distances, shape and horizontal
  lighting to predict signed contour distance, diffuse brightness and a highlight. A fixed
  compositor applies registry RGB, finish and opacity. Squares and diamonds are flat tiles.
* Two-body shots use separate horizontal velocities. The equal-mass head-on solver swaps
  velocities at contact. Layer order controls occlusion. Shadows are offset masks on a flat
  backdrop. These rules, geometry features and the English parser are hand-written.
* Each clip has 16 frames at 128 × 128 and 8 fps. examples.mp4 shows collision, bounce,
  foreground crossing and background crossing in that order. The renderer remains limited
  to these templates. It cannot infer arbitrary physics, language or photorealism.

## Measurements

Trained 31,459 parameters for 10,000 AdamW updates (128 paths and 128 × 80 field samples
per step). v0.1 used 19,748 parameters and 5,000 updates. This compares completed systems,
not efficiency at equal compute. Initial review found clipped collision endpoints and excess
edge softness. We shortened collision paths and changed the opacity slope from 180 to 450.
No retraining was needed. The final evaluation uses fresh CUDA seeds 20401–20403, 64
single-ball scenes per seed, 3,072 frames. Both models used the same inputs, dark backdrop,
matte ball, fixed light and uncompressed targets, with shadows off.

| Mean over paired frames | v0.1 | v0.2 |
| --- | ---: | ---: |
| Path centre error in pixels | 0.13611 | 0.08475 |
| Visible foreground intersection over union | 98.30% | 98.55% |
| Foreground absolute channel error (0–1) | 0.01332 | 0.00968 |

The silhouette threshold is a maximum channel difference above 0.045 from the background.
Centre error uses predicted coordinates. Colour error uses target foreground pixels.
Per-seed metrics and the extended breakdown are in comparison.json.

Separately, 72 integration cases combine three primary shapes, two finishes, three lights
and four actions. Mean pre-occlusion layer IoU at opacity above 0.5 was 97.53%. Composite
foreground error averaged 0.01045. These cases share a scene planner with the reference and
were reused during development. They check rendering, not independent physical reasoning.
The separate CPU checks test collision geometry, visible occlusion, lighting, finish, bounce,
registry and parsing. Next priorities are tile contours and varied motion and depth profiles.
