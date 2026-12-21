"""Тесты замера recall извлечения кандидатов на gold-разметке."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import eval_gold_extraction  # noqa: E402


def _write_case(
    tmp_path: Path,
    *,
    case_id: str,
    source_text: str,
    gold_quotes: list[str],
) -> Path:
    gold_root = tmp_path / "gold"
    case_dir = gold_root / case_id
    source_dir = gold_root / "source" / case_id
    case_dir.mkdir(parents=True)
    source_dir.mkdir(parents=True)
    (source_dir / "01.txt").write_text(source_text, encoding="utf-8")

    lines = []
    for index, quote in enumerate(gold_quotes, 1):
        lines.append(
            json.dumps(
                {
                    "case_id": case_id,
                    "fact_type": "PAYMENT",
                    "is_negative_example": False,
                    "span": {
                        "source_id": "01",
                        "quote": quote,
                        "start": 0,
                        "end": len(quote),
                    },
                    "gold_id": f"{case_id}-{index:05d}",
                },
                ensure_ascii=False,
            )
        )
    (case_dir / "gold.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return gold_root


def test_build_report_counts_recalled_gold_quote(tmp_path: Path) -> None:
    source_text = (
        "Покупатель оплатил 150 000 руб. по договору поставки.\n"
        "Ответчик не поставил товар в срок."
    )
    gold_root = _write_case(
        tmp_path,
        case_id="case-1",
        source_text=source_text,
        gold_quotes=["Покупатель оплатил 150 000 руб. по договору поставки."],
    )

    report = eval_gold_extraction.build_report(gold_root)

    assert report["recall"] == 1.0
    assert report["totals"]["gold"] == 1
    assert report["totals"]["found"] == 1
    assert report["cases"][0]["case"] == "case-1"
    assert report["cases"][0]["recall"] == 1.0


def test_build_report_missing_quote_has_zero_recall(tmp_path: Path) -> None:
    source_text = (
        "Покупатель оплатил 150 000 руб. по договору поставки.\n"
        "Ответчик не поставил товар в срок."
    )
    gold_root = _write_case(
        tmp_path,
        case_id="case-2",
        source_text=source_text,
        gold_quotes=["Этой цитаты нет в исходном тексте дела."],
    )

    report = eval_gold_extraction.build_report(gold_root)

    assert report["recall"] == 0.0
    assert report["totals"]["gold"] == 1
    assert report["totals"]["found"] == 0
    assert report["misses"][0]["case"] == "case-2"
