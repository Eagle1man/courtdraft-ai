"""Подготовка пакета для запуска обучения на Kaggle.

Обучение идёт на Kaggle GPU, а не в локальном окружении проекта.
Модуль готовит воспроизводимый пакет (метаданные ядра + скрипт-заготовку)
и проверяет конфиг перед упаковкой. Реальный запуск выполняется вручную
через Kaggle CLI после проверки артефактов.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.distillation.schema import CdtpModel
from app.distillation.training.config import TrainingConfig, validate_for_run


class KaggleJob(CdtpModel):
    """Описание подготовленного пакета для Kaggle kernel."""

    slug: str
    dataset_slug: str
    kernel_dir: Path
    files: list[str]
    command: list[str]
    notes: list[str]


def build_kernel_metadata(
    *,
    slug: str,
    title: str,
    code_file: str,
    dataset_slug: str,
    enable_gpu: bool = True,
    enable_internet: bool = False,
) -> dict[str, object]:
    """Собрать словарь метаданных kernel-metadata.json для Kaggle CLI."""
    return {
        "id": slug,
        "title": title,
        "code_file": code_file,
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": enable_gpu,
        "enable_internet": enable_internet,
        "dataset_sources": [dataset_slug],
        "competition_sources": [],
        "kernel_sources": [],
    }


def _render_train_script(config: TrainingConfig) -> str:
    """Сгенерировать train.py-заготовку с параметрами из конфига.

    Скрипт не выполняет обучение и не обращается к сети: он фиксирует
    параметры запуска и явно сообщает, что реальный запуск ручной.
    """
    params = {
        "base_model": config.base_model,
        "dataset_id": config.dataset_id,
        "method": config.method,
        "epochs": config.epochs,
        "learning_rate": config.learning_rate,
        "batch_size": config.batch_size,
        "gradient_accumulation_steps": config.gradient_accumulation_steps,
        "max_seq_length": config.max_seq_length,
        "lora": {
            "r": config.lora.r,
            "alpha": config.lora.alpha,
            "dropout": config.lora.dropout,
        },
        "quantization": {
            "load_in_4bit": config.quantization.load_in_4bit,
            "quant_type": config.quantization.quant_type,
            "double_quant": config.quantization.double_quant,
        },
        "seed": config.seed,
    }
    params_json = json.dumps(params, ensure_ascii=False, indent=2)
    return f'''"""Заготовка Kaggle-обучения, сгенерированная CourtDraft CDTP.

Скрипт содержит параметры запуска, но намеренно не запускает обучение:
реальный запуск выполняется вручную после проверки окружения и данных.
"""

from __future__ import annotations

import json
import sys

# Параметры обучения зафиксированы при генерации пакета.
CONFIG = json.loads(
    r"""
{params_json}
"""
)


def main() -> int:
    print("CourtDraft CDTP: Kaggle training template")
    print(json.dumps(CONFIG, ensure_ascii=False, indent=2))
    print()
    print(
        "Реальный запуск обучения выполняется вручную после проверки "
        "датасета, окружения Kaggle и зависимостей. "
        "Этот скрипт не скачивает модели и не запускает обучение."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def write_job(
    out_dir: Path,
    config: TrainingConfig,
    *,
    slug: str,
    dataset_slug: str,
) -> KaggleJob:
    """Подготовить каталог Kaggle job: метаданные и train.py.

    Проверяет конфиг через ``validate_for_run`` с ``context_limit``,
    равным ``config.max_seq_length``. При проблемах выбрасывает
    ``ValueError`` с перечнем.
    """
    problems = validate_for_run(config, context_limit=config.max_seq_length)
    if problems:
        details = "; ".join(problems)
        raise ValueError(f"Конфиг обучения не готов к Kaggle job: {details}")

    kernel_dir = out_dir
    kernel_dir.mkdir(parents=True, exist_ok=True)

    code_file = "train.py"
    metadata_file = "kernel-metadata.json"
    title = slug.replace("/", "-")

    metadata = build_kernel_metadata(
        slug=slug,
        title=title,
        code_file=code_file,
        dataset_slug=dataset_slug,
    )
    metadata_path = kernel_dir / metadata_file
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    train_path = kernel_dir / code_file
    train_path.write_text(_render_train_script(config), encoding="utf-8")

    notes = [
        "kernel-metadata.json должен сохраняться без UTF-8 BOM: Kaggle CLI падает на BOM.",
        "Перед запуском зафиксируй trl<=1.15.0: новые версии trl ломают совместимость с Unsloth.",
        "Реальное обучение запускается вручную на Kaggle после проверки пакета.",
    ]

    files = [metadata_file, code_file]
    job = KaggleJob(
        slug=slug,
        dataset_slug=dataset_slug,
        kernel_dir=kernel_dir,
        files=files,
        command=job_command(
            KaggleJob(
                slug=slug,
                dataset_slug=dataset_slug,
                kernel_dir=kernel_dir,
                files=files,
                command=["kaggle", "kernels", "push", "-p", str(kernel_dir)],
                notes=notes,
            )
        ),
        notes=notes,
    )
    return job


def job_command(job: KaggleJob) -> list[str]:
    """Команда публикации kernel в Kaggle."""
    return ["kaggle", "kernels", "push", "-p", str(job.kernel_dir)]
