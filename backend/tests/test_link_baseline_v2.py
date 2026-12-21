from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Добавляем backend/ в sys.path, чтобы импортировать scripts.link_baseline_v2
# так же, как при запуске из корня репозитория.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from scripts.link_baseline_v2 import (  # noqa: E402
    build_report,
    evaluate_gold,
    extract_amounts,
    extract_dates,
    extract_rare_markers,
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


def test_extract_dates() -> None:
    dates = extract_dates("Оплата 10.02.2024, возврат 15.03.2024.")
    assert dates == {"10.02.2024", "15.03.2024"}


def test_extract_rare_markers_fio_and_receipt() -> None:
    markers = extract_rare_markers("Платёж <ФИО2> по квитанции № 12345/А")
    assert "<ФИО2>" in markers
    assert "№12345/А" in markers


def test_predict_same_when_amounts_overlap() -> None:
    predicted, event_amounts, mention_amounts, rule = predict_same(
        "Истец просил взыскать 250 000,00 рублей.",
        "Ответчик перечислил 250 000,00 рублей в пользу истца.",
    )
    assert predicted == "SAME"
    assert rule == "amount"
    assert event_amounts & mention_amounts


def test_predict_different_when_dates_and_amounts_differ() -> None:
    predicted, _, _, rule = predict_same(
        "Оплата 10.01.2024 на сумму 250 000,00 рублей.",
        "Возврат 15.05.2025 на сумму 10 500,00 рублей.",
    )
    assert predicted == "DIFFERENT"
    assert rule == "none"


def test_predict_same_by_date_and_rare_marker() -> None:
    predicted, _, _, rule = predict_same(
        "10.02.2024 <ФИО1> оплатил задолженность.",
        "10.02.2024 <ФИО1> внёс денежные средства.",
    )
    assert predicted == "SAME"
    assert rule == "date+marker"


def test_predict_same_by_date_type_and_words() -> None:
    predicted, _, _, rule = predict_same(
        "10.02.2024 состоялось судебное заседание по иску о взыскании задолженности.",
        "10.02.2024 в судебном заседании рассматривался иск о взыскании задолженности.",
    )
    assert predicted == "SAME"
    assert rule == "date+type+words"


def test_evaluate_gold_synthetic_accuracy_is_one(tmp_path: Path) -> None:
    items = [
        {"item_id": "f-00001", "quote": "Долг по договору составляет 250 000,00 рублей."},
        {"item_id": "f-00002", "quote": "Взыскана задолженность 250 000,00 рублей."},
        {
            "item_id": "f-00003",
            "quote": "Оплата произведена 10.01.2024 на сумму 10 500,00 рублей.",
        },
        {
            "item_id": "f-00004",
            "quote": "Возврат средств состоялся 15.05.2025 в размере 4 000,00 рублей.",
        },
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
