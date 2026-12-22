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

```powershell
# Small models, all 20 prompts (resumable; re-run the same command after a stop)
python scripts\photoreal_bakeoff.py --candidates vace13_t2v,vace13_layout,wan13_v2v
# Large model on the first 4 prompts only (slow: weights stream from RAM)
python scripts\photoreal_bakeoff.py --candidates vace14_layout --limit 4
```

Output goes to `output\photoreal_bakeoff\`: per prompt a folder with `guide.mp4`, `<candidate>.mp4`
(colour matched), `<candidate>_raw.mp4` and `compare_<candidate>.mp4` (guide left, result right), plus
`results.md` / `results.json` with render time, seconds of render per second of video, peak VRAM and
palette drift.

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
