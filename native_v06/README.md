# Motion Productions Native v0.6

Use this offline observer for two selected subjects crossing horizontally
in a native studio clip. It is most useful for similar-looking subjects.
Use the v0.5 varied checkpoint if missing a briefly visible subject matters
more than distinguishing the pair. Neither observer reliably determines
absence. The video generator is unchanged.

## Matched evaluation

Both versions received the same decoded RGB and two tight first-frame
boxes in the same order. The boxes were derived from reference masks.
Later reference IDs were used only for scoring. v0.5 used its varied
3,200-step checkpoint. v0.6 added the final 2,000-step trajectory model.

The reserved test has 16 new synthetic scenes rendered at three sizes.
All have a camera cut. Eight contain identical pairs and eight include a
pause around the crossing. The repeated resolutions are correlated.
Only four scenes actually contain full disappearance followed by a
scorable return. A pause does not guarantee complete occlusion.

| Reserved comparison | v0.5 | v0.6 |
|---|---:|---:|
| Mean identity mask IoU | 64.70% | 77.21% |
| Both IDs correct throughout final three frames | 27/48 | 43/48 |
| Same end test on identical pairs | 3/24 | 19/24 |
| Correct visible subject-frames | 2,010/2,871 | 2,473/2,871 |
| Missed visible subject-frames | 4/2,871 | 84/2,871 |
| False detections during complete occlusion | 36/75 | 18/75 |
| Recovered after a hidden interval | 6/12 | 10/12 |
| Recovered after camera cut | 71/96 | 74/96 |

| Resolution | End success v0.5 → v0.6 | Mask IoU v0.5 → v0.6 | Cut recovery v0.5 → v0.6 |
|---|---|---|---|
| 256×256 | 8 → 15 of 16 | .6442 → .7910 | 23 → 26 of 32 |
| 512×288 | 10 → 15 of 16 | .6462 → .7729 | 24 → 25 of 32 |
| 832×480 | 9 → 13 of 16 | .6506 → .7523 | 24 → 23 of 32 |

The gains came mainly from identical subjects. Both systems ended correctly
on all 24 distinct-pair clips. v0.6 slightly reduced mean overlap on that
subset (.8568 to .8532). All 18 false hidden detections were on identical
pairs. Turning off the area filter after the comparison reduced misses to
66 without changing false detections or correct-frame counts. This is a
diagnostic result on the same data. Retaining a few pixels does not imply
correct identification.

We also replayed the 90 earlier v0.5 clips. End success increased from 71
to 84 clips, cut recovery from 121 to 143 of 150 and mean IoU from .7765
to .8194. False detections fell from 10 to 4 of 12 hidden subject-frames,
while misses rose from 16 to 74 of 5,555. In a separate control, replaying
the approaches back and forth without crossing, both versions ended
correctly on 14/16 clips. v0.6 mean IoU was .8371 versus .7901 for v0.5.
These replays reuse existing imagery. See [results](results.json).

### Definitions

A correct ID needs at least 0.5 intersection over union (IoU) against
its own visible mask. The minimum area is round(24 × (height / 256)²)
pixels. Frame one is excluded from visible scoring. A miss means a
scorable target received fewer than the minimum pixels. A false detection
means a fully hidden ID received at least that many. Other wrong masks
can have sufficient area but poor overlap. Cut and return recovery allow
three scorable frames. Camera cuts start on the supplied one-based frame.
Reference IDs describe the closest visible surface, including glass.

## Model

The frozen native v0.3 foreground model and v0.5 varied matcher provide
appearance evidence. The new 115,042-parameter convolutional network
learns which subject occupies each image column over time from RGB,
foreground, positions, reference boxes and matcher scores. Training used
160 synthetic scenes of 32 frames, seed 60219, AdamW, 2,000 updates,
horizontal flips and identity swaps. Fully hidden examples get triple
weight. The trainer saves inference checkpoints every 400 steps.

The model uses the entire clip. Its masks are offline estimates. A separate
constant-velocity calculation extrapolates from the last three or four
observed centres, stopping after three missing frames and resetting at
declared cuts. Predictions never become visible masks. These centres
are diagnostic estimates from offline tracks, not live forecasts.
This study does not establish performance on arbitrary paths, crowds,
unseen camera geometry or real footage.

## Reproduce

Run from the repository root with Python, PyTorch 2.6+, NumPy, imageio,
imageio-ffmpeg and Pillow 10.1+. ROOT is the original native-v03 weights
directory. V5 contains the v0.5 rendered suites. PRIOR is its
varied/matcher-3200.pt file. OUT is a new directory outside git. Use
fresh paths for new runs. CUDA is the training default.

```text
python native_v06/trajectory_net.py ROOT PRIOR OUT/fit
python native_v06/held.py ROOT OUT/held
python native_v06/measure.py ROOT PRIOR OUT/fit/motion-2000.pt V5 OUT/dev
python native_v06/measure.py ROOT PRIOR OUT/fit/motion-2000.pt OUT OUT/final --suite held
python native_v06/ablation.py ROOT PRIOR OUT
python native_v06/turnback.py ROOT PRIOR OUT
python native_v06/review_pair.py OUT/held OUT/final OUT/review --size 832x480
python native_v06/resolve_ids.py ROOT PRIOR OUT/fit/motion-2000.pt OUT/held/512x288/2/take.mp4 OUT/demo --box 317 128 349 160 --box 146 125 184 163 --cut 20
python -m unittest discover -s native_v06
```

Choose two reference rectangles with exclusive right/bottom limits. The
first is green, the second amber. Use exactly 32 RGB frames. Outputs are
preview.mp4, subjects.npz and tracks.json. Use --keep-small to retain
small fragments. A missing centre is null even if a prediction exists.

## Real footage

No reviewed footage was available. A paired evaluator was checked with
synthetic fixtures. Follow the [private inventory guide](../native_v03/FOOTAGE.md)
and [two-subject annotation format](../native_v05/README.md). Use
`python native_v06/approved_pair.py MANIFEST ANNOTATIONS ROOT PRIOR WEIGHTS`
for approved validation clips, with WEIGHTS pointing at motion-2000.pt.
This compares manually annotated interior points. It cannot establish mask
IoU. Keep private inputs outside the repository. The trainer uses synthetic
scenes only.
