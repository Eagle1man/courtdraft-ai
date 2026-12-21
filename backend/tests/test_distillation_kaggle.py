"""Тесты подготовки Kaggle job для CDTP."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.distillation.training.config import LoraConfig, TrainingConfig
from app.distillation.training.kaggle import (
    KaggleJob,
    build_kernel_metadata,
    job_command,
    write_job,
)


def _valid_config(**overrides: object) -> TrainingConfig:
    data: dict[str, object] = {
        "enabled": True,
        "base_model": "Qwen/Qwen3.5-4B",
        "dataset_id": "ds-001",
        "output_dir": "artifacts/distillation/run-1",
    }
    data.update(overrides)
    return TrainingConfig.model_validate(data)


def _job(tmp_path: Path, **config_overrides: object) -> KaggleJob:
    return write_job(
        tmp_path / "kernel",
        _valid_config(**config_overrides),
        slug="owner/courtdraft-train",
        dataset_slug="owner/courtdraft-sft",
    )


def test_build_kernel_metadata_has_required_keys_and_is_private() -> None:
    metadata = build_kernel_metadata(
        slug="owner/courtdraft-train",
        title="courtdraft-train",
        code_file="train.py",
        dataset_slug="owner/courtdraft-sft",
    )

    assert metadata == {
        "id": "owner/courtdraft-train",
        "title": "courtdraft-train",
        "code_file": "train.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": False,
        "dataset_sources": ["owner/courtdraft-sft"],
        "competition_sources": [],
        "kernel_sources": [],
    }


def test_enable_internet_default_false() -> None:
    metadata = build_kernel_metadata(
        slug="owner/courtdraft-train",
        title="courtdraft-train",
        code_file="train.py",
        dataset_slug="owner/courtdraft-sft",
    )

    assert metadata["enable_internet"] is False


def test_write_job_creates_kernel_metadata_and_train_py(tmp_path: Path) -> None:
    job = _job(tmp_path)

    assert (job.kernel_dir / "kernel-metadata.json").exists()
    assert (job.kernel_dir / "train.py").exists()
    assert job.files == ["kernel-metadata.json", "train.py"]


def test_metadata_file_is_valid_json_without_bom(tmp_path: Path) -> None:
    job = _job(tmp_path)
    metadata_path = job.kernel_dir / "kernel-metadata.json"

    raw = metadata_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")

    parsed = json.loads(raw.decode("utf-8"))
    assert parsed["id"] == "owner/courtdraft-train"
    assert parsed["dataset_sources"] == ["owner/courtdraft-sft"]


def test_train_py_contains_lora_r_and_alpha(tmp_path: Path) -> None:
    job = _job(
        tmp_path,
        lora=LoraConfig(r=16, alpha=32, dropout=0.1),
    )

    content = (job.kernel_dir / "train.py").read_text(encoding="utf-8")

    assert '"r": 16' in content
    assert '"alpha": 32' in content


def test_invalid_config_enabled_false_raises_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as exc_info:
        write_job(
            tmp_path / "kernel",
            _valid_config(enabled=False),
            slug="owner/courtdraft-train",
            dataset_slug="owner/courtdraft-sft",
        )

    assert "выключено" in str(exc_info.value).lower()


def test_max_seq_length_above_context_limit_raises_value_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _valid_config(max_seq_length=8192)

    def _fake_validate(*_args: object, **_kwargs: object) -> list[str]:
        return ["max_seq_length (8192) превышает context_limit (4096)"]

    monkeypatch.setattr(
        "app.distillation.training.kaggle.validate_for_run", _fake_validate
    )

    with pytest.raises(ValueError) as exc_info:
        write_job(
            tmp_path / "kernel",
            config,
            slug="owner/courtdraft-train",
            dataset_slug="owner/courtdraft-sft",
        )

    assert "max_seq_length" in str(exc_info.value)


def test_job_command_returns_kaggle_kernels_push(tmp_path: Path) -> None:
    job = _job(tmp_path)

    command = job_command(job)

    assert command == ["kaggle", "kernels", "push", "-p", str(job.kernel_dir)]


def test_notes_mention_trl_and_bom(tmp_path: Path) -> None:
    job = _job(tmp_path)

    notes_text = "\n".join(job.notes).lower()
    assert "trl" in notes_text
    assert "bom" in notes_text


def test_repeated_write_job_to_same_dir_does_not_fail(tmp_path: Path) -> None:
    out_dir = tmp_path / "kernel"
    config = _valid_config()

    first = write_job(
        out_dir,
        config,
        slug="owner/courtdraft-train",
        dataset_slug="owner/courtdraft-sft",
    )
    second = write_job(
        out_dir,
        config,
        slug="owner/courtdraft-train",
        dataset_slug="owner/courtdraft-sft",
    )

    assert first.kernel_dir == second.kernel_dir
    assert (out_dir / "kernel-metadata.json").exists()
    assert (out_dir / "train.py").exists()
