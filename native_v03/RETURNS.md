# Recognising a shape after occlusion

Use ordinary temporal voting for general clips. Two experimental neural
classifiers and a stationary foreground option are available for comparison.
All three keep the existing RGB foreground mask. They use future frames
within each shot, so they are intended for offline inspection. Supply every
camera cut with a one-based `--cut` frame. These tests measure shape labels.
They cannot distinguish two subjects of the same shape.

## Evaluation

We decoded 32-frame takes at 256×256, 512×288 and 832×480. Each event is
a completely hidden interval with visible frames on both sides. Recovery
requires the correct shape on at least half the visible subject pixels in
one of the first three scorable frames. A scorable frame has at least
round(24 × (height / 256)²) visible pixels. A false frame has at least that
many pixels labelled with the hidden shape when no other subject has that
shape. Instance IDs are used for scoring only. Counts include the same
brief at three sizes, so observations are correlated.

| Method | Original 16 briefs, returns /54 | False frames /506 | Fresh 12 briefs, returns /39 | False frames /371 |
|---|---:|---:|---:|---:|
| Temporal | 33 | 40 | 24 | 4 |
| Learned | 22 | 23 | 23 | 35 |
| Learned with subject weighting | 33 | 69 | 24 | 60 |
| Stationary foreground | 35 | 40 | 24 | 7 |

Each classifier started with random weights on top of frozen native RGB
features. Both used seed 9317, 128 synthetic 32-frame passes, 1,200 updates
and the final checkpoint. Inputs are RGB and five class probabilities at
the current frame and ±2, ±5 and ±9 frames. We mix 60% learned predictions
with 40% normalised temporal votes. The second run also upweighted small
subjects and flipped alternating batches. Neither warrants replacing the
baseline.

The stationary option estimates persistent foreground and takes a majority
shape vote when the moving subject is most exposed. Corrections are limited
to three frames after an estimated absence. On the 12 fresh briefs it
improved first-frame recovery from 8 to 11 of 39. Five returns were earlier
across two briefs. All three extra false frames came from a teal glass
cylinder at 512×288. Avoid glass, moving cameras and multiple movers.
The 12 briefs were separate from training, but their aggregate neural
scores were available during development. The six opaque briefs below
were added after freezing the stationary rule.

## Fixed camera with one moving subject and opaque obstacles

| Resolution | Baseline returns | Stationary returns | Mean shape IoU, baseline → stationary |
|---|---:|---:|---:|
| 256×256 | 3/6 | 4/6 | 0.8881 → 0.8979 |
| 512×288 | 3/6 | 5/6 | 0.9093 → 0.9103 |
| 832×480 | 4/6 | 5/6 | 0.9101 → 0.9114 |

First-frame recognition improved from 4 to 8 of 18. Both methods had
zero false labels in 198 fully hidden frames. Use the stationary option
only for this narrow setup. This is a small synthetic sample.

## Reproduction

Run from native_v03 with ROOT pointing at the existing local v0.3 weights.
Use a fresh output directory for each command. The training script only
uses synthetic data. Keep the generated checkpoints local.

```text
python return_net.py ROOT ordinary
python return_net.py ROOT balanced --balance
python check_returns.py ROOT reference --stationary --resolution 256x256 512x288 832x480
python check_returns.py ROOT fresh --holdout --stationary --weights ordinary/return-1200.pt --resolution 256x256 512x288 832x480
python check_returns.py ROOT weighted --holdout --replay fresh --weights balanced/return-1200.pt --resolution 256x256 512x288 832x480
python check_returns.py ROOT opaque --opaque --stationary --resolution 256x256 512x288 832x480
python inspect_shapes.py ROOT/semantic-mixed/shapes.pt take.mp4 preview --temporal --stationary
```

To score either trained model on the original prompts, use `--replay reference`
and its `--weights` path without a suite flag. Review videos show RGB,
renderer labels, ordinary temporal voting and the last method in the report
from left to right. Select `--return-weights` instead of `--stationary` in
inspect_shapes.py to inspect the neural experiment.
