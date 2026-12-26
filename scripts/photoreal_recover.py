"""Warm-start a local Wan LoRA run from a saved DiffSynth step, in a fresh folder."""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import subprocess
import sys
from pathlib import Path

if __package__:
    from .photoreal_finetune_train import build_command
else:
    from photoreal_finetune_train import build_command


def validate_weights(path: Path, rank: int) -> int:
    from safetensors import safe_open

    with safe_open(str(path), framework="np") as weights:
        keys = set(weights.keys())
        pairs = {key for key in keys if ".lora_A." in key}
        if not pairs or keys != pairs | {k.replace(".lora_A.", ".lora_B.") for k in pairs}:
            raise ValueError("Expected paired LoRA A/B weights")
        for key in pairs:
            other = key.replace(".lora_A.", ".lora_B.")
            if weights.get_slice(key).get_shape()[0] != rank or weights.get_slice(other).get_shape()[1] != rank:
                raise ValueError(f"Rank mismatch in {key}")
        return len(keys)


def remaining_rows(rows: list[dict], passes: int, step: int) -> list[dict]:
    """Whole passes plus a deterministic sample for the partial pass. Original RNG was lost."""
    if not rows or not 0 < step < len(rows) * passes:
        raise ValueError("Checkpoint outside unfinished training range")
    full, partial = divmod(len(rows) * passes - step, len(rows))
    return rows * full + random.Random(step).sample(rows, partial)


def recover(checkpoint: Path, out: Path, diffsynth: Path, save_steps: int, dry_run: bool) -> int:
    checkpoint, out, diffsynth = checkpoint.resolve(), out.resolve(), diffsynth.resolve()
    match = re.fullmatch(r"step-(\d+)\.safetensors", checkpoint.name)
    if not match or not checkpoint.is_file():
        raise ValueError("Select an existing step-N.safetensors file")
    if out.exists():
        raise FileExistsError(f"Choose a new output directory: {out}")
    if save_steps < 1:
        raise ValueError("save-steps must be positive")
    step = int(match[1])
    config = json.loads((checkpoint.parent / "training_args.json").read_text(encoding="utf-8"))
    if config["gradient_accumulation_steps"] != 1 or config["lora_base_model"] not in ("dit", "vace"):
        raise ValueError("Requires single-step accumulation and a dit or vace LoRA")
    if config["lora_target_modules"] != "q,k,v,o,ffn.0,ffn.2" or not config["model_paths"]:
        raise ValueError("Expected the local-model settings from photoreal_finetune_train.py")
    data = Path(config["dataset_base_path"])
    with Path(config["dataset_metadata_path"]).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fields = reader.fieldnames
    pending = remaining_rows(rows, config["dataset_repeat"] * config["num_epochs"], step)
    for row in rows:
        for field in ("video", "vace_video"):
            if not (data / row[field]).is_file():
                raise FileNotFoundError(data / row[field])
    paths = json.loads(config["model_paths"])
    for group in paths:
        for name in group if isinstance(group, list) else [group]:
            if not Path(name).is_file():
                raise FileNotFoundError(name)
    model_dir = Path(paths[-1]).parent
    if Path(config["tokenizer_path"]) != model_dir / "google/umt5-xxl" or not Path(config["tokenizer_path"]).is_dir():
        raise FileNotFoundError(config["tokenizer_path"])
    tensors = validate_weights(checkpoint, config["lora_rank"])
    args = argparse.Namespace(
        diffsynth=diffsynth, data=data, out=out, target=config["lora_base_model"],
        width=config["width"], height=config["height"], frames=config["num_frames"],
        repeat=1, epochs=1, lr=config["learning_rate"], rank=config["lora_rank"],
        grad_accum=1, save_steps=save_steps, no_offload=not config["enable_model_cpu_offload"],
        model_dir=model_dir,
    )
    cmd = build_command(args)
    if json.loads(cmd[cmd.index("--model_paths") + 1]) != paths:
        raise ValueError("Local model files differ from the original run")
    if not (diffsynth / "examples/wanvideo/model_training/train.py").is_file():
        raise FileNotFoundError("Missing DiffSynth Wan training script")
    metadata = out / "remaining.csv"
    cmd[cmd.index("--dataset_metadata_path") + 1] = str(metadata)
    cmd.extend(["--lora_checkpoint", str(checkpoint)])
    print(f"{tensors} tensors, {len(rows)} samples, {len(pending)} remaining steps. "
          "Optimizer and shuffle state restart.", flush=True)
    final = out / f"step-{len(pending)}.safetensors"
    print(f"Expected final weights: {final}", flush=True)
    if dry_run:
        return 0
    out.mkdir(parents=True, exist_ok=False)
    with metadata.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(pending)
    with (out / "training.log").open("xb") as log:
        result = subprocess.run(cmd, cwd=diffsynth, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        return result.returncode
    if validate_weights(final, config["lora_rank"]) != tensors:
        raise ValueError("Unexpected number of tensors in final checkpoint")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--diffsynth", required=True, type=Path)
    parser.add_argument("--save-steps", type=int, default=50)
    parser.add_argument("--dry-run", action="store_true")
    try:
        return recover(**vars(parser.parse_args()))
    except (OSError, ValueError, KeyError, ImportError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
