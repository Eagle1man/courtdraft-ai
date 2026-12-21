"""Детерминированный паспорт из иска: извлечение, приоритеты, интеграция."""

from __future__ import annotations

import pytest

from app.agents.evidence_pack import EvidencePack
from app.drafting.claim_draft import generate_claim_draft
from app.drafting.passport_from_claim import extract_passport_from_claim, find_claim_document

FULL_CLAIM = """
В Арбитражный суд города Москвы

Истец: ООО "Ромашка", адрес: г. Москва, ул. Ленина, д. 1
Ответчик: ООО "Василек", адрес: г. Москва, ул. Пушкина, д. 2

ИСКОВОЕ ЗАЯВЛЕНИЕ
о взыскании задолженности по договору поставки

По договору поставки № 15 от 10.01.2025 Ответчик обязан оплатить товар.
Оплата не произведена.

Цена иска: 150 000,50 руб.

ПРОШУ:
1. Взыскать задолженность по договору поставки № 15 от 10.01.2025 в размере 120000 руб.
2. Взыскать неустойку за просрочку оплаты в размере 30 000,50 руб.

Приложения:
- договор поставки
- акт сверки

Дата подачи: 05.02.2026
"""


def _claim_pack(text: str = FULL_CLAIM, name: str = "iskovoe_zayavlenie.txt") -> EvidencePack:
    return EvidencePack(
        case_number="A-01-2026",
        court_name="Арбитражный суд города Москвы",
        documents={name: text},
    )


def test_full_claim_extracts_core_fields() -> None:
    result = extract_passport_from_claim(FULL_CLAIM, document_id="doc-1")

    assert result.document_id == "doc-1"
    assert result.court == "Арбитражный суд города Москвы"
    assert result.plaintiff["name"] == 'ООО "Ромашка"'
    assert result.defendant["name"] == 'ООО "Василек"'
    assert result.price == "150000.50"
    assert result.filing_date == "05.02.2026"
    assert result.subject is not None
    assert "задолженности" in result.subject.lower()
    assert len(result.demands) >= 2
    amounts = {d["amount"] for d in result.demands}
    assert "120000" in amounts
    assert "30000.50" in amounts


def test_each_field_has_source_or_gap_marker() -> None:
    result = extract_passport_from_claim(FULL_CLAIM, document_id="doc-1")
    by_name = {f.field: f for f in result.fields}

    assert by_name["plaintiff"].found is True
    assert by_name["plaintiff"].document_id == "doc-1"
    assert by_name["plaintiff"].fragment

    assert by_name["defendant"].found is True
    assert by_name["price"].found is True
    assert by_name["price"].fragment

    report = result.completeness_report()
    assert report["needs_review"] is True
    assert report["source"] == "claim_auto"


def test_claim_without_sums_marks_amount_gap() -> None:
    text = """
    Истец: Иванов Иван Иванович
    Ответчик: Петров Петр Петрович
    Прошу взыскать задолженность по договору займа.
    """
    result = extract_passport_from_claim(text, document_id="d2")

    assert result.plaintiff["name"] == "Иванов Иван Иванович"
    assert result.defendant["name"] == "Петров Петр Петрович"
    assert result.price is None
    assert any("price" in gap for gap in result.gaps)
    price_field = next(f for f in result.fields if f.field == "price")
    assert price_field.found is False
    assert "ТРЕБУЕТ ПРОВЕРКИ" in price_field.note


def test_claim_without_defendant_marks_gap() -> None:
    text = """
    Истец: ООО "Ромашка"
    Прошу взыскать долг в размере 10000 руб.
    """
    result = extract_passport_from_claim(text, document_id="d3")

    assert result.plaintiff["name"] == 'ООО "Ромашка"'
    assert result.defendant["name"] == ""
    assert any("defendant" in gap for gap in result.gaps)
    assert any(f.field == "defendant" and not f.found for f in result.fields)


def test_several_demands_with_sums_extracted() -> None:
    text = """
    Истец: ООО "Альфа"
    Ответчик: ООО "Бета"
    ПРОШУ:
    1. Взыскать основной долг в размере 50000 руб.
    2. Взыскать проценты в размере 1500 руб.
    3. Взыскать неустойку в размере 2500,75 руб.
    """
    result = extract_passport_from_claim(text, document_id="d4")

    assert len(result.demands) == 3
    amounts = [d["amount"] for d in result.demands]
    assert amounts == ["50000", "1500", "2500.75"]


def test_case_number_from_text_and_hint() -> None:
    text = "Иск по делу № А40-12345/2026\nИстец: А\nОтветчик: Б\nПрошу взыскать 1 руб."
    result = extract_passport_from_claim(text, document_id="d5")
    assert result.case_number == "А40-12345/2026"

    no_number = "Истец: А\nОтветчик: Б\nПрошу взыскать 1 руб."
    result2 = extract_passport_from_claim(
        no_number, document_id="d6", case_number_hint="2-100/2026"
    )
    assert result2.case_number == "2-100/2026"
    case_field = next(f for f in result2.fields if f.field == "case_number")
    assert case_field.note


def test_conflict_card_and_text_prefers_text() -> None:
    text = "Дело № А40-999/2026\nИстец: А\nОтветчик: Б\nПрошу взыскать 1 руб."
    result = extract_passport_from_claim(text, document_id="d7", case_number_hint="A-00-000")
    assert result.case_number == "А40-999/2026"
    case_field = next(f for f in result.fields if f.field == "case_number")
    assert case_field.found is True
    assert case_field.fragment


def test_idempotent_extraction() -> None:
    first = extract_passport_from_claim(FULL_CLAIM, document_id="doc-1", case_number_hint="A-1")
    second = extract_passport_from_claim(FULL_CLAIM, document_id="doc-1", case_number_hint="A-1")

    assert first.completeness_report() == second.completeness_report()
    assert first.to_claim_data() == second.to_claim_data()


def test_empty_document_gives_gaps_no_invention() -> None:
    result = extract_passport_from_claim("", document_id="empty")

    assert result.plaintiff["name"] == ""
    assert result.defendant["name"] == ""
    assert result.price is None
    assert result.demands == []
    assert result.gaps
    assert all(d.get("amount") in (None, "") for d in result.demands)
    assert "ТРЕБУЕТ ПРОВЕРКИ" in " ".join(result.gaps)


def test_find_claim_document_picks_claim_not_passport() -> None:
    docs = {
        "00-ПАСПОРТ-ДЕЛА.json": '{"schema":"case-passport/3.1"}',
        "iskovoe_zayavlenie.txt": "Исковое заявление\nИстец: А\nОтветчик: Б",
        "prilozhenie.txt": "Просто приложение",
    }
    found = find_claim_document(docs)
    assert found is not None
    assert found[0] == "iskovoe_zayavlenie.txt"


@pytest.mark.asyncio
async def test_claim_draft_builds_without_passport_when_claim_document_present() -> None:
    pack = _claim_pack()

    result = await generate_claim_draft(pack, {}, claim_data=None)

    assert result.provider == "rules"
    assert "нужен паспорт дела" not in result.text.lower()
    assert "Ромашка" in result.text
    assert "Василек" in result.text
    assert "150000.5" in result.text or "150000,5" in result.text or "150 000,5" in result.text
    assert any(
        "автоматически" in gap.lower() for section in result.sections for gap in section.gaps
    )
    assert all(section.needs_review for section in result.sections)


@pytest.mark.asyncio
async def test_no_claim_document_keeps_old_passport_prompt() -> None:
    pack = EvidencePack(
        case_number="A-2",
        court_name="Суд",
        documents={"prilozhenie.txt": "Приложение без исковой претензии"},
    )

    result = await generate_claim_draft(pack, {}, claim_data=None)

    assert result.provider == "rules"
    assert result.sections
    assert "нужен паспорт дела" in result.text.lower()
    assert result.sections[0].needs_review is True


def test_sums_with_kopecks_not_invented() -> None:
    text = """
    Истец: ООО "А"
    Ответчик: ООО "Б"
    Прошу взыскать долг в размере 12 345,67 руб. и пеню 89,10 руб.
    Цена иска: 12 434,77 руб.
    """
    result = extract_passport_from_claim(text, document_id="d8")

    assert result.price == "12434.77"
    amounts = {d["amount"] for d in result.demands}
    assert "12345.67" in amounts
    assert "89.10" in amounts
    for d in result.demands:
        assert d["amount"] in {"12345.67", "89.10", None}


def test_filing_date_formats_normalized() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление о взыскании долга.
    Прошу взыскать 100 руб.
    Дата подачи: 5.2.2026
    """
    result = extract_passport_from_claim(text, document_id="d9")
    assert result.filing_date == "05.02.2026"


@pytest.mark.asyncio
async def test_auto_passport_does_not_override_explicit_claim_data() -> None:
    pack = _claim_pack()
    explicit = {
        "court_name": "Явный суд",
        "plaintiff": {"name": "Явный истец"},
        "defendant": {"name": "Явный ответчик"},
        "demands": [{"kind": "debt", "amount": "1", "description": "тест"}],
    }

    result = await generate_claim_draft(pack, {}, claim_data=explicit)

    assert "Явный истец" in result.text
    assert not any(
        "автоматически из искового заявления" in g.lower() for s in result.sections for g in s.gaps
    )


def test_party_address_does_not_capture_next_paragraph() -> None:
    """Адрес ответчика не должен втягивать следующий абзац иска.

    Находка с E2E: после реквизитов ответчика шёл абзац обстоятельств без
    заголовка, и весь абзац попал в адрес.
    """
    text = FULL_CLAIM.replace(
        'Ответчик: ООО "Василек", адрес: г. Москва, ул. Пушкина, д. 2',
        'Ответчик: ООО "Василек", адрес: г. Москва, ул. Пушкина, д. 2\n\n'
        "По договору поставки № 15 от 10.01.2025 Ответчик обязан оплатить товар.",
    )
    extraction = extract_passport_from_claim(
        text,
        document_id="doc-1",
        case_number_hint="A-01-2026",
        court_hint="Арбитражный суд города Москвы",
        category_hint="поставка",
    )
    address = extraction.defendant.get("address", "")
    assert "Пушкина" in address
    assert "По договору" not in address


MULTI_DEMAND = """
Исковое заявление о взыскании задолженности

В Ленинский районный суд г. Саратова
Истец: Иванов Иван Иванович, адрес: г. Саратов, ул. Ленина, д. 1
Ответчик: Петров Петр Петрович, адрес: г. Саратов, ул. Мира, д. 2

ПРОШУ:
1. Взыскать задолженность по договору займа в размере 300 000 рублей, проценты 12 500 рублей, расходы по госпошлине 9 200 рублей.
"""


def test_multi_amount_kinds_detected_by_nearest_words() -> None:
    """В одном пункте три требования — у каждого свой вид.

    «проценты» в конце пункта делали процентом и основной долг, и
    госпошлину. Вид определяется словами непосредственно перед суммой.
    """
    extraction = extract_passport_from_claim(
        MULTI_DEMAND,
        document_id="doc-1",
        case_number_hint="2-109/2026",
        court_hint="Ленинский районный суд г. Саратова",
        category_hint="займ",
    )
    kinds = {item["amount"]: item["kind"] for item in extraction.demands}
    assert kinds == {"300000": "debt", "12500": "interest", "9200": "fee"}


async def test_claim_price_excludes_state_duty() -> None:
    """Цена иска — сумма требований без госпошлины."""
    result = await generate_claim_draft(_claim_pack(MULTI_DEMAND), {})
    text = result.text.replace("\xa0", " ")
    assert "Цена иска: 312500" in text
    assert "Цена иска: 321700" not in text
