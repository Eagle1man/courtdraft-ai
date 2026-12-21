"""Человекочитаемый отчёт по результатам eval v4.

Читает results.json, который производит eval/eval_drtulu.py, и строит
report.md + report.json. Отсутствующие ключи не роняют отчёт: вместо
значения пишется "n/a".
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ARM_METRICS: tuple[str, ...] = (
    "n",
    "fact_recall",
    "draft_coverage",
    "link_accuracy",
    "citation_precision",
    "hallucination_count_avg",
    "tool_call_valid",
    "refusal_on_negative",
    "avg_steps",
)

PERCENT_METRICS: frozenset[str] = frozenset(
    {
        "fact_recall",
        "draft_coverage",
        "link_accuracy",
        "citation_precision",
        "tool_call_valid",
        "refusal_on_negative",
    }
)


def _is_missing(value: Any) -> bool:
    return value is None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _fmt_metric(name: str, value: Any) -> str:
    if _is_missing(value):
        return "n/a"
    if name == "n":
        if isinstance(value, bool):
            return "n/a"
        if isinstance(value, int):
            return str(value)
        number = _as_float(value)
        return str(int(number)) if number is not None else "n/a"
    number = _as_float(value)
    if number is None:
        return "n/a"
    if name in PERCENT_METRICS:
        return f"{number * 100:.1f}%"
    if number.is_integer():
        return str(int(number))
    return f"{number:.3f}".rstrip("0").rstrip(".")


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        padded = row + ["n/a"] * max(0, len(headers) - len(row))
        lines.append("| " + " | ".join(padded[: len(headers)]) + " |")
    return "\n".join(lines)


def load_results(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("results.json должен содержать JSON-объект")
    return data


def build_arm_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    arms = results.get("arms")
    if not isinstance(arms, dict):
        return []
    rows: list[dict[str, Any]] = []
    for arm_name, raw_metrics in arms.items():
        metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
        row: dict[str, Any] = {"arm": str(arm_name)}
        metric_names = list(ARM_METRICS)
        for key in metrics:
            if key not in metric_names:
                metric_names.append(str(key))
        for name in metric_names:
            row[name] = metrics.get(name)
        rows.append(row)
    return rows


def build_task_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    details = results.get("details")
    if not isinstance(details, list):
        return []

    grouped: dict[str, dict[str, Any]] = {}
    for item in details:
        if not isinstance(item, dict):
            continue
        task = item.get("task")
        task_name = str(task) if task is not None else "n/a"
        bucket = grouped.setdefault(
            task_name,
            {
                "task": task_name,
                "count": 0,
                "fact_recall_sum": 0.0,
                "fact_recall_n": 0,
                "link_accuracy_sum": 0.0,
                "link_accuracy_n": 0,
                "draft_coverage_sum": 0.0,
                "draft_coverage_n": 0,
            },
        )
        bucket["count"] += 1
        metrics = item.get("metrics")
        if not isinstance(metrics, dict):
            continue

        fact_recall = _as_float(metrics.get("fact_recall"))
        if fact_recall is not None and not _is_missing(metrics.get("fact_recall")):
            bucket["fact_recall_sum"] += fact_recall
            bucket["fact_recall_n"] += 1

        if "link_accuracy" in metrics and not _is_missing(metrics.get("link_accuracy")):
            link_value = metrics.get("link_accuracy")
            if isinstance(link_value, bool):
                bucket["link_accuracy_sum"] += float(int(link_value))
                bucket["link_accuracy_n"] += 1
            else:
                link_num = _as_float(link_value)
                if link_num is not None:
                    bucket["link_accuracy_sum"] += link_num
                    bucket["link_accuracy_n"] += 1

        draft_coverage = _as_float(metrics.get("draft_coverage"))
        if draft_coverage is not None and not _is_missing(metrics.get("draft_coverage")):
            bucket["draft_coverage_sum"] += draft_coverage
            bucket["draft_coverage_n"] += 1

    rows: list[dict[str, Any]] = []
    for bucket in grouped.values():
        rows.append(
            {
                "task": bucket["task"],
                "count": bucket["count"],
                "fact_recall_avg": (
                    bucket["fact_recall_sum"] / bucket["fact_recall_n"]
                    if bucket["fact_recall_n"]
                    else None
                ),
                "link_accuracy_avg": (
                    bucket["link_accuracy_sum"] / bucket["link_accuracy_n"]
                    if bucket["link_accuracy_n"]
                    else None
                ),
                "draft_coverage_avg": (
                    bucket["draft_coverage_sum"] / bucket["draft_coverage_n"]
                    if bucket["draft_coverage_n"]
                    else None
                ),
            }
        )
    rows.sort(key=lambda row: str(row["task"]))
    return rows


def build_worst_examples(results: dict[str, Any], limit: int = 10) -> list[dict[str, Any]]:
    details = results.get("details")
    if not isinstance(details, list):
        return []
    examples: list[dict[str, Any]] = []
    for item in details:
        if not isinstance(item, dict):
            continue
        metrics = item.get("metrics")
        if not isinstance(metrics, dict):
            continue
        raw_value = metrics.get("fact_recall")
        if _is_missing(raw_value):
            continue
        value = _as_float(raw_value)
        if value is None:
            continue
        examples.append(
            {
                "id": item.get("id", "n/a"),
                "task": item.get("task", "n/a"),
                "fact_recall": value,
            }
        )
    examples.sort(key=lambda row: (row["fact_recall"], str(row["id"])))
    return examples[:limit]


def build_report(results: dict[str, Any]) -> dict[str, Any]:
    arm_rows = build_arm_rows(results)
    task_rows = build_task_rows(results)
    worst_examples = build_worst_examples(results)
    return {
        "eval_path": results.get("eval_path", "n/a"),
        "arms": arm_rows,
        "tasks": task_rows,
        "worst_fact_recall": worst_examples,
        "totals": {
            "arms": len(arm_rows),
            "details": (
                len(results.get("details"))
                if isinstance(results.get("details"), list)
                else 0
            ),
            "tasks": len(task_rows),
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = ["# Eval v4 report", ""]
    eval_path = report.get("eval_path", "n/a")
    lines.append(f"- eval_path: `{eval_path}`")
    totals = report.get("totals")
    if isinstance(totals, dict):
        lines.append(f"- arms: `{totals.get('arms', 'n/a')}`")
        lines.append(f"- details: `{totals.get('details', 'n/a')}`")
        lines.append(f"- tasks: `{totals.get('tasks', 'n/a')}`")
    lines.extend(["", "## Arms", ""])

    arm_rows = report.get("arms")
    if isinstance(arm_rows, list) and arm_rows:
        headers = ["arm", *ARM_METRICS]
        extra: list[str] = []
        for row in arm_rows:
            if isinstance(row, dict):
                for key in row:
                    if key not in headers:
                        extra.append(str(key))
        headers.extend(extra)
        table_rows: list[list[str]] = []
        for row in arm_rows:
            if not isinstance(row, dict):
                continue
            rendered: list[str] = []
            for header in headers:
                value = row.get(header)
                if header == "arm":
                    rendered.append("n/a" if _is_missing(value) else str(value))
                else:
                    rendered.append(_fmt_metric(header, value))
            table_rows.append(rendered)
        lines.append(_md_table(headers, table_rows))
    else:
        lines.append("_Нет данных по arms._")

    lines.extend(["", "## Tasks", ""])
    task_rows = report.get("tasks")
    if isinstance(task_rows, list) and task_rows:
        headers = ["task", "count", "fact_recall_avg", "link_accuracy_avg", "draft_coverage_avg"]
        table_rows = []
        for row in task_rows:
            if not isinstance(row, dict):
                continue
            table_rows.append(
                [
                    "n/a" if _is_missing(row.get("task")) else str(row.get("task")),
                    _fmt_metric("n", row.get("count")),
                    _fmt_metric("fact_recall", row.get("fact_recall_avg")),
                    _fmt_metric("link_accuracy", row.get("link_accuracy_avg")),
                    _fmt_metric("draft_coverage", row.get("draft_coverage_avg")),
                ]
            )
        lines.append(_md_table(headers, table_rows))
    else:
        lines.append("_Нет данных по задачам._")

    lines.extend(["", "## Worst fact_recall", ""])
    worst = report.get("worst_fact_recall")
    if isinstance(worst, list) and worst:
        headers = ["id", "task", "fact_recall"]
        table_rows = []
        for row in worst:
            if not isinstance(row, dict):
                continue
            table_rows.append(
                [
                    "n/a" if _is_missing(row.get("id")) else str(row.get("id")),
                    "n/a" if _is_missing(row.get("task")) else str(row.get("task")),
                    _fmt_metric("fact_recall", row.get("fact_recall")),
                ]
            )
        lines.append(_md_table(headers, table_rows))
    else:
        lines.append("_Нет примеров с fact_recall._")

    lines.append("")
    return "\n".join(lines)


def write_report(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "report.md"
    json_path = out_dir / "report.json"
    md_path.write_text(render_markdown(report), encoding="utf-8")
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return md_path, json_path


def build_arg_parser() -> argparse.ArgumentParser:
    repo_root = Path(__file__).resolve().parents[2]
    default_out = repo_root / "artifacts" / "eval_v4"
    parser = argparse.ArgumentParser(description="Собрать отчёт по eval v4 results.json")
    parser.add_argument("--results", required=True, help="Путь к results.json")
    parser.add_argument(
        "--out",
        default=str(default_out),
        help="Каталог для report.md и report.json",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    results_path = Path(args.results)
    out_dir = Path(args.out)
    results = load_results(results_path)
    report = build_report(results)
    md_path, json_path = write_report(report, out_dir)
    print(f"report.md: {md_path}")
    print(f"report.json: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
