"""Тесты конфигурации обучения CDTP."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.distillation.training.config import (
    LoraConfig,
    QuantizationConfig,
    TrainingConfig,
    effective_batch_size,
    validate_for_run,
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


def test_defaults_match_tz_7_3() -> None:
    config = TrainingConfig()

    assert config.epochs == 2.0
    assert config.learning_rate == 1e-4
    assert config.batch_size == 1
    assert config.gradient_accumulation_steps == 8
    assert config.lora.r == 16
    assert config.lora.alpha == 32


def test_max_seq_length_above_context_limit_is_problem() -> None:
    config = _valid_config(max_seq_length=8192)

    problems = validate_for_run(config, context_limit=4096)

    assert any("max_seq_length" in problem for problem in problems)
    assert any("context_limit" in problem for problem in problems)


def test_disabled_config_reports_disabled_problem() -> None:
    config = _valid_config(enabled=False)

    problems = validate_for_run(config, context_limit=8192)

    assert "обучение выключено" in problems


def test_empty_required_fields_report_three_problems() -> None:
    config = TrainingConfig.model_validate(
        {
            "enabled": True,
            "base_model": None,
            "dataset_id": None,
            "output_dir": None,
        }
    )

    problems = validate_for_run(config, context_limit=8192)

    required_problems = [
        p
        for p in problems
        if "base_model" in p or "dataset_id" in p or "output_dir" in p
    ]
    assert len(required_problems) == 3


def test_qlora_with_load_in_4bit_false_is_problem() -> None:
    config = _valid_config(
        method="qlora",
        quantization=QuantizationConfig(load_in_4bit=False),
    )

    problems = validate_for_run(config, context_limit=8192)

    assert any("qlora" in problem and "load_in_4bit" in problem for problem in problems)


def test_alpha_less_than_r_is_problem() -> None:
    config = _valid_config(lora=LoraConfig(r=16, alpha=8))

    problems = validate_for_run(config, context_limit=8192)

    assert any("alpha" in problem and "r" in problem for problem in problems)


def test_valid_config_has_no_problems() -> None:
    config = _valid_config()

    problems = validate_for_run(config, context_limit=8192)

    assert problems == []


def test_effective_batch_size_multiplies_batch_and_grad_accum() -> None:
    config = _valid_config(batch_size=2, gradient_accumulation_steps=8)

    assert effective_batch_size(config) == 16


def test_batch_size_zero_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        TrainingConfig(batch_size=0)


def test_learning_rate_zero_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        TrainingConfig(learning_rate=0)
