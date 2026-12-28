import json
from types import SimpleNamespace

import pytest

from scripts import photoreal_recover as recovery


def test_partial_epoch_sampling_is_reproducible():
    rows = [{"video": i} for i in range(423)]
    pending = recovery.remaining_rows(rows, 4, 1200)
    assert pending == recovery.remaining_rows(rows, 4, 1200)
    assert pending[:423] == rows and len(pending) == 492
    assert len({r["video"] for r in pending[423:]}) == 69
    for step in (0, 1692, 2000):
        with pytest.raises(ValueError):
            recovery.remaining_rows(rows, 4, step)


def test_recovery_isolated_and_loads_lora(tmp_path, monkeypatch):
    model = tmp_path / "model"
    tokenizer = model / "google/umt5-xxl"
    tokenizer.mkdir(parents=True)
    files = [model / name for name in ("diffusion_pytorch_model.safetensors",
                                      "models_t5_umt5-xxl-enc-bf16.pth", "Wan2.1_VAE.pth")]
    train = tmp_path / "examples/wanvideo/model_training/train.py"
    train.parent.mkdir(parents=True)
    checkpoint = tmp_path / "step-3.safetensors"
    for path in [*files, train, checkpoint, tmp_path / "a", tmp_path / "b"]:
        path.touch()
    metadata = tmp_path / "metadata.csv"
    metadata.write_text("video,vace_video,prompt\na,b,sun\nb,a,sea\n")
    config = dict(dataset_base_path=str(tmp_path), dataset_metadata_path=str(metadata),
                  model_paths=json.dumps([str(p) for p in files]), tokenizer_path=str(tokenizer),
                  dataset_repeat=1, num_epochs=3, lora_rank=32, learning_rate=0.0001,
                  gradient_accumulation_steps=1, lora_base_model="dit", enable_model_cpu_offload=True,
                  lora_target_modules="q,k,v,o,ffn.0,ffn.2", width=832, height=480, num_frames=49)
    (tmp_path / "training_args.json").write_text(json.dumps(config))
    out = tmp_path / "new run"
    calls = []
    monkeypatch.setattr(recovery, "validate_weights", lambda path, rank: 600)
    monkeypatch.setattr(recovery.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0))
    assert recovery.recover(checkpoint, out, tmp_path, 50, True) == 0
    assert not out.exists() and not calls
    assert recovery.recover(checkpoint, out, tmp_path, 50, False) == 0
    cmd, = calls
    assert cmd[cmd.index("--lora_checkpoint") + 1] == str(checkpoint)
    assert cmd[cmd.index("--dataset_metadata_path") + 1] == str(out / "remaining.csv")
    assert cmd[cmd.index("--num_epochs") + 1] == "1"
    assert len((out / "remaining.csv").read_text().splitlines()) == 4
    with pytest.raises(FileExistsError):
        recovery.recover(checkpoint, out, tmp_path, 50, False)
    assert len(calls) == 1
