"""CLI для модулей дистилляции (ТЗ 13).

Каждая команда делает ровно то, что делает соответствующий модуль, и печатает отчёт.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.distillation.datasets.registry import DatasetRegistry  # noqa: E402
from app.distillation.evaluation.compare import compare  # noqa: E402
from app.distillation.registry.models import ModelRegistry, ModelStatus  # noqa: E402
from app.distillation.schema import (  # noqa: E402
    Difficulty,
    SourceMode,
    TaskType,
    TrainingExample,
)
from app.distillation.tasks import default_registry  # noqa: E402
from app.distillation.training.config import TrainingConfig, validate_for_run  # noqa: E402
from app.distillation.training.preflight import check_environment  # noqa: E402


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _eprint(message: str) -> None:
    print(message, file=sys.stderr)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _cmd_config_check(args: argparse.Namespace) -> int:
    config_path = Path(args.config)
    try:
        raw = _load_json(config_path)
        config = TrainingConfig.model_validate(raw)
        problems = validate_for_run(config, context_limit=args.context_limit)
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка config-check: {exc}")
        return 2

    if problems:
        for problem in problems:
            print(problem)
        return 2

    print("OK")
    return 0


def _cmd_preflight(_args: argparse.Namespace) -> int:
    try:
        report = check_environment()
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка preflight: {exc}")
        return 2

    payload = report.model_dump(mode="json")
    blockers = report.blockers()
    payload["ok"] = report.ok()
    payload["blockers"] = blockers
    print(json.dumps(payload, ensure_ascii=False, indent=2))

    if not report.ok():
        return 2
    return 0


def _cmd_make_task(args: argparse.Namespace) -> int:
    try:
        task_type = TaskType(args.type)
        difficulty = Difficulty(args.difficulty)
        source_mode = SourceMode(args.source_mode)
        task_input = json.loads(args.input)
        if not isinstance(task_input, dict):
            raise ValueError("input должен быть JSON-объектом")
        record = default_registry().build_task(
            task_type,
            task_id=args.task_id,
            created_at=datetime.now(UTC),
            input=task_input,
            difficulty=difficulty,
            source_mode=source_mode,
        )
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка make-task: {exc}")
        return 2

    print(record.model_dump_json(indent=2, ensure_ascii=False))
    return 0


def _read_examples_jsonl(path: Path) -> list[TrainingExample]:
    examples: list[TrainingExample] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                examples.append(TrainingExample.model_validate_json(stripped))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"строка {line_no}: {exc}") from exc
    return examples


def _cmd_dataset(args: argparse.Namespace) -> int:
    try:
        examples_path = Path(args.examples)
        out_dir = Path(args.out)
        examples = _read_examples_jsonl(examples_path)
        registry = DatasetRegistry(out_dir)
        manifest = registry.create(
            examples,
            dataset_id=args.dataset_id,
            version=args.version,
            created_at=datetime.now(UTC),
        )
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка dataset: {exc}")
        return 2

    print(manifest.model_dump_json(indent=2, ensure_ascii=False))
    return 0


def _load_score_map(path: Path) -> dict[TaskType, list[float]]:
    raw = _load_json(path)
    if not isinstance(raw, dict):
        raise ValueError("ожидается JSON-объект {task_type: [scores]}")

    result: dict[TaskType, list[float]] = {}
    for key, value in raw.items():
        task_type = TaskType(key)
        if not isinstance(value, list):
            raise ValueError(f"{key}: ожидается список оценок")
        scores: list[float] = []
        for item in value:
            if not isinstance(item, (int, float)) or isinstance(item, bool):
                raise ValueError(f"{key}: оценка должна быть числом")
            scores.append(float(item))
        result[task_type] = scores
    return result


def _cmd_evaluate(args: argparse.Namespace) -> int:
    try:
        baseline = _load_score_map(Path(args.baseline))
        student = _load_score_map(Path(args.student))
        keys = sorted(set(baseline) | set(student), key=lambda item: item.value)
        pairs: dict[TaskType, tuple[list[float], list[float]]] = {}
        for key in keys:
            pairs[key] = (baseline.get(key, []), student.get(key, []))
        report = compare(pairs)
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            report.model_dump_json(indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка evaluate: {exc}")
        return 2

    print(report.model_dump_json(indent=2, ensure_ascii=False))
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    try:
        registry = ModelRegistry(Path(args.registry))
        statuses = (
            [ModelStatus(args.status)] if args.status is not None else list(ModelStatus)
        )
        records = []
        for status in statuses:
            records.extend(registry.list_by_status(status))
        records.sort(key=lambda item: (item.created_at, item.model_id))
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка models: {exc}")
        return 2

    payload = [record.model_dump(mode="json") for record in records]
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="distillation", add_help=True)
    subparsers = parser.add_subparsers(dest="command", required=True)

    config_check = subparsers.add_parser(
        "config-check", help="Проверить TrainingConfig через validate_for_run"
    )
    config_check.add_argument("--config", required=True)
    config_check.add_argument("--context-limit", type=int, default=4096)
    config_check.set_defaults(func=_cmd_config_check)

    preflight = subparsers.add_parser(
        "preflight", help="Проверить окружение для обучения"
    )
    preflight.set_defaults(func=_cmd_preflight)

    make_task = subparsers.add_parser("make-task", help="Создать TaskRecord")
    make_task.add_argument("--type", required=True, dest="type")
    make_task.add_argument("--task-id", required=True)
    make_task.add_argument("--difficulty", default=Difficulty.MEDIUM.value)
    make_task.add_argument("--source-mode", default=SourceMode.SYNTHETIC.value)
    make_task.add_argument("--input", required=True)
    make_task.set_defaults(func=_cmd_make_task)

    dataset = subparsers.add_parser("dataset", help="Создать версию датасета")
    dataset.add_argument("--examples", required=True)
    dataset.add_argument("--dataset-id", required=True)
    dataset.add_argument("--version", required=True)
    dataset.add_argument("--out", required=True)
    dataset.set_defaults(func=_cmd_dataset)

    evaluate = subparsers.add_parser("evaluate", help="Сравнить baseline и student")
    evaluate.add_argument("--baseline", required=True)
    evaluate.add_argument("--student", required=True)
    evaluate.add_argument("--out", required=True)
    evaluate.set_defaults(func=_cmd_evaluate)

    models = subparsers.add_parser("models", help="Список моделей в реестре")
    models.add_argument("--registry", required=True)
    models.add_argument("--status", default=None)
    models.set_defaults(func=_cmd_models)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return 2 if code != 0 else 0
        return 2

    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return 2
    try:
        return int(func(args))
    except KeyboardInterrupt:
        _eprint("Прервано")
        return 2
    except Exception as exc:  # noqa: BLE001
        _eprint(f"Ошибка: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
