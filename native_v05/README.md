# Motion Productions Native v0.5

Track **two similarly sized moving subjects** using one reference box for
each in the first frame. The order of the boxes sets the green and amber
IDs. Each frame is compared with the same two references, including after
a camera cut. The model has no motion predictor. If an object is hidden it
can incorrectly assign that identity to part of the visible object.

For two distinguishable movers with changing viewpoints, use the varied
checkpoint. For a camera that stays on one side of a crossing, the forward
checkpoint performed better. Keep v0.4 for a single small subject behind
larger obstacles. This is an observer for the existing native renderer.
It does not change the renderer, production settings or Wan.

## What changed

Both 115,665-parameter matchers started from random weights with seed 50923.
Each trained on eight sampled views of 320 synthetic scenes, including RGB
noise, mirrored views and independent reference flips. RGB and frozen v0.3
foreground features enter a shared encoder. Foreground-weighted box features
are compared with each pixel using a shared scoring network. The labels
compete with background. Training used a weighted cross-entropy and Dice
loss. Checkpoints contain inference weights only.

The forward run used 2,400 updates. The varied run reused the 320 scene
seeds with altered camera heights, speeds and reverse angles for 3,200
updates. Both used the last checkpoint. The second run followed the first
reverse-angle failure. Training duration and scene distribution changed
together, so the experiment cannot isolate their individual effects.

## Comparison with v0.4

Both systems received the same 32 decoded frames and two tight first-frame
boxes derived from the reference masks. The v0.4 model was designed for
one small subject. For a two-ID baseline we assigned its small mask to
the reference box with higher fractional coverage and the remaining
foreground to the other ID. Ties favour the first box. This assignment
is held across cuts, which are explicitly supplied to v0.4. v0.5 uses
the boxes directly and does not receive cut times. Later renderer IDs
are used only for scoring. These results describe the new task and cannot
be compared directly with v0.4's original small-subject benchmark.

### Final unseen set

Twenty 512×288 clips, one cut each, split evenly between forward and
reverse angles. Four each used different shapes and colours, matching
shapes, matching colours, glass and identical spheres. Separate seeds
were reserved before scoring either model on this set.

| Metric | v0.4 adapted | v0.5 forward | v0.5 varied |
|---|---:|---:|---:|
| Mean identity mask overlap | 28.07% | 73.40% | 79.21% |
| Correct visible subject-frames / 1,231 | 411 | 988 | 1,071 |
| Recovered after cut / 40 | 12 | 29 | 34 |
| Both IDs correct at end / 20 | 0 | 15 | 16 |
| Both IDs correct at end, reverse / 10 | 0 | 5 | 8 |
| Both IDs correct at end, identical / 4 | 0 | 2 | 0 |

Mean overlap is per-subject intersection over union (IoU), excluding
initialization and frames below round(24 × (height / 256)²) reference
pixels. Correct requires IoU ≥ 0.5. Cut recovery counts a hit in any of
the first three scorable frames from the cut. End success requires both
IDs correct in all three final frames. It does not imply uninterrupted
tracking. The reference uses the first visible surface, including glass.
Both v0.5 checkpoints produced a target mask above the area threshold on
one of two fully hidden subject-frames in this set.

### Additional checks

- On 20 forward-view scenes at 256×256, 512×288 and 832×480, mean IoU
  was 28.20%, 86.49% and 77.99% respectively for v0.4, forward and varied.
  Both IDs survived to the end on 0, 60 and 48 of 60 clips. The three
  resolutions repeat each scene. These clips had no fully hidden frames.
- In a separate ten-clip 512×288 reverse-angle stress test the respective
  end counts were 0, 2 and 7. False masks occurred in 1, 8 and 9 of 10
  fully hidden subject-frames. Do not use this model as a visibility
  gate. The next experiment should include absent-target training,
  explicit abstention and trajectory prediction for identical subjects.

See [aggregate results](results.json). All reported measurements use
synthetic scenes. No real footage was used for training or validation.

## Local commands

Run from the repository root with Python, PyTorch 2.6+, NumPy, imageio,
imageio-ffmpeg and Pillow 10.1+. ROOT is the v0.3 asset directory, PRIOR
the v0.4 role-2000.pt file, OUT a fresh directory outside git. Training
and rendering default to CUDA. Use a fresh output path for each run.

```text
python native_v05/matcher.py ROOT OUT/fit
python native_v05/matcher.py ROOT OUT/varied --varied
python native_v05/suite.py ROOT OUT/challenge
python native_v05/suite.py ROOT OUT/reverse --reverse
python native_v05/suite.py ROOT OUT/blind --blind
python native_v05/benchmark.py ROOT PRIOR OUT/fit/matcher-2400.pt OUT/challenge OUT/final
python native_v05/benchmark.py ROOT PRIOR OUT/varied/matcher-3200.pt OUT/challenge OUT/final2
python native_v05/benchmark.py ROOT PRIOR OUT/fit/matcher-2400.pt OUT/reverse OUT/stress --reverse
python native_v05/benchmark.py ROOT PRIOR OUT/varied/matcher-3200.pt OUT/reverse OUT/stress2 --reverse
python native_v05/benchmark.py ROOT PRIOR OUT/fit/matcher-2400.pt OUT/blind OUT/blind1 --blind
python native_v05/benchmark.py ROOT PRIOR OUT/varied/matcher-3200.pt OUT/blind OUT/blind2 --blind
python native_v05/summarize.py OUT OUT/results.json
python native_v05/review.py OUT/blind OUT/blind1 OUT/blind2 OUT/review
python native_v05/identify.py ROOT OUT/varied/matcher-3200.pt OUT/blind/512x288/6/take.mp4 OUT/demo --box 167 131 195 159 --box 329 131 363 164
python -m unittest discover -s native_v05
```

The single-clip CLI accepts 1–64 native frames. Box coordinates are
left/top inclusive and right/bottom exclusive, in pixels. Output includes
a labelled preview, per-frame ID masks and visible pixel counts and centres.

## Private footage

Follow the [intake guide](../native_v03/FOOTAGE.md). Use footage with
two subjects visible at the start, distinct valid shoots and documented
permission. Keep evidence and clips outside git. No reviewed inventory
was available. Only synthetic software fixtures exercised this path.

Use `python native_v05/approved.py MANIFEST ANNOTATIONS ROOT WEIGHTS` to
score validation. Use `--split test` for a final check. Key the annotation
JSON by clip SHA-256. Each entry needs a one-based start, two normalized
first-frame boxes and 31 pairs of independently annotated interior points.
For example, one pair is `[[0.34, 0.5], null]` if ID 2 is hidden. Coordinates
are fractions of width and height. Point accuracy does not measure IoU.
No user footage is copied, uploaded or included in the synthetic trainer.
