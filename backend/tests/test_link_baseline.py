from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Добавляем backend/ в sys.path, чтобы импортировать scripts.link_baseline
# так же, как это делают сами скрипты проекта.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from scripts.link_baseline import (  # noqa: E402
    build_report,
    evaluate_gold,
    extract_amounts,
    predict_same,
)


def _write_case(
    tmp_path: Path,
    case_name: str,
    items: list[dict[str, str]],
    links: list[dict[str, str]],
) -> Path:
    case_dir = tmp_path / case_name
    case_dir.mkdir(parents=True, exist_ok=True)
    (case_dir / "input-facts.json").write_text(
        json.dumps({"items": items}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (case_dir / "gold_links.jsonl").open("w", encoding="utf-8") as fh:
        for row in links:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return case_dir


def test_extract_amounts_kopecks_and_large_int() -> None:
    amounts = extract_amounts("Сумма 250 000,00 руб. и штраф 1500 руб.")
    assert "250000.00" in amounts
    assert "1500" in amounts


def test_predict_same_when_amounts_overlap() -> None:
    predicted, event_amounts, mention_amounts = predict_same(
        "Истец просит взыскать 250 000,00 рублей.",
        "Суд взыскивает 250 000,00 рублей в пользу истца.",
    )
    assert predicted == "SAME"
    assert event_amounts & mention_amounts


def test_predict_different_when_amounts_do_not_overlap() -> None:
    predicted, event_amounts, mention_amounts = predict_same(
        "Истец просит взыскать 250 000,00 рублей.",
        "Суд взыскивает 150 000,00 рублей в пользу истца.",
    )
    assert predicted == "DIFFERENT"
    assert not (event_amounts & mention_amounts)


def test_evaluate_gold_synthetic_accuracy_is_one(tmp_path: Path) -> None:
    items = [
        {"item_id": "f-00001", "quote": "Долг по договору составляет 250 000,00 рублей."},
        {"item_id": "f-00002", "quote": "Взыскать задолженность 250 000,00 рублей."},
        {"item_id": "f-00003", "quote": "Пени составили 10 500,00 рублей."},
        {"item_id": "f-00004", "quote": "Госпошлина оплачена в размере 4 000,00 рублей."},
    ]
    links = [
        {
            "event_id": "ev-f-00001",
            "mention_id": "f-00002",
            "expected_status": "LINK_CONFIRMED",
        },
        {
            "event_id": "f-00003",
            "mention_id": "f-00004",
            "expected_status": "LINK_SEPARATE",
        },
    ]
    _write_case(tmp_path, "case-synth", items, links)

    rows = evaluate_gold(tmp_path)
    report = build_report(rows, tmp_path)

    assert report["total"] == 2
    assert report["correct"] == 2
    assert report["accuracy"] == pytest.approx(1.0)
    assert report["confusion_matrix"]["SAME"]["SAME"] == 1
    assert report["confusion_matrix"]["DIFFERENT"]["DIFFERENT"] == 1
    assert report["errors_total"] == 0
