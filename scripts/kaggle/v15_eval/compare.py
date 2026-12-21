"""Собрать сравнение вариантов A-E из output Kaggle-ядра.

Читает `v15_<variant>/results.json` и `results_details.jsonl`, печатает
Markdown-таблицу и сохраняет `comparison.json`/`comparison.md`. Ничего не
додумывает: отсутствующая метрика выводится как `n/a`.

Запуск:
    kaggle kernels output orel1986/courtdraft-drtulu-eval-v15 -p artifacts/kaggle/v15_output
    python scripts/kaggle/v15_eval/compare.py --root artifacts/kaggle/v15_output
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

VARIANT_ORDER = ("baseline", "schema", "schema_example", "constrained", "evidence_pack")
HEADERS = (
    "Variant",
    "Arm",
    "N",
    "Wrapper",
    "JSON",
    "Schema",
    "Cite src",
    "Fact recall",
    "Draft cov",
    "Link",
    "Cite prec",
    "Halluc",
    "Refusal",
    "Trunc",
)


def _fmt(value: Any, percent: bool = False) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return f"{value:.1%}" if percent else f"{value:.3f}"
    return str(value)


def _read_details(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _detail_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    truncated = sum(1 for row in rows if row.get("truncated") is True)
    return {
        "n": total,
        "truncated": truncated,
        "truncation_rate": (truncated / total) if total else None,
        "finish_reasons": dict(Counter(str(row.get("finish_reason")) for row in rows)),
        "parse_statuses": dict(Counter(str(row.get("parse_status")) for row in rows)),
    }


def collect(root: Path) -> dict[str, Any]:
    runs: dict[str, Any] = {}
    for variant in VARIANT_ORDER:
        run_dir = root / f"v15_{variant}"
        result_path = run_dir / "results.json"
        if not result_path.exists():
            continue
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        details = _read_details(run_dir / "results_details.jsonl")
        arms: dict[str, Any] = {}
        for arm, agg in (payload.get("arms") or {}).items():
            arm_details = [row for row in details if row.get("arm") == arm]
            arms[arm] = {
                "aggregate": agg,
                "telemetry": _detail_stats(arm_details),
            }
        runs[variant] = {
            "results_path": str(result_path),
            "v15_contract": payload.get("v15_contract"),
            "arms": arms,
        }
    return {
        "root": str(root),
        "variants_found": list(runs),
        "runs": runs,
    }


def render_markdown(comparison: dict[str, Any]) -> str:
    lines = ["# v15 A-E comparison", ""]
    found = comparison.get("variants_found") or []
    if not found:
        lines.append("No `v15_*/results.json` found.")
        return "\n".join(lines) + "\n"

    lines.append("| " + " | ".join(HEADERS) + " |")
    lines.append("|" + "|".join(["---"] * len(HEADERS)) + "|")
    for variant in VARIANT_ORDER:
        run = comparison["runs"].get(variant)
        if run is None:
            continue
        for arm, data in run["arms"].items():
            agg = data["aggregate"]
            fmt = agg.get("v15_format") or {}
            content = agg.get("v15_content") or {}
            tel = data["telemetry"]
            lines.append(
                "| "
                + " | ".join(
                    [
                        variant,
                        arm,
                        str(agg.get("n", "n/a")),
                        _fmt(fmt.get("wrapper_compliance_rate"), True),
                        _fmt(fmt.get("json_parse_rate"), True),
                        _fmt(fmt.get("schema_valid_rate"), True),
                        _fmt(fmt.get("citation_source_valid_rate"), True),
                        _fmt(content.get("fact_recall"), True),
                        _fmt(content.get("draft_coverage"), True),
                        _fmt(content.get("link_accuracy"), True),
                        _fmt(content.get("citation_precision"), True),
                        _fmt(content.get("hallucination_avg")),
                        _fmt(content.get("refusal_on_negative"), True),
                        _fmt(tel.get("truncation_rate"), True),
                    ]
                )
                + " |"
            )
    lines += ["", "## Telemetry", ""]
    for variant in VARIANT_ORDER:
        run = comparison["runs"].get(variant)
        if run is None:
            continue
        for arm, data in run["arms"].items():
            tel = data["telemetry"]
            lines.append(
                f"- `{variant}` / `{arm}`: n={tel['n']}, truncated={tel['truncated']}, "
                f"finish={tel['finish_reasons']}, parse={tel['parse_statuses']}"
            )
    lines += [
        "",
        "`Draft cov` не считается успехом сам по себе: смотрите `Schema`, `JSON` и `Cite src`.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сравнить варианты v15 A-E")
    parser.add_argument("--root", default="artifacts/kaggle/v15_output")
    parser.add_argument("--out", default=None, help="Каталог для comparison.json/md")
    args = parser.parse_args(argv)

    root = Path(args.root)
    comparison = collect(root)
    out_dir = Path(args.out) if args.out else root
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown = render_markdown(comparison)
    (out_dir / "comparison.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
