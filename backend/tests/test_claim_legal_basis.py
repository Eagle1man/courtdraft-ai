from __future__ import annotations

import pytest

from app.agents.evidence_pack import EvidencePack
from app.drafting.claim_draft import generate_claim_draft
from app.drafting.passport_from_claim import extract_passport_from_claim


def _pack(text: str, name: str = "iskovoe_zayavlenie.txt") -> EvidencePack:
    return EvidencePack(
        case_number="2-100/2026",
        court_name="Ленинский районный суд г. Саратова",
        documents={name: text},
    )


CLAIM_WITH_NORMS = """
В Ленинский районный суд г. Саратова
Истец: Иванов Иван Иванович, адрес: г. Саратов, ул. Ленина, д. 1
Ответчик: Петров Петр Петрович, адрес: г. Саратов, ул. Мира, д. 2

Исковое заявление
о взыскании задолженности по договору займа

На основании статей 807, 809, 810 ГК РФ, статей 131, 132 ГПК РФ прошу:

ПРОШУ:
1. Взыскать долг в размере 100 000 руб.
"""


def test_extracts_norms_from_claim_text() -> None:
    result = extract_passport_from_claim(CLAIM_WITH_NORMS, document_id="isk.txt")

    refs = [item["ref"] for item in result.legal_basis]
    assert "ст. 807 ГК РФ" in refs
    assert "ст. 809 ГК РФ" in refs
    assert "ст. 810 ГК РФ" in refs
    assert "ст. 131 ГПК РФ" in refs
    assert "ст. 132 ГПК РФ" in refs
    assert all(item["document_id"] == "isk.txt" for item in result.legal_basis)
    assert all(item["fragment"] for item in result.legal_basis)


def test_two_article_groups_are_extracted() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление о взыскании долга.
    На основании статей 309, 310 ГК РФ, а также статей 131, 132 ГПК РФ прошу взыскать долг.
    """
    result = extract_passport_from_claim(text, document_id="d1")
    refs = [item["ref"] for item in result.legal_basis]
    assert "ст. 309 ГК РФ" in refs
    assert "ст. 310 ГК РФ" in refs
    assert "ст. 131 ГПК РФ" in refs
    assert "ст. 132 ГПК РФ" in refs


def test_no_norms_gives_empty_basis_and_gap() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление о взыскании долга.
    Прошу взыскать 10 000 руб.
    """
    result = extract_passport_from_claim(text, document_id="d2")

    assert result.legal_basis == []
    assert any("legal_basis" in gap for gap in result.gaps)
    basis_field = next(f for f in result.fields if f.field == "legal_basis")
    assert basis_field.found is False


def test_norm_only_in_appendix_is_not_extracted() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление о взыскании долга.
    Прошу взыскать 10 000 руб.

    Приложения:
    1. Выписка из ст. 333 ГК РФ
    2. Копия договора
    """
    result = extract_passport_from_claim(text, document_id="d3")

    refs = [item["ref"] for item in result.legal_basis]
    assert "ст. 333 ГК РФ" not in refs
    assert result.legal_basis == []


def test_norm_refs_are_deduped() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление о взыскании долга.
    В обоснование ссылаюсь на ст. 395 ГК РФ.
    Также указываю на ст. 395 ГК РФ.
    Прошу взыскать долг.
    """
    result = extract_passport_from_claim(text, document_id="d4")

    refs = [item["ref"] for item in result.legal_basis]
    assert refs.count("ст. 395 ГК РФ") == 1


def test_code_not_in_allowlist_is_ignored() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление.
    Ссылаюсь на ст. 5 КоАП РФ и ст. 309 ГК РФ.
    Прошу взыскать долг.
    """
    result = extract_passport_from_claim(text, document_id="d5")

    refs = [item["ref"] for item in result.legal_basis]
    assert "ст. 309 ГК РФ" in refs
    assert not any("КоАП" in ref for ref in refs)


def test_reference_with_part_and_point_preserved() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление.
    Основание: п. 1 ст. 395 ГК РФ, частью 2 статьи 61.1 ГПК РФ.
    Прошу взыскать долг.
    """
    result = extract_passport_from_claim(text, document_id="d6")

    refs = [item["ref"] for item in result.legal_basis]
    assert "п. 1 ст. 395 ГК РФ" in refs
    assert "ч. 2 ст. 61.1 ГПК РФ" in refs


def test_source_fragment_is_preserved() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление.
    На основании статей 807, 809 ГК РФ прошу взыскать долг.
    """
    result = extract_passport_from_claim(text, document_id="d7")

    assert result.legal_basis
    first = result.legal_basis[0]
    assert "807" in first["fragment"]
    assert "ГК РФ" in first["fragment"]


def test_explicit_claim_data_with_norms_is_not_overridden() -> None:
    # Явный claim_data: конструктор должен сохранить нормы как есть.
    from app.drafting.claim_builder import ClaimBuildInput

    explicit = {
        "court_name": "Суд",
        "plaintiff": {"name": "Истец"},
        "defendant": {"name": "Ответчик"},
        "demands": [{"kind": "debt", "amount": "1", "description": "долг"}],
        "legal_basis": [
            {"ref": "ст. 999 ГК РФ", "fragment": "ручной ввод", "document_id": "manual"}
        ],
    }
    built = ClaimBuildInput.from_dict(explicit)
    assert [n.ref for n in built.legal_basis] == ["ст. 999 ГК РФ"]
    assert built.legal_basis[0].document_id == "manual"


@pytest.mark.asyncio
async def test_explicit_claim_data_norms_not_replaced_by_document() -> None:
    # Если claim_data передан явно, авто-извлечение из иска не запускается.
    explicit = {
        "court_name": "Суд",
        "plaintiff": {"name": "Истец"},
        "defendant": {"name": "Ответчик"},
        "demands": [{"kind": "debt", "amount": "1", "description": "долг"}],
        "legal_basis": [
            {"ref": "ст. 999 ГК РФ", "fragment": "ручной ввод", "document_id": "manual"}
        ],
    }
    pack = _pack(CLAIM_WITH_NORMS)  # в документе другие нормы
    result = await generate_claim_draft(pack, {}, claim_data=explicit)

    legal = next(section for section in result.sections if section.key == "legal_basis")
    assert "ст. 999 ГК РФ" in legal.text
    assert "ст. 807 ГК РФ" not in legal.text
    assert "ст. 131 ГПК РФ" not in legal.text


@pytest.mark.asyncio
async def test_render_legal_basis_with_verification_caveat() -> None:
    pack = _pack(CLAIM_WITH_NORMS)
    result = await generate_claim_draft(pack, {}, claim_data=None)

    legal = next(section for section in result.sections if section.key == "legal_basis")
    assert "ст. 807 ГК РФ" in legal.text
    assert "ст. 131 ГПК РФ" in legal.text
    assert "как указано в исковом заявлении" in legal.text.lower()
    assert "применение норм требует проверки специалистом" in legal.text.lower()
    assert "источник:" in legal.text.lower()
    assert legal.needs_review is True
    assert any("проверки специалистом" in gap.lower() for gap in legal.gaps)


@pytest.mark.asyncio
async def test_no_norms_keeps_placeholder() -> None:
    text = """
    Истец: А
    Ответчик: Б
    Исковое заявление о взыскании долга.
    Прошу взыскать 10 000 руб.
    """
    pack = _pack(text)
    result = await generate_claim_draft(pack, {}, claim_data=None)

    legal = next(section for section in result.sections if section.key == "legal_basis")
    assert "требует подбора" in legal.text.lower()
    assert "как указано в исковом заявлении" not in legal.text.lower()
    assert "гк рф" not in legal.text.lower()
    assert "гпк рф" not in legal.text.lower()
    assert any("не подтверждены источниками" in gap.lower() for gap in legal.gaps)


@pytest.mark.asyncio
async def test_manual_constructor_without_norms_keeps_old_behavior() -> None:
    explicit = {
        "court_name": "Суд",
        "plaintiff": {"name": "Истец"},
        "defendant": {"name": "Ответчик"},
        "demands": [{"kind": "debt", "amount": "1000", "description": "долг"}],
        "facts": [{"date": "01.01.2026", "text": "Факт", "source_document": "doc.txt"}],
    }
    pack = EvidencePack(case_number="X", court_name="Суд")
    result = await generate_claim_draft(pack, {}, claim_data=explicit)

    legal = next(section for section in result.sections if section.key == "legal_basis")
    assert "не подтверждены источниками" in legal.text.lower() or "требует подбора" in legal.text.lower()
    assert "как указано в исковом заявлении" not in legal.text.lower()
