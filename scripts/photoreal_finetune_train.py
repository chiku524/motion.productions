#!/usr/bin/env python3
"""
Train a motion.productions LoRA on Wan 2.1 VACE 1.3B with DiffSynth-Studio.

Wraps DiffSynth's examples/wanvideo/model_training/train.py with settings for a 16 GB card. The dataset is
the folder written by scripts/photoreal_finetune_prep.py (metadata.csv: video, vace_video, prompt).

  --target dit   LoRA on the main transformer: learns the look and the registry vocabulary in captions
  --target vace  LoRA on the VACE control branch: learns to follow our control videos

  python scripts/photoreal_finetune_train.py --diffsynth C:/dev/DiffSynth-Studio --data data/vace_pilot \
      --out models/lora/pilot --dry-run
The LoRA loads into the renderer with:  photoreal_bakeoff.py --lora <out>/step-N.safetensors
(with --save-steps DiffSynth writes step-N files only; pass --save-steps 0 for epoch-N files)
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path


def build_command(args: argparse.Namespace) -> list[str]:
    train_py = Path(args.diffsynth) / "examples" / "wanvideo" / "model_training" / "train.py"
    model = "Wan-AI/Wan2.1-VACE-1.3B"
    cmd = [
        sys.executable, "-m", "accelerate.commands.launch", "--num_processes", "1", "--mixed_precision", "bf16",
        str(train_py),
        "--dataset_base_path", str(Path(args.data).resolve()),
        "--dataset_metadata_path", str(Path(args.data).resolve() / "metadata.csv"),
        "--data_file_keys", "video,vace_video",
        "--height", str(args.height), "--width", str(args.width), "--num_frames", str(args.frames),
        "--dataset_repeat", str(args.repeat),
        "--learning_rate", str(args.lr),
        "--num_epochs", str(args.epochs),
        "--remove_prefix_in_ckpt", f"pipe.{args.target}.",
        "--output_path", str(Path(args.out).resolve()),
        "--lora_base_model", args.target,
        "--lora_target_modules", "q,k,v,o,ffn.0,ffn.2",
        "--lora_rank", str(args.rank),
        "--extra_inputs", "vace_video",
        "--use_gradient_checkpointing_offload",
        "--gradient_accumulation_steps", str(args.grad_accum),
    ]
    if args.model_dir:
        # Local copy of Wan-AI/Wan2.1-VACE-1.3B (original format). Avoids DiffSynth's converted-weights repo,
        # which is not reachable from Hugging Face, and slow ModelScope mirrors.
        md = Path(args.model_dir).resolve()
        dit = sorted(str(p) for p in md.glob("diffusion_pytorch_model*.safetensors"))
        paths = [dit if len(dit) > 1 else dit[0], str(md / "models_t5_umt5-xxl-enc-bf16.pth"), str(md / "Wan2.1_VAE.pth")]
        cmd += ["--model_paths", json.dumps(paths), "--tokenizer_path", str(md / "google" / "umt5-xxl")]
    else:
        cmd += ["--model_id_with_origin_paths",
                f"{model}:diffusion_pytorch_model*.safetensors,{model}:models_t5_umt5-xxl-enc-bf16.pth,"
                f"{model}:Wan2.1_VAE.pth"]
    if args.save_steps and args.save_steps > 0:
        cmd += ["--save_steps", str(args.save_steps)]
    if not args.no_offload:
        cmd += ["--enable_model_cpu_offload"]
    return cmd


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--diffsynth", required=True, help="path to a DiffSynth-Studio checkout")
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--target", choices=["dit", "vace"], default="dit")
    ap.add_argument("--width", type=int, default=832)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--frames", type=int, default=49, help="frames per sample (4k+1); 49 fits 16 GB more easily")
    ap.add_argument("--repeat", type=int, default=10)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--save-steps", type=int, default=100)
    ap.add_argument("--no-offload", action="store_true",
                    help="keep all weights on the GPU. Default streams layers from CPU: on a 16 GB card without it,"
                         " 49 frames spill into shared memory and stall (measured: ~52 s/step, 10 GB with offload)")
    ap.add_argument("--model-dir", default=None,
                    help="local Wan2.1-VACE-1.3B original-format files (huggingface-cli download Wan-AI/Wan2.1-VACE-1.3B)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cmd = build_command(args)
    print(" ".join(shlex.quote(c) for c in cmd))
    if args.dry_run:
        return 0
    return subprocess.call(cmd, cwd=args.diffsynth)


if __name__ == "__main__":
    raise SystemExit(main())
