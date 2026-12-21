"""Тесты импорта экспорта разметки в gold-формат."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from scripts.gold_import import (
    load_export,
    main,
    to_gold_facts,
    to_gold_links,
    validate_facts,
    validate_linking,
)


def _facts_payload(*items: dict[str, object]) -> dict[str, object]:
    return {"schema": "gold-v1", "items": list(items)}


def _linking_payload(*items: dict[str, object]) -> dict[str, object]:
    return {"schema": "gold-v1", "items": list(items)}


def test_valid_facts_export_three_fact_one_nofact() -> None:
    payload = _facts_payload(
        {"item_id": "i1", "decision": "FACT", "fact_type": "payment"},
        {"item_id": "i2", "decision": "FACT", "fact_type": "delivery"},
        {"item_id": "i3", "decision": "FACT", "fact_type": "amount"},
        {"item_id": "i4", "decision": "NO_FACT"},
    )
    valid, problems = validate_facts(payload)
    assert problems == []
    assert len(valid) == 4

    mentions = to_gold_facts(
        valid,
        annotation_id="ann-1",
        case_id_of={"i1": "c1", "i2": "c1", "i3": "c1", "i4": "c1"},
        span_of={
            "i1": (0, 4, "text"),
            "i2": (5, 9, "text"),
            "i3": (10, 14, "text"),
            "i4": (15, 19, "text"),
        },
    )
    assert len(mentions) == 3
    assert all(m["case_id"] == "c1" for m in mentions)


def test_fact_without_fact_type_is_problem(tmp_path: Path) -> None:
    payload = _facts_payload({"item_id": "i1", "decision": "FACT", "fact_type": ""})
    valid, problems = validate_facts(payload)
    assert valid == []
    assert len(problems) == 1
    assert "i1" in problems[0]
    assert "fact_type" in problems[0]

    export = tmp_path / "export.json"
    export.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "gold.jsonl"
    code = main(
        [
            "--input",
            str(export),
            "--kind",
            "facts",
            "--annotation-id",
            "ann-1",
            "--out",
            str(out),
        ]
    )
    assert code == 2
    assert not out.exists()


def test_duplicate_item_id_is_problem() -> None:
    payload = _facts_payload(
        {"item_id": "dup", "decision": "FACT", "fact_type": "payment"},
        {"item_id": "dup", "decision": "NO_FACT"},
    )
    valid, problems = validate_facts(payload)
    assert any("dup" in problem and "дубли" in problem.lower() for problem in problems)
    # Первая запись валидна по содержанию, дубль не должен попасть в годные.
    assert [item["item_id"] for item in valid] == ["dup"]


def test_invalid_schema_raises_value_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"schema": "gold-v2", "items": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        load_export(path)


def test_linking_same_different_mapping() -> None:
    payload = _linking_payload(
        {"pair_id": "p1", "label": "SAME"},
        {"pair_id": "p2", "label": "DIFFERENT"},
    )
    valid, problems = validate_linking(payload)
    assert problems == []
    links = to_gold_links(
        valid,
        annotation_id="ann-1",
        case_id_of={"p1": "c1", "p2": "c1"},
        mention_of={"p1": ("m1", "e1"), "p2": ("m2", "e2")},
    )
    assert [link["expected_status"] for link in links] == [
        "LINK_CONFIRMED",
        "LINK_SEPARATE",
    ]


def test_pair_export_gets_mention_and_event_from_itself() -> None:
    """Экспорт пары: B привязывается к событию, которое представляет A."""
    payload = {
        "schema": "gold-v1",
        "task": "linking",
        "answers": [
            {
                "pair_id": "p1",
                "case_id": "c1",
                "mention_a": {"id": "f-1", "quote": "договор"},
                "mention_b": {"id": "f-2", "quote": "тот же договор"},
                "label": "SAME",
            }
        ],
    }
    valid, problems = validate_linking(payload)
    assert problems == []
    links = to_gold_links(
        valid,
        annotation_id="ann-1",
        case_id_of={"p1": "c1"},
        mention_of={"p1": ("f-2", "ev-f-1")},
    )
    assert links[0]["mention_id"] == "f-2"
    assert links[0]["event_id"] == "ev-f-1"
    assert links[0]["expected_status"] == "LINK_CONFIRMED"


def test_old_pair_export_is_completed_from_case_input(tmp_path: Path) -> None:
    """Старый экспорт без дела и упоминаний дополняется входом дела."""
    from scripts.gold_import import _fill_linking_context

    payload = {
        "schema": "gold-v1",
        "task": "linking",
        "answers": [{"pair_id": "p1", "label": "SAME", "conflict": False, "comment": ""}],
    }
    linking = {
        "pairs": [
            {
                "pair_id": "p1",
                "case_id": "case-x",
                "mention_a": {"id": "f-1", "quote": "первый"},
                "mention_b": {"id": "f-2", "quote": "второй"},
            }
        ]
    }
    filled = _fill_linking_context(payload, linking)
    answer = filled["answers"][0]
    assert answer["case_id"] == "case-x"
    assert answer["mention_a"]["id"] == "f-1"
    assert answer["mention_b"]["id"] == "f-2"


def test_linking_unsure_is_skipped() -> None:
    payload = _linking_payload(
        {"pair_id": "p1", "label": "UNSURE"},
        {"pair_id": "p2", "label": "SAME"},
    )
    valid, problems = validate_linking(payload)
    assert problems == []
    links = to_gold_links(
        valid,
        annotation_id="ann-1",
        case_id_of={"p1": "c1", "p2": "c1"},
        mention_of={"p1": ("m1", "e1"), "p2": ("m2", "e2")},
    )
    assert len(links) == 1
    assert links[0]["expected_status"] == "LINK_CONFIRMED"


def test_to_gold_facts_span_transferred_exactly() -> None:
    payload = _facts_payload({"item_id": "i1", "decision": "FACT", "fact_type": "payment"})
    valid, problems = validate_facts(payload)
    assert problems == []
    span = (12, 20, "12345678")
    mentions = to_gold_facts(
        valid,
        annotation_id="ann-1",
        case_id_of={"i1": "case-42"},
        span_of={"i1": span},
    )
    assert mentions[0]["span"] == {"start": 12, "end": 20, "quote": "12345678"}


def test_main_writes_jsonl_and_returns_zero(tmp_path: Path) -> None:
    payload = _facts_payload(
        {
            "item_id": "i1",
            "decision": "FACT",
            "fact_type": "payment",
            "case_id": "c1",
            "span": {"start": 0, "end": 4, "quote": "text"},
            "comment": "ok",
        }
    )
    export = tmp_path / "export.json"
    export.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out" / "gold.jsonl"

    code = main(
        [
            "--input",
            str(export),
            "--kind",
            "facts",
            "--annotation-id",
            "ann-1",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert out.exists()
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["gold_id"] == "ann-1-00001"
    assert rows[0]["fact_type"] == "payment"
    assert rows[0]["note"] == "ok"


def test_broken_file_returns_2_without_traceback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    out = tmp_path / "gold.jsonl"

    code = main(
        [
            "--input",
            str(broken),
            "--kind",
            "facts",
            "--annotation-id",
            "ann-1",
            "--out",
            str(out),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert not out.exists()
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err
    assert "ошибка" in captured.out.lower() or "битый" in captured.out.lower()


def test_duplicate_pair_id_in_linking_is_problem() -> None:
    payload = _linking_payload(
        {"pair_id": "p1", "label": "SAME"},
        {"pair_id": "p1", "label": "DIFFERENT"},
    )
    valid, problems = validate_linking(payload)
    assert any("p1" in problem and "дубли" in problem.lower() for problem in problems)
    assert [item["pair_id"] for item in valid] == ["p1"]


def test_service_source_is_skipped_without_errors() -> None:
    """CONTROL.md — эталонные значения, а не материал дела."""
    payload = {
        "schema": "gold-v1",
        "task": "facts",
        "answers": [
            {"item_id": "f-1", "source_id": "CONTROL", "decision": "FACT", "fact_type": "иное"},
            {
                "item_id": "f-2",
                "source_id": "01-Карточка",
                "decision": "FACT",
                "fact_type": "оплата",
            },
        ],
    }
    valid, problems = validate_facts(payload)
    assert problems == []
    assert [item["item_id"] for item in valid] == ["f-2"]


def test_amount_with_spaces_is_parsed() -> None:
    from scripts.gold_import import _parse_amount

    assert _parse_amount("250 000") == 250000.0
    assert _parse_amount("50 000,00") == 50000.0
    assert _parse_amount("1 234.56") == 1234.56
    assert _parse_amount("") is None
    assert _parse_amount(None) is None
    assert _parse_amount("без суммы") is None


def test_amount_in_words_keeps_only_the_first_value() -> None:
    """«21965 рублей 07 копеек» — это 21 965,07, а не 2 196 507."""
    from scripts.gold_import import _parse_amount

    assert _parse_amount("21965 рублей 07 копеек") == 21965.07
    assert _parse_amount("10857 рублей 18 копеек") == 10857.18
    assert _parse_amount("150 000 руб. 50 коп.") == 150000.5


def test_amount_with_trailing_explanation_is_not_glued() -> None:
    """Хвост «а также 400 рублей пошлины» — пояснение, а не продолжение суммы."""
    from scripts.gold_import import _parse_amount

    value = "7919 рублей 17 копеек, размере 72 копеек и 400 рублей пошлины"
    assert _parse_amount(value) == 7919.17


def test_all_amounts_of_a_fact_are_kept() -> None:
    """Каждая сумма в предложении — часть факта: терять остальные нельзя."""
    from scripts.gold_import import _parse_amounts

    assert _parse_amounts("7919 рублей 17 копеек, 72 копеек и 400 рублей") == [
        7919.17,
        0.72,
        400.0,
    ]
    assert _parse_amounts("10857 рублей 18 копеек, 7919 рублей 17 копеек") == [
        10857.18,
        7919.17,
    ]
    assert _parse_amounts("72 копеек") == [0.72]
    assert _parse_amounts("11107,84") == [11107.84]
    assert _parse_amounts("") == []


def test_amount_with_decimal_and_currency_is_not_split() -> None:
    """«9 122,19 руб.» — одна сумма, а не 9 и 19."""
    from scripts.gold_import import _parse_amounts

    assert _parse_amounts("80 000 руб, 9 122,19 руб.") == [80000.0, 9122.19]
    assert _parse_amounts("150 000,50 руб.") == [150000.5]


def test_russian_date_is_recognised() -> None:
    """Разметчик пишет 15.10.2024; в эталон это должно попасть как дата."""
    from scripts.gold_import import _parse_iso_date

    assert _parse_iso_date("15.10.2024") == date(2024, 10, 15)
    assert _parse_iso_date("2024-10-15") == date(2024, 10, 15)
    assert _parse_iso_date("15» октября 2024") is None
    assert _parse_iso_date("с июня по декабрь 2010 года") is None
    assert _parse_iso_date("32.13.2024") is None


def test_service_note_in_text_is_not_a_fact() -> None:
    """«Связь с делом: …» — комментарий составителя, а не факт дела."""
    note = "Связь с делом: сумма сходится"
    payment = "Оплачено 150 000 руб."
    payload = {
        "schema": "gold-v1",
        "answers": [
            {
                "item_id": "i1",
                "case_id": "c1",
                "decision": "FACT",
                "fact_type": "заседание",
                "span": {"start": 0, "end": len(note), "quote": note},
            },
            {
                "item_id": "i2",
                "case_id": "c1",
                "decision": "FACT",
                "fact_type": "оплата",
                "span": {"start": len(note), "end": len(note) + len(payment), "quote": payment},
            },
        ],
    }
    valid, problems = validate_facts(payload)
    assert problems == []
    mentions = to_gold_facts(
        valid,
        annotation_id="ann-1",
        case_id_of={"i1": "c1", "i2": "c1"},
        span_of={
            "i1": (0, len(note), note),
            "i2": (len(note), len(note) + len(payment), payment),
        },
    )
    assert [mention["fact_type"] for mention in mentions] == ["оплата"]


def test_writer_serialises_dates(tmp_path: Path) -> None:
    from scripts.gold_import import _write_jsonl

    target = tmp_path / "gold.jsonl"
    _write_jsonl(target, [{"fact_date": date(2024, 10, 15)}])
    assert json.loads(target.read_text(encoding="utf-8"))["fact_date"] == "2024-10-15"


def test_gold_fact_keeps_date_parties_and_negation() -> None:
    payload = {
        "schema": "gold-v1",
        "answers": [
            {
                "item_id": "i1",
                "case_id": "c1",
                "decision": "FACT",
                "fact_type": "задолженность",
                "amount": "7919 рублей 17 копеек, 400 рублей пошлины",
                "date": "2010-10-01",
                "parties": "ТСЖ «Челюскинцев», Организация",
                "negation": True,
            }
        ],
    }
    valid, problems = validate_facts(payload)
    assert problems == []
    mentions = to_gold_facts(
        valid,
        annotation_id="ann-1",
        case_id_of={"i1": "c1"},
        span_of={"i1": (0, 4, "text")},
    )
    mention = mentions[0]
    assert mention["amounts"] == [7919.17, 400.0]
    assert mention["amount"] == 7919.17
    assert mention["fact_date"] == date(2010, 10, 1)
    assert mention["date_text"] == "2010-10-01"
    assert mention["parties"] == ["ТСЖ «Челюскинцев»", "Организация"]
    assert mention["negation"] is True


def test_gold_fact_keeps_unparsed_date_as_text() -> None:
    """«с июня по декабрь 2010 года» — не ISO, но терять запись нельзя."""
    payload = {
        "schema": "gold-v1",
        "answers": [
            {
                "item_id": "i1",
                "case_id": "c1",
                "decision": "FACT",
                "fact_type": "задолженность",
                "date": "с июня по декабрь 2010 года",
            }
        ],
    }
    valid, problems = validate_facts(payload)
    assert problems == []
    mention = to_gold_facts(
        valid,
        annotation_id="ann-1",
        case_id_of={"i1": "c1"},
        span_of={"i1": (0, 4, "text")},
    )[0]
    assert mention["fact_date"] is None
    assert mention["date_text"] == "с июня по декабрь 2010 года"
