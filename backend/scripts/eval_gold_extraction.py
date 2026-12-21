"""Замер покрытия gold-фактов текущим генератором кандидатов.

Скрипт отвечает на узкий вопрос: какую долю подтверждённых человеком фактов
вообще порождает `gold_prepare.build_facts`. Это не оценка качества разметки и
не оценка модели — только верхняя граница recall для этапа извлечения кандидатов.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import gold_prepare  # noqa: E402


def normalize_quote(text: str) -> str:
    """Схлопнуть пробелы, чтобы сравнение не зависело от переносов и разметки."""
    return re.sub(r"\s+", " ", text).strip()


def load_gold(gold_path: Path) -> list[dict[str, Any]]:
    """Прочитать gold.jsonl, оставив только подтверждённые факты."""
    items: list[dict[str, Any]] = []
    for line in gold_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        item = json.loads(stripped)
        if item.get("is_negative_example", False):
            continue
        span = item.get("span") or {}
        quote = span.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        items.append(
            {
                "case_id": str(item.get("case_id") or gold_path.parent.name),
                "fact_type": str(item.get("fact_type") or "UNKNOWN"),
                "quote": quote,
                "normalized_quote": normalize_quote(quote),
            }
        )
    return items


def collect_case_documents(case_source_dir: Path) -> list[tuple[str, str, str]]:
    """Собрать документы дела в формате build_facts: (case_id, source_id, text)."""
    case_id = case_source_dir.name
    documents: list[tuple[str, str, str]] = []
    for path in sorted(case_source_dir.glob("*.txt")):
        text = gold_prepare.read_text(path)
        documents.append((case_id, path.stem, text))
    return documents


def evaluate_case(case_dir: Path, source_dir: Path) -> dict[str, Any] | None:
    """Посчитать recall по одному делу, если есть gold и исходники."""
    gold_path = case_dir / "gold.jsonl"
    case_source_dir = source_dir / case_dir.name
    if not gold_path.exists() or not case_source_dir.is_dir():
        return None

    gold_items = load_gold(gold_path)
    documents = collect_case_documents(case_source_dir)
    candidates = gold_prepare.build_facts(documents, max_facts=100000)
    candidate_quotes = {
        normalize_quote(str(candidate.get("quote", "")))
        for candidate in candidates
        if str(candidate.get("quote", "")).strip()
    }

    misses: list[dict[str, str]] = []
    found = 0
    by_fact_type: dict[str, dict[str, int]] = {}
    for item in gold_items:
        fact_type = item["fact_type"]
        stats = by_fact_type.setdefault(fact_type, {"gold": 0, "found": 0})
        stats["gold"] += 1
        if item["normalized_quote"] in candidate_quotes:
            found += 1
            stats["found"] += 1
        else:
            misses.append(
                {
                    "case": item["case_id"],
                    "fact_type": fact_type,
                    "quote": item["quote"][:100],
                }
            )

    gold_count = len(gold_items)
    recall = (found / gold_count) if gold_count else 0.0
    by_fact_type_report = {
        fact_type: {
            "gold": stats["gold"],
            "found": stats["found"],
            "recall": (stats["found"] / stats["gold"]) if stats["gold"] else 0.0,
        }
        for fact_type, stats in sorted(by_fact_type.items())
    }
    return {
        "case": case_dir.name,
        "gold": gold_count,
        "found": found,
        "recall": recall,
        "by_fact_type": by_fact_type_report,
        "misses": misses,
    }


def build_report(gold_root: Path) -> dict[str, Any]:
    """Собрать отчёт по всем делам, где есть gold.jsonl и source/<case>/*.txt."""
    source_root = gold_root / "source"
    case_reports: list[dict[str, Any]] = []
    misses: list[dict[str, str]] = []

    for case_dir in sorted(p for p in gold_root.iterdir() if p.is_dir()):
        if case_dir.name == "source":
            continue
        case_report = evaluate_case(case_dir, source_root)
        if case_report is None:
            continue
        case_reports.append(
            {
                "case": case_report["case"],
                "gold": case_report["gold"],
                "found": case_report["found"],
                "recall": case_report["recall"],
                "by_fact_type": case_report["by_fact_type"],
            }
        )
        misses.extend(case_report["misses"])

    total_gold = sum(case["gold"] for case in case_reports)
    total_found = sum(case["found"] for case in case_reports)
    total_recall = (total_found / total_gold) if total_gold else 0.0

    by_fact_type_totals: dict[str, dict[str, int]] = {}
    for case in case_reports:
        for fact_type, stats in case["by_fact_type"].items():
            totals = by_fact_type_totals.setdefault(fact_type, {"gold": 0, "found": 0})
            totals["gold"] += int(stats["gold"])
            totals["found"] += int(stats["found"])

    report = {
        "recall": total_recall,
        "totals": {
            "cases": len(case_reports),
            "gold": total_gold,
            "found": total_found,
            "recall": total_recall,
            "by_fact_type": {
                fact_type: {
                    "gold": stats["gold"],
                    "found": stats["found"],
                    "recall": (stats["found"] / stats["gold"]) if stats["gold"] else 0.0,
                }
                for fact_type, stats in sorted(by_fact_type_totals.items())
            },
        },
        "cases": case_reports,
        "misses": misses[:30],
    }
    return report


def render_markdown(report: dict[str, Any]) -> str:
    """Короткая сводка для быстрого чтения отчёта."""
    totals = report["totals"]
    lines = [
        "# Gold extraction recall",
        "",
        "Замер показывает, какую долю подтверждённых gold-фактов порождает "
        "`gold_prepare.build_facts`.",
        "",
        "## Итого",
        "",
        f"- Дел: {totals['cases']}",
        f"- Gold-фактов: {totals['gold']}",
        f"- Найдено кандидатом: {totals['found']}",
        f"- Recall: {totals['recall']:.4f}",
        "",
        "## По типам фактов",
        "",
        "| fact_type | gold | found | recall |",
        "|---|---:|---:|---:|",
    ]
    for fact_type, stats in totals["by_fact_type"].items():
        lines.append(
            f"| {fact_type} | {stats['gold']} | {stats['found']} | {stats['recall']:.4f} |"
        )
    if not totals["by_fact_type"]:
        lines.append("| — | 0 | 0 | 0.0000 |")

    lines.extend(
        [
            "",
            "## По делам",
            "",
            "| case | gold | found | recall |",
            "|---|---:|---:|---:|",
        ]
    )
    for case in report["cases"]:
        lines.append(
            f"| {case['case']} | {case['gold']} | {case['found']} | {case['recall']:.4f} |"
        )
    if not report["cases"]:
        lines.append("| — | 0 | 0 | 0.0000 |")

    lines.extend(["", "## Пропуски (до 30)", ""])
    if report["misses"]:
        for miss in report["misses"]:
            quote = miss["quote"].replace("|", "\\|").replace("\n", " ")
            lines.append(f"- `{miss['case']}` / `{miss['fact_type']}`: {quote}")
    else:
        lines.append("- Пропусков нет.")
    lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Замер recall gold-фактов для gold_prepare.build_facts"
    )
    parser.add_argument(
        "--gold",
        type=Path,
        default=REPO_ROOT / "data" / "gold",
        help="Каталог gold-разметки (по умолчанию <repo>/data/gold)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "artifacts" / "gold_extraction",
        help="Каталог отчёта (по умолчанию <repo>/artifacts/gold_extraction)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_report(args.gold)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (args.out / "report.md").write_text(render_markdown(report), encoding="utf-8")
    totals = report["totals"]
    print(
        "cases={cases} gold={gold} found={found} recall={recall:.4f}".format(
            cases=totals["cases"],
            gold=totals["gold"],
            found=totals["found"],
            recall=totals["recall"],
        )
    )
    print(f"report: {args.out / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
