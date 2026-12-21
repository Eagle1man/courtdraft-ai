"""Конфигурация обучения CDTP.

Профиль из ТЗ 7.3 с проверками, которые ловят несовместимые значения
до запуска обучения (а не в середине цикла на GPU).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.distillation.schema import CdtpModel


class LoraConfig(CdtpModel):
    """Параметры LoRA-адаптера."""

    r: int = Field(default=16, ge=1, le=256)
    alpha: int = Field(default=32, ge=1)
    dropout: float = Field(default=0.05, ge=0.0, le=1.0)


class QuantizationConfig(CdtpModel):
    """Параметры квантизации весов базовой модели."""

    load_in_4bit: bool = True
    quant_type: Literal["nf4", "fp4"] = "nf4"
    double_quant: bool = True


class CheckpointConfig(CdtpModel):
    """Параметры сохранения чекпоинтов во время обучения."""

    enabled: bool = True
    save_steps: int = Field(default=100, ge=1)


class TrainingConfig(CdtpModel):
    """Профиль запуска обучения (ТЗ 7.3)."""

    enabled: bool = False
    method: Literal["sft", "lora", "qlora"] = "qlora"
    base_model: str | None = None
    dataset_id: str | None = None
    output_dir: str | None = None
    epochs: float = Field(default=2.0, gt=0, le=20)
    learning_rate: float = Field(default=1e-4, gt=0, le=1e-1)
    batch_size: int = Field(default=1, ge=1, le=64)
    gradient_accumulation_steps: int = Field(default=8, ge=1, le=256)
    max_seq_length: int = Field(default=4096, ge=128, le=32768)
    lora: LoraConfig = Field(default_factory=LoraConfig)
    quantization: QuantizationConfig = Field(default_factory=QuantizationConfig)
    checkpointing: CheckpointConfig = Field(default_factory=CheckpointConfig)
    seed: int = 42


def validate_for_run(config: TrainingConfig, *, context_limit: int) -> list[str]:
    """Проверяет совместимость конфигурации до запуска.

    Возвращает список проблем. Пустой список означает, что запуск допустим.
    Проверки намеренно строже отдельных Field-ограничений: они ловят
    смысловые конфликты между полями, которые pydantic сам не видит.
    """
    problems: list[str] = []

    if not config.enabled:
        problems.append("обучение выключено")

    if not config.base_model:
        problems.append("base_model не задан")
    if not config.dataset_id:
        problems.append("dataset_id не задан")
    if not config.output_dir:
        problems.append("output_dir не задан")

    if config.max_seq_length > context_limit:
        problems.append(
            f"max_seq_length ({config.max_seq_length}) превышает "
            f"context_limit ({context_limit})"
        )

    if config.method == "qlora" and not config.quantization.load_in_4bit:
        problems.append("метод qlora требует quantization.load_in_4bit=true")

    # alpha < r почти всегда ошибка масштабирования LoRA, ловим до запуска.
    if config.lora.alpha < config.lora.r:
        problems.append(
            f"lora.alpha ({config.lora.alpha}) меньше lora.r ({config.lora.r})"
        )

    return problems


def effective_batch_size(config: TrainingConfig) -> int:
    """Эффективный размер батча с учётом накопления градиента."""
    return config.batch_size * config.gradient_accumulation_steps
