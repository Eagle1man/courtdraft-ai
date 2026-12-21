"""Сравнить результаты eval нескольких адаптеров и базы.

Читает results.json из каталогов eval_*, выводит markdown-таблицу.

Запуск:
    python scripts/kaggle/compare_evals.py artifacts/v7/eval_lora artifacts/v5/eval_lora
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

METRICS = (
    "fact_recall",
    "citation_precision",
    "link_accuracy",
    "link_cited_both",
    "refusal_on_negative",
    "draft_coverage",
    "tool_call_valid",
    "hallucination_count_avg",
    "avg_steps",
)


def load_arm(results_path: Path) -> tuple[str, dict[str, Any]]:
    data = json.loads(results_path.read_text(encoding="utf-8"))
    arms = data.get("arms") or {}
    if not arms:
        raise ValueError(f"no arms in {results_path}")
    name, metrics = next(iter(arms.items()))
    return name, metrics


def fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def compare(paths: list[Path]) -> str:
    rows: list[tuple[str, str, dict[str, Any]]] = []
    for path in paths:
        results = path / "results.json" if path.is_dir() else path
        arm, metrics = load_arm(results)
        rows.append((path.parent.name if not path.is_dir() else path.name, arm, metrics))

    header = "| Metric | " + " | ".join(label for label, _a, _m in rows) + " |"
    divider = "|---|" + "---:|" * len(rows)
    lines = ["# Сравнение eval", "", header, divider]
    for metric in METRICS:
        cells = " | ".join(fmt(metrics.get(metric)) for _l, _a, metrics in rows)
        lines.append(f"| {metric} | {cells} |")
    lines.append("")
    lines.append("Arms: " + ", ".join(f"{label}={arm}" for label, arm, _m in rows))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare eval results")
    parser.add_argument("paths", nargs="+", help="eval dirs or results.json files")
    parser.add_argument("--out", default="", help="markdown output path")
    args = parser.parse_args(argv)

    paths = [Path(value) for value in args.paths]
    for path in paths:
        results = path / "results.json" if path.is_dir() else path
        if not results.exists():
            raise SystemExit(f"missing results.json: {results}")
    text = compare(paths)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"saved: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
