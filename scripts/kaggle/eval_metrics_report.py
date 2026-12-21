"""Отчёт по §11.2-метрикам на основе существующих eval-артефактов.

Читает один или несколько results.json (файл или каталог), извлекает arms и
details и печатает markdown-таблицы. Тексты ответов/дел не читаются в вывод.

Запуск:
    python scripts/kaggle/eval_metrics_report.py artifacts/v6/eval_lora/results.json
    python scripts/kaggle/eval_metrics_report.py artifacts/v6/eval_lora artifacts/v7/eval_lora --out report.md
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

# Метрики arm-уровня, которые считаются eval-скорером и лежат в results.json.
# Формулы/источник значений — как в compare_evals.py (берём готовые значения из arms).
ARM_METRICS: tuple[str, ...] = (
    "fact_recall",
    "citation_precision",
    "link_accuracy",
    "refusal_on_negative",
    "draft_coverage",
    "tool_call_valid",
    "avg_steps",
    "hallucination_count_avg",
)

# Поля §11.2, которых в eval-артефактах нет: показываем n/a, а не выдумываем.
PREFLIGHT_READY_RATE = "preflight_ready_rate"
DRAFT_COMPLETION_RATE = "draft_completion_rate"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"results.json not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"results.json must be an object: {path}")
    return data


def resolve_result_path(path: Path) -> Path:
    """Превратить путь к каталогу или файлу в путь к results.json."""
    if path.is_dir():
        return path / "results.json"
    return path


def resolve_result_paths(paths: list[Path]) -> list[Path]:
    resolved: list[Path] = []
    for path in paths:
        result = resolve_result_path(path)
        if not result.exists():
            raise FileNotFoundError(f"results.json not found: {result}")
        resolved.append(result)
    return resolved


def extract_arms(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Вернуть все arms из results.json.

    Пустой/отсутствующий блок arms — ошибка формата, чтобы не молчать.
    """
    arms = data.get("arms")
    if not isinstance(arms, dict) or not arms:
        raise ValueError("results.json has no arms")
    out: dict[str, dict[str, Any]] = {}
    for name, metrics in arms.items():
        if not isinstance(name, str) or not isinstance(metrics, dict):
            raise TypeError("arm entry must be {str: object}")
        out[name] = metrics
    return out


def _is_non_empty_answer(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _answer_len(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    return 0


def _has_citations(value: Any) -> bool:
    return isinstance(value, list) and len(value) > 0


def extract_draft_stats(
    details: Any,
    *,
    arm: str | None = None,
) -> dict[str, Any]:
    """Посчитать draft-специфичные счётчики по details.

    Считаются только записи с task == "draft". Тексты ответов не возвращаются.
    """
    if details is None:
        items: list[Any] = []
    elif isinstance(details, list):
        items = details
    else:
        raise TypeError("details must be a list")

    draft_items: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("task") != "draft":
            continue
        if arm is not None and item.get("arm") != arm:
            continue
        draft_items.append(item)

    total = len(draft_items)
    non_empty = sum(1 for item in draft_items if _is_non_empty_answer(item.get("answer_text")))
    with_citations = sum(1 for item in draft_items if _has_citations(item.get("citations")))
    lengths = [_answer_len(item.get("answer_text")) for item in draft_items]
    avg_len: float | None = None
    if total > 0:
        avg_len = sum(lengths) / total

    return {
        "draft_tasks": total,
        "draft_non_empty": non_empty,
        "draft_with_citations": with_citations,
        "draft_avg_answer_len_chars": avg_len,
    }


def section11_metric_status(arm_metrics: dict[str, Any], metric: str) -> str:
    """Вернуть n/a, если метрика §11.2 отсутствует в артефакте."""
    if metric not in arm_metrics:
        return "n/a"
    value = arm_metrics.get(metric)
    if value is None:
        return "n/a"
    if isinstance(value, float) and not math.isfinite(value):
        return "n/a"
    return format_metric_value(value)


def format_metric_value(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return "n/a"
        return f"{value:.6g}"
    return str(value)


def _metric_cell(arm_metrics: dict[str, Any], metric: str) -> str:
    return format_metric_value(arm_metrics.get(metric))


def build_report(result_paths: list[Path]) -> str:
    """Построить markdown-отчёт по списку results.json."""
    if not result_paths:
        raise ValueError("at least one results.json path is required")

    lines: list[str] = [
        "# Отчёт метрик eval (draft / §11.2)",
        "",
        (
            "Примечание: значения arm-метрик берутся из `results.json` (готовые агрегаты eval). "
            "Тексты ответов/дел не выводятся."
        ),
        "",
    ]

    for result_path in result_paths:
        data = _load_json(result_path)
        arms = extract_arms(data)
        details = data.get("details")
        lines.append(f"## {result_path.as_posix()}")
        lines.append("")

        # Arm metrics table
        header = ["arm", "n", *ARM_METRICS]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join(["---"] + ["---:"] * (len(header) - 1)) + "|")
        for arm_name, arm_metrics in arms.items():
            n_value = arm_metrics.get("n")
            row = [arm_name, format_metric_value(n_value)]
            row.extend(_metric_cell(arm_metrics, metric) for metric in ARM_METRICS)
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

        # Draft-specific table
        lines.append("### Draft-задачи (из details)")
        lines.append("")
        lines.append(
            "| arm | draft_tasks | non_empty_answers | with_citations | avg_answer_len_chars |"
        )
        lines.append("|---|---:|---:|---:|---:|")
        for arm_name in arms:
            stats = extract_draft_stats(details, arm=arm_name)
            avg = stats["draft_avg_answer_len_chars"]
            avg_cell = "n/a" if avg is None else f"{avg:.2f}"
            lines.append(
                "| "
                + " | ".join(
                    [
                        arm_name,
                        str(stats["draft_tasks"]),
                        str(stats["draft_non_empty"]),
                        str(stats["draft_with_citations"]),
                        avg_cell,
                    ]
                )
                + " |"
            )
        lines.append("")

        # §11.2 layer
        lines.append("### §11.2 (preflight / completion)")
        lines.append("")
        lines.append("| arm | preflight_ready_rate | draft_completion_rate | источник |")
        lines.append("|---|---:|---:|---|")
        for arm_name, arm_metrics in arms.items():
            preflight = section11_metric_status(arm_metrics, PREFLIGHT_READY_RATE)
            completion = section11_metric_status(arm_metrics, DRAFT_COMPLETION_RATE)
            # Явно помечаем n/a, если поля отсутствуют в артефакте.
            if PREFLIGHT_READY_RATE not in arm_metrics:
                preflight = "n/a (нет поля в results.json)"
            if DRAFT_COMPLETION_RATE not in arm_metrics:
                completion = "n/a (нет поля в results.json)"
            lines.append(
                f"| {arm_name} | {preflight} | {completion} | {result_path.as_posix()} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Markdown-отчёт по метрикам eval results.json (draft/§11.2)."
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="Пути к results.json или каталогам с results.json",
    )
    parser.add_argument(
        "--out",
        default="",
        help="Путь для сохранения markdown-отчёта (опционально)",
    )
    args = parser.parse_args(argv)

    input_paths = [Path(value) for value in args.paths]
    result_paths = resolve_result_paths(input_paths)
    report = build_report(result_paths)
    print(report)

    out = args.out.strip()
    if out:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        print(f"saved: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
