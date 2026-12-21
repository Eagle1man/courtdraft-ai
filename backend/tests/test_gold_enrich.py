"""Перенос сведений из комментария разметчика в поля Gold."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.gold_enrich import classify, enrich_row, extract_amount, main

MARK = "тип не указан разметчиком, проставлено значение по умолчанию"


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "gold_id": "g-1",
        "fact_type": "иное",
        "amount": None,
        "note": MARK,
    }
    row.update(overrides)
    return row


def test_classify_payment() -> None:
    assert classify("19.03.2025 — истец уплатил государственную пошлину") == "оплата"


def test_classify_interest_is_damage() -> None:
    assert classify("395 ГК РФ за период: 23 430,35 руб.") == "ущерб"


def test_norm_reference_is_its_own_type() -> None:
    assert classify("98 ГПК РФ стороне, в пользу которой состоялось решение суда") == "норма права"
    assert classify("310 ГК РФ односторонний отказ не допускается") == "норма права"


def test_classify_contract() -> None:
    assert classify("Договор займа б/н от 01.07.2024.") == "договор"


def test_classify_unknown_returns_none() -> None:
    assert classify("Обе стороны согласны с обстоятельствами.") is None


def test_attachment_list_is_document() -> None:
    assert classify("3 | Копия расписки от 01.07.2024 | 1") == "документ"


def test_page_marker_beats_payment() -> None:
    # Без приоритета «чек-ордер» увёл бы строку описи в оплату.
    assert classify("6 | Чек-ордер № 000777 от 19.03.2025 | 8") == "документ"


def test_amount_with_pipe_is_not_attachment() -> None:
    # Разделитель перед суммой — часть платёжного документа, не номер страницы.
    assert classify("Сумма: | 50 000,00 (Пятьдесят тысяч) рублей 00 копеек") != "документ"


def test_deadline_is_term() -> None:
    assert classify("Окончание срока для добровольного исполнения: 28.02.2025") == "срок"


def test_procedural_action() -> None:
    assert classify("18.02.2025 — претензия вручена ответчику.") == "процессуальное действие"
    assert classify("20.03.2025 — копия искового заявления направлена ответчику") == (
        "процессуальное действие"
    )


def test_extract_amount_from_comment() -> None:
    assert extract_amount("ответчик частично возвратил 50 000,00 руб.") == 50000.0
    assert extract_amount("проценты 23 430,35 руб.") == 23430.35
    assert extract_amount("без суммы") is None


def test_dates_are_not_amounts() -> None:
    assert extract_amount("Дата вручения адресату: 18.02.2025") is None
    assert extract_amount("05.09.2024 — ответчик частично возвратил 50 000,00 руб.") == 50000.0
    assert extract_amount("Окончание срока: 28.02.2025") is None


def test_enrich_sets_type_and_amount() -> None:
    row, changes = enrich_row(
        _row(note=MARK + " | 1) Основной долг по договору займа: 200 000,00 руб.")
    )
    assert row["fact_type"] == "задолженность"
    assert row["amount"] == 200000.0
    assert "type=задолженность" in changes


def test_contract_interest_is_not_a_claim() -> None:
    # «Не предусмотрены» — условие договора, а не денежное требование.
    assert classify("Проценты за пользование суммой займа по договору не предусмотрены.") == (
        "договор"
    )


def test_obligation_to_return_is_not_a_payment() -> None:
    assert classify("Заёмщик обязуется возвратить сумму займа в срок") == "договор"


def test_completed_return_is_payment() -> None:
    assert classify("05 сентября 2024 года Вы частично возвратили сумму займа") == "оплата"


def test_comment_is_used_when_quote_has_no_signal() -> None:
    row, _ = enrich_row(
        _row(
            note=MARK + " | Платёжное-поручение 50 000",
            span={"quote": "Сумма: | 50 000,00 (Пятьдесят тысяч) рублей"},
        )
    )
    assert row["fact_type"] == "оплата"


def test_no_signal_anywhere_stays_unresolved() -> None:
    row, _ = enrich_row(_row(note=MARK, span={"quote": "Сумма: | 50 000,00 рублей"}))
    assert row["fact_type"] == "иное"
    assert "тип не определён" in str(row["note"])


def test_quote_wins_over_comment() -> None:
    # Комментарий говорил о задолженности, а факт — о передаче займа.
    row, _ = enrich_row(
        _row(
            fact_type="иное",
            note="расписка подтверждающая факт задолженности",
            span={"quote": "настоящей распиской подтверждаю, что получил денежные средства в качестве займа"},
        )
    )
    assert row["fact_type"] == "договор"


def test_enrich_keeps_explicit_type() -> None:
    row, changes = enrich_row(_row(fact_type="оплата", note="госпошлина 6 000,00"))
    assert row["fact_type"] == "оплата"
    assert "type=" not in " ".join(changes)


def test_enrich_does_not_touch_existing_amount() -> None:
    row, _ = enrich_row(_row(fact_type="иное", amount=100.0, note="возврат 50 000,00"))
    assert row["amount"] == 100.0


def test_enrich_clears_default_marker() -> None:
    row, _ = enrich_row(_row(note=MARK + " | Платёжное поручение № 78 от 05.09.2024."))
    assert "по умолчанию" not in str(row["note"])
    assert "Платёжное поручение" in str(row["note"])


def test_enrich_takes_type_from_span_when_note_is_a_marker() -> None:
    row, changes = enrich_row(
        _row(
            note=MARK,
            span={"quote": "Госпошлина уплачена: 6 000,00 руб.", "start": 0, "end": 34},
        )
    )
    assert row["fact_type"] == "оплата"
    assert "type=оплата" in changes


def test_force_reclassifies_and_keeps_history() -> None:
    row, changes = enrich_row(
        _row(fact_type="поставка", note="Платёжное-поручение 50 000"),
        force=True,
    )
    assert row["fact_type"] == "оплата"
    assert "было: поставка" in str(row["note"])
    assert "type=оплата" in changes


def test_force_does_not_lose_the_annotator_comment() -> None:
    row, _ = enrich_row(
        _row(fact_type="иное", note="расписка подтверждающая факт задолженности"),
        force=True,
    )
    assert "расписка подтверждающая факт задолженности" in str(row["note"])


def test_repeat_run_does_not_change_the_row_twice() -> None:
    row, _ = enrich_row(
        _row(note=MARK, span={"quote": "18.02.2025 — претензия вручена ответчику."})
    )
    once, changes = enrich_row(row)
    assert changes == []
    assert once["fact_type"] == "процессуальное действие"


def test_date_is_taken_when_the_quote_has_exactly_one() -> None:
    from scripts.gold_enrich import fill_date

    row = _row(span={"quote": "01.08.2024 ответчик возвратил 10 000 руб."}, date_text="")
    assert fill_date(row) == "01.08.2024"
    assert row["date_text"] == "01.08.2024"
    assert row["fact_date"] == "2024-08-01"


def test_period_with_two_dates_is_left_to_the_annotator() -> None:
    """«с 11.08.2024 по 05.03.2025» — это период, одна дата соврёт."""
    from scripts.gold_enrich import fill_date

    row = _row(span={"quote": "за период с 11.08.2024 по 05.03.2025"}, date_text="")
    assert fill_date(row) is None
    assert row.get("date_text") == ""


def test_existing_date_is_not_overwritten() -> None:
    from scripts.gold_enrich import fill_date

    row = _row(span={"quote": "01.08.2024 возврат"}, date_text="2024-08-01")
    assert fill_date(row) is None


def test_dates_only_does_not_touch_type() -> None:
    """«иное» — осознанный выбор разметчика, автоматика его не переписывает."""
    from scripts.gold_enrich import enrich_row

    row = _row(
        fact_type="иное",
        note="",
        span={"quote": "Организация не имела права выставлять квитанции 01.08.2024"},
        date_text="",
    )
    enriched, changes = enrich_row(row, dates_only=True)

    assert enriched["fact_type"] == "иное"
    assert changes == ["date=01.08.2024"]


def test_main_rewrites_file_and_keeps_backup(tmp_path: Path) -> None:
    path = tmp_path / "gold.jsonl"
    rows = [
        _row(gold_id="g-1", note=MARK + " | госпошлина 6 000,00 руб."),
        _row(gold_id="g-2", note=MARK + " | без признаков"),
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    assert main(["--gold", str(path)]) == 0
    saved = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert saved[0]["fact_type"] == "оплата"
    assert saved[0]["amount"] == 6000.0
    assert saved[1]["fact_type"] == "иное"
    assert (tmp_path / "gold.jsonl.bak").exists()
