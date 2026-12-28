# Photoreal bake-off (route A, phase P0)

Route A keeps the procedural engine in charge of what is on screen and lets an open-weight video model
add photoreal detail:

```
prompt -> interpretation + registries -> SceneSpec -> procedural guide clip (CPU)
       -> softened guide + registry-built text prompt -> video model (GPU)
       -> colour match back to the guide's registry palette -> mp4
```

Code: `src/photoreal/model_render.py` (prompt builder, guide softening, Lab colour match, model runners)
and `scripts/photoreal_bakeoff.py` (the harness). Prompts: `config/photoreal_bakeoff_prompts.txt`.

## Candidates

| Name | Model | How the guide is used | Download |
| --- | --- | --- | --- |
| `vace13_auto` (default) | Wan 2.1 VACE 1.3B | Scene-aware text with optional background depth and adaptive grading | 19 GB |
| `vace13_t2v` | Wan 2.1 VACE 1.3B | Not used; registry-built prompt only (baseline) | 19 GB |
| `vace13_layout` | Wan 2.1 VACE 1.3B | Softened guide as VACE control video | shares the above |
| `wan13_v2v` | Wan 2.1 T2V 1.3B | Denoise starting from the softened guide (strength 0.8) | 29 GB |
| `vace13_depth` | Wan 2.1 VACE 1.3B | Structural depth guide (`src/photoreal/structure_guide.py`): horizon, ground, subject silhouette, camera path | shares the above |
| `vace14_depth` | Wan 2.1 VACE 14B | Structural depth guide | shares the 14B download |
| `vace14_layout` | Wan 2.1 VACE 14B | Softened guide as control; weights streamed from system RAM | 75 GB, needs 64 GB RAM |

Raw procedural guides are abstract colour fields, so edge or depth control would copy their slabs as
structure. The harness blurs the guide into a colour/light layout instead, and the bake-off measures how
much of the palette survives (`palette drift`, Lab distance of clip-average colour, before and after the
colour match).

All four together need about 123 GB of disk (sizes from the Hugging Face repos, 2026-12-17).

### Stage 1 finding (2026-12-17)

On 5 prompts the prompt-only baseline gave the most photo-like clips. Feeding the procedural pixel
field in as layout was ignored or made clips smeary, and video-to-video from it never became a scene.
The pixel field carries palette but no geometry. `vace13_depth` replaces it with a structural depth
guide drawn from the prompt and SceneSpec, so the engine controls composition and camera, and the
registry palette is applied by the prompt words and the colour match.

## Setup on Windows (RTX 50-series)

Needs Python 3.11 or 3.12, an NVIDIA driver that supports CUDA 12.8, and the repo checked out.

```powershell
cd C:\dev\motion.productions
git fetch origin claude/project-thread-5lc9vw
git checkout claude/project-thread-5lc9vw
py -3.12 -m venv .venv-gpu
.\.venv-gpu\Scripts\Activate.ps1
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -r requirements-photoreal-gpu.txt
python scripts\photoreal_bakeoff.py --check
```

Models download to the Hugging Face cache (`%USERPROFILE%\.cache\huggingface`). Set `HF_HOME` or pass
`--cache-dir D:\hf` to put them on another drive.

## Run

The default in this harness uses the original Wan VACE weights and rejects LoRA adapters.
It leaves the production renderer unchanged. To compare it with the prior text-only settings
using the same guides, put one description per line in `prompts.txt` and run

```powershell
python scripts/photoreal_bakeoff.py --candidates vace13_t2v,vace13_auto --prompts prompts.txt --width 832 --height 480 --frames 81 --fps 16 --steps 30 --seed 137 --out output/paired-480
```

Resume with the identical command. Choose a fresh output folder when changing prompts, order,
settings or code. The resume check uses the candidate and clip folder name. Runs containing
`vace13_auto` default to `output/photoreal_quality`. For a single-seed comparison add
`--retries 0` and leave previews disabled. Other examples follow.

```powershell
# Small models, all 20 prompts (resumable; re-run the same command after a stop)
python scripts\photoreal_bakeoff.py --candidates vace13_t2v,vace13_layout,wan13_v2v
# Large model on the first 4 prompts only (slow: weights stream from RAM)
python scripts\photoreal_bakeoff.py --candidates vace14_layout --limit 4
```

These explicit candidates default to `output/photoreal_bakeoff`. Each prompt gets `guide.mp4`, `<candidate>.mp4`
(colour matched), `<candidate>_raw.mp4` and `compare_<candidate>.mp4` (guide left, result right), plus
`results.md` / `results.json` with render time, seconds of render per second of video, peak VRAM and
palette drift.

### Automatic scene control

* `src/photoreal/scene_control.py` keeps the description first and adds compatible framing,
  action and lighting cues. Separate negative clauses with commas, as in “a lighthouse in
  a storm, no rain”. This is an English keyword planner with a limited scene vocabulary.
* Automatic rendering saves the actual prompt, additional exclusions, camera, route, strength
  and exposure in `plan.json`. The shared `prompt.json` describes the original guide and baseline.
* The default is text only. Confined alleys use perspective at 0.30 and forest paths or
  walks use trunks at 0.25. A single taxi crossing a street can use a dedicated
  vehicle path at 0.45. Other crossings, pans, snow and waterfalls skip depth.
  Only the taxi guide includes a subject. Depth inputs are saved as
  `structure_auto.mp4`. Close-ups, aerial views, running subjects and underwater scenes
  bypass depth. Use `--cond-scale 0` to disable depth or a positive value to override its
  strength on eligible scenes.
* At default fidelity the automatic grade uses a single Lab curve across the clip, with
  bounded midtone adjustment, compression of broad highlights and limited colour transfer.
  Low-key shots skip the midtone adjustment. Use `--match 0` to bypass grading or
  `--fidelity 1` for the original full palette transfer. The CPU preview tool reads
  `plan.json` and regrades the compressed raw video, so small encoding differences are expected.
* Palette drift now accumulates in float64. Recompute older measurements before comparing long
  clips. Lower drift means closer average guide colour and says little about motion or realism.

### Motion control

The automatic candidate applies these controls to supported English requests.
Use `--no-motion-control` to compare with the earlier staging and framing.

* A lateral taxi or cab crossing a street uses a stationary depth background and
  a moving sedan profile. The tyre contact line stays at 76% of frame height.
  The centre travels from 21% to 79% of frame width, reversed for right-to-left
  requests. Use `--no-vehicle-path` or `--no-subject` to omit this subject guide.
  The route assumes a single side-on car on a level road. It cannot ensure traffic
  density, wheel rotation or realism.
* A pan past standing people or parked cars renders an extra 64 pixels at 832
  output width. A smooth horizontal crop accelerates and decelerates through
  the shot. Unspecified pans go right. This digital pan adds no parallax.
* A single walking or crossing subject in a tracking shot gets the same overscan.
  The largest persistent track sets a smoothed viewport with room ahead of
  the subject. Missing detections fall back to a central crop. The camera cannot
  recover a subject that leaves the wider source. Both graded and raw exports
  are framed at the requested dimensions. See `framing.left_pixels` in each attempt.
* At zero palette fidelity, small global brightness fluctuations can receive
  a bounded correction of up to three code values. This preserves black and white
  and never blends adjacent frames. Abrupt cuts, explicit flashing cues and
  disabled grading bypass correction. `quality.luma_residual` measures mean
  absolute deviation from a five-frame smoothed brightness curve.
* The verifier checks screen travel separately from background-relative motion.
  Crossings need 30% net screen displacement through the central region, with
  matching direction. Tracking aims to keep the subject in the middle half of
  the picture for 75% of samples. Large jumps in track velocity can trigger a retry.
  For parked cars in pans, a large loss of correlation between early and late
  vehicle patches can flag a turn. For directional walking shots, the local scene
  model checks subject crops for side versus front or rear views. Neither test
  guarantees identity or orientation. See `quality.path` and `quality.tracking`.

### Automatic checks and bounded retries

The experimental automatic candidate checks graded frames before MP4 encoding.
It flags very dark clips (more than 72% of sampled luma below 16 for night, 80% for
other scenes, except explicit low-key lighting), excessive whites, blank or frozen frames, abrupt brightness jumps and
repeated horizontal or vertical edges. Regular architecture, flashing lights and
intentional darkness can trigger false alarms.

* `--subject-check auto` uses cached TorchVision weights on CPU. Night scenes and exact
  counts prefer Faster R-CNN ResNet-50 FPN V2 on the full frame (confidence 0.90 for
  people, 0.65 for cars). Otherwise SSDLite checks the full frame and overlapping square
  crops at 0.30 confidence, merging overlapping boxes in the original coordinates.
  Detector-only brightening leaves the saved video untouched. `required` permits official
  weight downloads and fails a supported render if its detector cannot load. Use
  `off` to skip detection. An explicit count that goes unchecked is marked for review
  without triggering a retry solely for the missing detector.
* The first recognized numbered group of people or cars takes priority. Supported counts
  are one through six in digits or English, including common modifiers such as “two parked
  cars”. The exact count must appear in at least two thirds of up to nine evenly spaced
  frames. More than 20% with extras fails. Ordinary presence and “at least” requests
  need the minimum in one third of samples. See `quality.count_evidence`, `detections`
  and `detector` in `plan.json`. These are category counts. Occlusion, background
  pedestrians and partial vehicles can cause mistakes. The check cannot track identity,
  distinguish multiple groups or verify the requested action.
* Night prompts establish foreground lighting and, for forests, ambient light before
  point sources. A clip-wide shadow curve tapers to zero at black and above Lab L* 60.
  It cannot recover missing data in solid black regions. Explicit low-key scenes skip it.
* `--retries 1` is the default. Choose 0 through 3. A flagged render gets a new seed,
  corrective prompt cues and text-only conditioning. Each retry costs another full
  render. Selection first avoids blank frames, frozen footage and sudden brightness jumps.
  Among comparable clips it prefers a confirmed action, then lower total penalty,
  then the earlier seed. This can retain footage with an imperfect setting or banding.
  Zero penalty stops retries, including when only review flags remain.
  Failed retries retain a valid earlier render. Check
  `quality_status` separately from render success. A completed clip marked `review`
  still has flags and is listed under **Needs review** in `results.md`.
* `--preview-seeds 2` through `4` optionally screens consecutive seeds with up to 17
  frames and 12 steps each. The best preview seed gets a fresh full render. Retries
  start after the preview range. The default of 1 skips screening. Short previews
  may differ substantially from the full clip.
* `plan.json` records requested and selected seeds, scores, prompts and attempt history.
  Retried shots retain graded `attempt_0.mp4`, `attempt_1.mp4` and so on. The regular raw
  and graded filenames refer to the selection. Reported generation time includes
  successful previews and retries. Use a fresh directory when changing settings.

### Night colour, tracks and scene checks

The automatic renderer estimates the dominant Lab colour of visible night midtones
across the clip. It reduces saturation along that direction and tapers the adjustment
away from highlights. Explicit colour cues such as blue, amber or neon bypass this
step. Full palette fidelity and disabled grading retain their previous behaviour.

* The CPU detector now saves normalized tracks in `quality.tracking.tracks` in each
  attempt. Each point gives sample index, centre x/y and box width/height. Greedy
  matches use velocity, distance and size, with one missed sample allowed. A track
  needs at least 60% of samples for explicit counts and 40% otherwise, with a minimum
  of three. These are approximate associations. They can swap identities at occlusions.
* Install the updated GPU requirements for OpenCV headless. Camera estimation runs
  on CPU. All detected subject boxes are excluded from background matching before
  red, green, blue or yellow vehicle filtering narrows the subject. The verifier
  checks forward and backward optical flow and fits a translation, rotation and
  uniform scale with RANSAC. A failed interval is rechecked frame by frame, at
  native resolution if needed. Missing OpenCV or an unreliable fit leaves action
  unchecked and keeps the original tracks available for review.
* Each `quality.tracking.trajectories` entry follows the corresponding matched
  track in first-frame coordinates. Values may extend outside the original view.
  Median pairwise slopes estimate travel and height change. Moving actions require
  at least 75% directional agreement on the relevant axis. Explicit left-to-right
  and right-to-left requests constrain travel. For parking and standing the check
  bounds total drift and scale change. These are proxies for motion. They cannot
  prove gait, identity or that a vehicle reached the other side of an intersection.
  Parallax, occlusion, low light and moving backgrounds can still mislead them.
* `quality.tracking.camera` records fit support, transforms and background movement.
  A requested pan with less than 4% horizontal travel gets a zero-cost
  `camera_motion_unconfirmed` review flag. Explicit tracking and fixed-camera cues
  use the largest translation or scale change at the same threshold. This check
  detects gross mismatches when stable action tracks are present. It does not
  certify camera choreography.
* `--scene-check auto` uses cached Google SigLIP base patch16-224 weights on CPU.
  Install `requirements-photoreal-gpu.txt` including protobuf. Run once with
  `--scene-check required` to allow a model download, or use `off` to skip it.
  For a supported setting, an unavailable or disabled checker gives a review flag
  without spending a retry solely to obtain a check. The generator remains Wan.
* Setting checks compare five frames with short descriptions of a forest, street,
  diner exterior, harbor or park and plausible alternatives. At least three of five
  need a logit margin above 0.5. These relative scores are not calibrated probabilities.
  The vocabulary is limited and the first recognized setting takes priority.
  See `quality.environment` in `plan.json`. Failed checks can trigger a bounded
  retry with additional scene cues. Review flags are separate from render success.

### Motion control validation (2026-12-28)

Compared the selected exports from `c3be2cf` and the updated renderer using
the same guide files, seeds 137 and 911, 832×480 output, 81 frames at 16 fps,
30 steps and the original Wan 2.1 VACE 1.3B without adapters. The prompts were
a yellow taxi crossing a busy city street, a slow pan past two parked cars
at a diner at night and a tracking shot of a woman walking left to right.
Each version used nine attempts including three retries. Ten additional trial
renders informed the settings. These six development cases were reused during
tuning. They do not estimate general success rates.

| Selected outputs rescored with the same final checks | Previous | Updated |
|---|---:|---:|
| All checks clear | 1/6 | 5/6 |
| Subject action confirmed | 6/6 | 6/6 |
| Taxi meets crossing path | 0/2 | 2/2 |
| Requested pan detected with cars parked | 0/2 | 2/2 |
| Walker stays within framing target | 1/2 | 2/2 |
| Median global luma residual | 0.122 | 0.055 |
| Total generation time including retries | 192 min | 211 min |

The previous checks had cleared 4/6. The new checks add framing requirements.
Detection splits can shorten measured travel. Compare actual clips when reviewing
those results. Both guided taxis crossed 56–57% of the frame with less than 0.2%
net horizontal background travel. Depth 0.45 retained more shadow detail than
0.65, but the street was sparsely populated. Both diner pans covered about 7.7%.
Both walking shots needed a retry. The striped wall at seed 138 still triggered
a banding warning. First-attempt action confirmations fell from 4/6 to 3/6.

The change in global brightness stability includes differences in generated scenes.
Regrading the same compressed raw files with correction off and on changed only
the two walks, from 0.224 to 0.215 and 0.220 to 0.185. This measure cannot
establish consistency of faces, limbs or textures.

### Camera and trajectory replay (2026-12-27)

Compared the parser, checks and selector at `894c484` with this revision on the
same decoded attempts. Each version could choose from the same candidates.
The saved set comprises 16 attempts from five action prompts in the scene study.
The fresh set comprises nine renders for a crossing taxi, a pan past two parked cars
outside a diner at night and a left-to-right tracking shot of a walker. Both sets
used the original Wan 2.1 VACE 1.3B, seeds 137 and 911, 832×480, 81 frames at 16 fps,
30 steps and at most one retry. No adapter or training was involved.

| Selected clips | Earlier action confirmed | Updated action confirmed | Earlier clear | Updated clear |
|---|---:|---:|---:|---:|
| Saved | 5/10 | 8/10 | 4/10 | 6/10 |
| Fresh | 2/6 | 6/6 | 2/6 | 4/6 |

These are automated checks on development footage. Only two selections changed.
In both diner cases at seed 911, seed 912 preserved parking. The saved retry
lost setting confirmation and the fresh retry retained a banding warning.
Both fresh diner selections lacked the requested pan. The fresh walking retry
at seed 138 replaced an empty street. The taxis show lateral travel relative to
the street, but the camera often follows them. A verified path alone does not
establish a complete crossing. Review the camera and framing separately.

The first fresh batch ran during development. Final scores come from replaying
all decoded clips after adding full-resolution flow recovery and camera review.
For seed 137 this recovered the taxi and flagged the missing diner pan. Fresh
selections were unchanged. The earlier parser treated “camera pans” as static.
Use this comparison to assess verification and selection. Measuring generator
quality independently would require blinded ratings on separate held-out prompts.

### Scene validation (2026-12-27)

Twelve matched pairs used the previous photoreal branch (3fe63eb) and the updated
candidate, with identical guides, seeds 137 and 911, 832×480, 81 frames at 16 fps,
30 steps and the original Wan VACE base. The six prompts covered a lantern walk,
two hikers, two friends under a street lamp, parked cars outside a diner, a harbor
and a crossing taxi. Four settings were nighttime scenes. The previous candidate
used saved first attempts and fresh taxi baselines. All columns use the same final
checks on decoded files. This is a development set with two seeds.

| Metric | Previous first | Updated first | Updated selection |
| --- | ---: | ---: | ---: |
| Setting confirmed | 9/12 | 11/12 | 12/12 |
| Required number of persistent tracks | 4/10 | 9/10 | 9/10 |
| Action confirmed | 3/10 | 6/10 | 5/10 |
| Mean absolute midtone B minus R bias | 65.1 | 13.1 | 13.1 |
| Mean share of night pixels below luma 16 | 36.1% | 26.4% | 22.5% |

The colour proxy averages the absolute per-clip median blue minus red channel
difference for luma 20–160 in the eight night videos. It measures bias, not perceived
quality. On the same downsampled encoded raw selections, switching only the night
balance reduced this proxy from 23.6 to 12.3. Some clips still lean warm.

Six retries changed two selections. At seed 911 the taxi retry removed banding
but no longer confirmed crossing. Both selected taxi clips had a largely centered
car. The second street-lamp clip still had an extra person and one parked-car scene
showed movement. Six of twelve selections cleared every check. Review the other
six before use. A setting match alone cannot establish faithful rendering.

### Night and count validation (2026-12-26)

Compared with the first attempts from commit `729d5b2` on identical guides for seeds
137 and 911. Six scenes cover a lantern walk, two autumn hikers, two friends under
a street lamp, three people in a park, two parked cars at a diner and a harbor.
The generator was Wan VACE 1.3B without adapters, 832×480, 81 frames at 16 fps,
30 steps, no previews. The updated candidate allowed one retry.

| Measure | Previous first attempt | Updated first attempt | Updated selection |
| --- | ---: | ---: | ---: |
| Mean share of pixels below luma 16 across 8 night clips | 52.5% | 36.1% | 32.6% |
| Explicit counts confirmed by the same final verifier | 4/8 | 6/8 | 7/8 |
| All automated checks clear on encoded files | 6/12 | 8/12 | 9/12 |

Only the street-lamp shot starting at 911 selected a different seed (912). The
lantern clips were rechecked after encoding with the stronger detector. Rechecking
changed one review flag. The second lantern walk, distant hikers and a repetitive
parked-car scene still need review. Strong blue casts and a missing diner show
why a correct subject count alone cannot guarantee a good scene. These are
development prompts used during tuning, with two seeds and no held-out evaluation.

### Quality validation (2026-12-24)

Eight development prompts from the earlier depth study used identical procedural guides,
seeds 137 and 911, 81 frames at 16 fps, 832×480 and 30 steps. The original VACE base
rendered 16 initial clips and six retries. The first batch used whole-frame detection.
Rechecking missed detections on its encoded attempts with the final square-crop fallback
avoided two retries in replay. The second batch used the fallback during generation.

The previous automatic settings cleared the checks on 8/16 saved clips. The new first
attempts cleared 12/16 and the final selection cleared 13/16. A taxi retry changed
the selected seed from 911 to 912. Both lantern clips and one two-hiker clip still
needed review. These are in-sample heuristic checks, with the earlier clips evaluated
after encoding. They do not measure human preference or generalization.

### Earlier local 480p validation (2026-12-22)

Eight prompts, seed 137, 30 steps, 832×480, 81 frames at 16 fps, no adapters.
The matched pairs shared identical guide files. The test used the rainy neon street,
misty forest walk, volcanic surf, fox in snow, coffee pour, storm lighthouse, aerial autumn
river and underwater reef from the prompt set, in that order. The street and forest used
background depth. The other six stayed text-only. Peak GPU allocation on the three retries
was 13.32 GB on a 16 GB RTX 5060 Ti.

The street gained visible buildings and reflections, the walker became easier to see and
the lighthouse gained storm clouds. The coffee stream reached visible liquid. A second
prompt pass addressed the missing foreground rocks, obscured legs and horizontal reef bands.
Snow still hides some paw contact and the aerial river is too straight. Five final clips
were regraded from encoded raw renders after adjusting the highlight curve.

On the same updated raw frames sampled every fourth pixel along both axes, the new grade
reduced the mean share of near-white pixels (Rec.709 luma ≥250/255) from 1.50% to 0.03%.
Very dark pixels (<16/255) increased from 19.07% to 23.11%, and mean Lab distance to the
guide rose from 15.19 to 22.93. Highlight compression cannot recover missing texture.
These are development examples with one seed. Prompt and depth changes were tested together,
so this comparison cannot isolate the contribution of depth.

## What to judge

1. Does it look photoreal (faces, hands, water, foliage, motion)?
2. Does it match the prompt?
3. Does it keep the registry palette and lighting (palette drift, and by eye in `compare_*.mp4`)?
4. Is it fast enough: render seconds per video second on this GPU.

## Palette fidelity (per video)

`palette_fidelity` (0..1) trades realism against exact registry colours. 0 (default) nudges hue and
keeps the model's lighting; 1 transfers the registry palette fully and puts colour words in the prompt.
Set it per job with `palette_fidelity` on `POST /render`, `render.palette_fidelity` in config, or
`--fidelity` in the bake-off. Preview existing clips without a GPU:

```powershell
python scripts\photoreal_regrade.py output\photoreal_bakeoff_nopal
```

This writes `fidelity_<candidate>.mp4` per prompt: guide | 0 | 0.5 | 1.

## Fine-tuning Wan VACE (LoRA)

The registries enter the model through captions (registry colour names, light, camera) and control
videos, not through pixels. The pixels come from footage worth imitating.

```powershell
# 1. Dataset (pilot: the bake-off's own best clips; later: --src <folder of licensed footage>)
python scripts\photoreal_finetune_prep.py --from-bakeoff output\photoreal_bakeoff output\photoreal_bakeoff_nopal `
    --out data\vace_pilot --registry-colors "json registry exports\motion-registries-2026-02-21.json"
# 2. Train (DiffSynth-Studio checkout in the same venv: pip install -e C:\dev\DiffSynth-Studio librosa)
huggingface-cli download Wan-AI/Wan2.1-VACE-1.3B --local-dir C:\hf\diffsynth\Wan-AI\Wan2.1-VACE-1.3B
python scripts\photoreal_finetune_train.py --diffsynth C:\dev\DiffSynth-Studio --data data\vace_pilot `
    --model-dir C:\hf\diffsynth\Wan-AI\Wan2.1-VACE-1.3B --out models\lora\pilot
# 3. Evaluate with the LoRA
python scripts\photoreal_bakeoff.py --candidates vace13_t2v --lora models\lora\pilot\step-480.safetensors --out output\photoreal_lora_pilot --limit 5
```

The pilot trains on model outputs, so it cannot add realism: it proves prep, training and loading work
end to end on a 16 GB card, and how long a step takes. Measured on the RTX 5060 Ti: ~52 s per step at
832x480, 49 frames, with layer offload (default; ~10 GB VRAM). 480 steps took about 7 hours.

### Pilot result (2026-12-18)

The LoRA loads cleanly (600 keys, all 30 DiT blocks) and clearly changes the output (mean pixel
difference 9 to 55 per clip against the same seed), at +4% render time. It made 4 of 5 clips worse
and 1 about even: blown-out suns, green lens flares, oversaturation and lost detail (the waves clip
lost its foam and rocks). Palette drift was unchanged (27.0/17.7 before, 29.1/18.4 after). Training
on model output amplified that output's artefacts, as expected. Do not use the pilot LoRA. Real
realism needs real camera footage: about 200 to 500 licensed clips through `--src`, roughly 1 to 3
days of training on this PC.

### Real footage (next run)

Pexels and Pixabay terms forbid bulk or automated downloads for machine learning, so the real-footage
set comes from Wikimedia Commons: public domain, CC0 and CC BY files only (CC BY-SA with `--allow-sa`).
`attribution.csv` keeps title, page, licence and author for every clip.

```powershell
# 1. Fetch (themes in config\photoreal_footage_themes.txt; resumable). Open review.html and delete bad clips.
python scripts\photoreal_fetch_commons.py --out data\commons_raw --per-theme 12
# 2. Dataset, 2 segments per clip
python scripts\photoreal_finetune_prep.py --src data\commons_raw\videos --out data\vace_real --max-segments 2 `
    --registry-colors "json registry exports\motion-registries-2026-02-21.json"
# 3. Train: one pass per epoch, checkpoints every 200 steps
python scripts\photoreal_finetune_train.py --diffsynth C:\dev\DiffSynth-Studio --data data\vace_real `
    --model-dir C:\hf\diffsynth\Wan-AI\Wan2.1-VACE-1.3B --out models\lora\real --repeat 1 --epochs 4 --save-steps 200
```

### Recovering after an interrupted local LoRA run

Use the GPU virtual environment with DiffSynth and safetensors installed. Choose the most recent
intact step from the intended run. Keep its training_args.json, metadata and original files in place.
Use a fresh output path outside the original run. Check for an active trainer before launching.

```powershell
.\.venv-gpu\Scripts\python.exe scripts\photoreal_recover.py --diffsynth C:\dev\DiffSynth-Studio `
    --checkpoint models\lora\real\step-1200.safetensors --out models\lora\real-recovery --dry-run
```

Remove `--dry-run` to start. Recovery loads LoRA weights only. Adam moments, warmup and shuffle
restart. The partial pass samples without replacement from the full dataset because the previous
order is unknown. This can repeat or omit individual examples. The total remaining step count is
preserved. For 423 examples and four passes, step 1200 leaves 492 updates, including 128 updates
lost between the last save and step 1328. The new run saves every 50 steps and at the end.

Check `training.log` for the loaded LoRA key count and any key mismatch. The new files start at
local step zero, so the final file in this example is `step-492.safetensors`. If interrupted again,
use a checkpoint from the recovery directory and a new output directory. Keep the earlier directories.
Evaluate against the base model and earlier checkpoints before considering deployment.
