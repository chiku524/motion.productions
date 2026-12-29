# Motion Productions Native v0.4

An offline observer for **one small subject and larger obstacles**. The v0.3
studio renderer and its weights are unchanged. This experiment measures
what can be recovered from decoded RGB. It does not change video generation
quality, infer arbitrary identities or provide live tracking.

## Paired comparison

The final set has 12 fresh prompts, each rendered for 32 frames at 256×256,
512×288 and 832×480. The same RGB frames went to both observers. We chose
the final checkpoint and thresholds before scoring these clips. The three
sizes are correlated repeats. Native instance IDs were used for training
labels and evaluation, never as inference inputs.

| Fresh cases | Shape returns v0.3 → v0.4 | Target returns v0.3 → v0.4 | Mean target IoU v0.3 → v0.4 |
|---|---:|---:|---:|
| Moving camera, opaque | 6 → 8 / 12 | 3 → 11 / 12 | .4663 → .7005 |
| Glass obstacle | 9 → 11 / 12 | 8 → 12 / 12 | .6845 → .7785 |
| Same shape as obstacle | 9 → 9 / 12 | 0 → 12 / 12 | .0352 → .7809 |
| Total | 24 → 28 / 36 | 11 → 35 / 36 | .3897 → .7551 |

Shape recovery uses the v0.3 criterion of at least half the visible target
pixels correctly labelled in one of three scorable frames after full
occlusion. Both versions produced 40 false shape-label frames out of 240
eligible hidden frames. This excludes repeated shapes. A shape label alone
cannot identify a specific instance.

Target recovery requires intersection over union (IoU) of at least 0.5
against the visible target mask within those frames. Scorable frames have
at least round(24 × (height / 256)²) reference pixels. Mean IoU covers 790
scorable frames. v0.3 supplies all pixels with the requested shape as a
proxy, which includes same-shaped obstacles. v0.4 predicts the small role
directly. This compares two ways to isolate the target, not equivalent
instance trackers. Even excluding repeated shapes the result was 11/24
versus 23/24. With the same pixel-count threshold, the proxy fired on
146/346 fully hidden frames (106 from repeated shapes), the new mask on
0/346. The glass reference is the first visible surface on centre rays.
Light transmitted through glass is excluded.

Across the 102 earlier development clips, shape recovery increased from
67 to 90 of 111 and mask recovery from 58 to 110. False shape frames
increased from 44 to 45 of 1,075. The new mask had one false hidden frame.
These clips informed the small-mask filter and isolated shape check.

## Model and tradeoffs

A new randomly initialised 114,195-parameter segmentation network learned
background, small subject and obstacle roles from 2,880 sampled frames of
240 synthetic takes, seed 40281, 2,000 AdamW updates. It consumes RGB
and the frozen native v0.3 foreground estimate. The training script saves
inference checkpoints every 400 steps. It does not resume optimiser state.

Camera compensation aligns large obstacle masks by translation relative to
their median centre and discounts persistent surfaces. It assumes stable
obstacles. Disabling compensation on the fresh clips yielded 35/36 target
returns and .7605 mean IoU, versus 35/36 and .7551 enabled. Enabled recovered
one more shape (28 vs 27). There is no clear overall win for compensation.

The tracker remembers a shape from isolated silhouettes or confident votes
on larger visible views. Track IDs denote the small role within a shot.
Cuts reset memory. Position is null when the mask is absent. A camera truck
can leave only a sliver visible throughout, and cubes can be called cylinders.
Two equal-sized movers and identity across cuts are untested. Keep v0.3
for general scenes. Next test a reference crop for identifying one of two
similarly sized moving subjects.

## Run locally

Use the repository root, Python with PyTorch, NumPy, imageio, imageio-ffmpeg
and Pillow 10.1+. ROOT is the existing native v0.3 weights and study
directory. OUT is a fresh local directory outside git. Training and the
challenge renderer use CUDA by default. Use fresh result paths for reruns.

```text
python native_v04/role.py ROOT OUT/fit
python native_v04/challenge.py ROOT OUT/fresh
python native_v04/compare.py ROOT OUT/fit/role-2000.pt OUT/final --suite fresh
python native_v04/compare.py ROOT OUT/fit/role-2000.pt OUT/raw --suite fresh --raw
python native_v04/compare.py ROOT OUT/fit/role-2000.pt OUT/refined
python native_v04/review.py ROOT OUT/fit/role-2000.pt OUT/fresh OUT/showcase
python native_v04/track.py ROOT OUT/fit/role-2000.pt OUT/fresh/832x480/10/take.mp4 OUT/cut-demo --cut 16
python -m unittest discover -s native_v04
```

The earlier-suite command needs return-validation, return-net03/held and
return-opaque under ROOT. The single-clip tracker only needs the two
observer weights. It accepts up to 64 native frames, with one-based cuts.
Preview panels show RGB, v0.3 shapes, updated shapes and the subject mask.

## Real footage

No approved real-world inventory was available. Only synthetic fixtures
were used to test the private evaluator. Follow the [intake guide](../native_v03/FOOTAGE.md)
first. Keep the inventory, evidence and annotations outside git. Use
square or landscape RGB footage with a single uninterrupted shot and a
distinct target shape. For each file, key an annotation by its SHA-256.

```json
{
  "replace-with-clip-digest": {
    "start": 1,
    "shape": "sphere",
    "visible": "11111111110000000000111111111111"
  }
}
```

Start is one-based. Mark 32 consecutive frames independently, using 1 for
visible and 0 for hidden. Run
`python native_v04/private_eval.py manifest.json annotations.json ROOT OUT/fit/role-2000.pt`.
The default scores validation. Reserve `--split test` for final review.
The evaluator checks the complete inventory and scores annotated visibility
only. It cannot measure instance overlap without pixel annotations.
