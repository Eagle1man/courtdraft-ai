from __future__ import annotations

import pytest

from app.masking import MaskingError, MaskingPolicy, assert_external_safe, mask_text


def test_mask_text_replaces_pii_without_leaking_values() -> None:
    source = (
        "Истец Смирнова Ольга Викторовна, тел. +7 (999) 123-45-67, "
        "адрес: г. Москва, ул. Ленина, д. 5, кв. 10. "
        "Дата рождения 01.02.1990. Паспорт 4510 123456."
    )
    result = mask_text(source, secret="test-secret")

    assert result.safe
    assert "Смирнова" not in result.text
    assert "123-45-67" not in result.text
    assert "Ленина" not in result.text
    assert "01.02.1990" not in result.text
    assert "4510 123456" not in result.text
    assert "<ФИО1>" in result.text
    assert "<ТЕЛЕФОН1>" in result.text
    assert "<АДРЕС1>" in result.text
    assert "<ДАТА_РОЖДЕНИЯ1>" in result.text
    assert "<ПАСПОРТ1>" in result.text
    assert all("value" not in finding.as_dict() for finding in result.findings)


def test_passport_written_as_two_pairs_is_masked() -> None:
    """«45 18 765432» — та же серия и номер, записанные с пробелом."""
    result = mask_text("паспорт 45 18 765432, выдан ОВД", secret="test-secret")
    assert result.safe
    assert "765432" not in result.text
    assert "<ПАСПОРТ1>" in result.text


def test_document_date_is_not_a_birth_date() -> None:
    """«Дата: 10.09.2024» — дата документа; маскировать её нельзя."""
    result = mask_text("Дата: 10.09.2024. Исковое заявление подано в суд.", secret="test-secret")
    assert "10.09.2024" in result.text
    assert "<ДАТА_РОЖДЕНИЯ" not in result.text


def test_birth_date_written_after_the_date_is_masked() -> None:
    """«14.05.1987 года рождения» и «03.09.1980 г.р.» — это ПИИ."""
    for source in (
        "Истец Иванов Иван Иванович, 14.05.1987 года рождения, проживает в городе.",
        "Ответчик Петров Пётр Петрович, 03.09.1980 г.р., паспорт утерян.",
    ):
        result = mask_text(source, secret="test-secret")
        assert result.safe
        assert "14.05.1987" not in result.text
        assert "03.09.1980" not in result.text
        assert "<ДАТА_РОЖДЕНИЯ1>" in result.text


def test_same_value_gets_stable_token_and_different_location_ids() -> None:
    source = "+7 999 123-45-67, ещё +7 999 123-45-67"
    result = mask_text(source, secret="test-secret")
    tokens = {finding.token for finding in result.findings}
    assert tokens == {"<ТЕЛЕФОН1>"}
    assert len({finding.id for finding in result.findings}) == 2


def test_policy_can_disable_category() -> None:
    policy = MaskingPolicy(categories=frozenset({"phone"}))
    result = mask_text("Смирнова Ольга Викторовна, +7 999 123-45-67", policy=policy)
    assert "Смирнова Ольга Викторовна" in result.text
    assert "+7 999 123-45-67" not in result.text


def test_external_guard_fails_closed_and_accepts_masked_text() -> None:
    raw = "Ответчик Кузнецов Андрей Павлович"
    with pytest.raises(MaskingError, match="Внешняя отправка заблокирована"):
        assert_external_safe(raw)
    masked = mask_text(raw, secret="test-secret")
    assert_external_safe(masked.text)


def test_organization_phrase_is_not_masked_as_short_person() -> None:
    source = "по ключевой ставке Банка России"
    result = mask_text(source, secret="test-secret")
    assert result.text == source
    assert not result.findings


def test_address_mask_does_not_swallow_next_paragraph() -> None:
    result = mask_text(
        "Центральный районный суд г. Москвы\n\nИстец: Воронцова Мария Андреевна",
        secret="test-secret",
    )
    assert "Москвы" not in result.text
    assert "Воронцова" not in result.text
    assert "Истец:" in result.text
    assert "\n\nИстец:" in result.text


def test_ocr_confusions_are_detected() -> None:
    source = (
        "Телефон: +/ 999 123-45-67\n"
        "Адрес: г. Москва, yn. Ленина, д. 5, KB. 10\n"
        "PMO: 10900000001234\n"
        "Nata рождения: 01.02.1990"
    )
    result = mask_text(source, secret="test-secret")
    categories = {item.category for item in result.findings}
    assert {"phone", "address", "rpo", "birth_date"} <= categories
    for token in ("999 123-45-67", "Ленина", "10900000001234", "01.02.1990"):
        assert token not in result.text


def test_rpo_is_masked() -> None:
    result = mask_text(
        "Почтовый идентификатор (РПО): 10900000001234",
        secret="test-secret",
    )
    assert "10900000001234" not in result.text
    assert "<РПО1>" in result.text
    with pytest.raises(MaskingError):
        assert_external_safe("РПО № 10900000001234")


def test_short_full_name_is_masked() -> None:
    result = mask_text("Иванов Иван подал иск", secret="test-secret")
    assert "Иванов Иван" not in result.text
    assert "<ФИО1>" in result.text


def test_surname_with_initials_is_masked_in_all_cases() -> None:
    source = " ".join(
        [
            "Подпись: Соколов А.В.; истцом (Воронцовой М.А.);",
            "к Соколову А.В.; М.А. Воронцова;",
            "Достоевского Ф.М.; Достоевскому Ф.М.; Достоевским Ф.М.;",
            "Достоевском Ф.М.; Толстого Л.Н.; Толстому Л.Н.;",
            "Толстым Л.Н.; Толстом Л.Н.; Ивановыми А.И.;",
            "Ивановы А.И.; Соколовы А.В.; Кузнецовы П.П.",
        ]
    )
    result = mask_text(source, secret="test-secret")
    for raw in (
        "Соколов А.В.",
        "Воронцовой М.А.",
        "Соколову А.В.",
        "М.А. Воронцова",
        "Достоевского Ф.М.",
        "Достоевскому Ф.М.",
        "Достоевским Ф.М.",
        "Достоевском Ф.М.",
        "Толстого Л.Н.",
        "Толстому Л.Н.",
        "Толстым Л.Н.",
        "Толстом Л.Н.",
        "Ивановыми А.И.",
        "Ивановы А.И.",
        "Соколовы А.В.",
        "Кузнецовы П.П.",
    ):
        assert raw not in result.text
    assert result.safe


def test_token_allocator_is_shared_between_fragments() -> None:
    from app.masking.text import TokenAllocator

    allocator = TokenAllocator()
    first = mask_text(
        "Смирнова Ольга Викторовна", secret="test-secret", allocator=allocator
    )
    second = mask_text(
        "Кузнецов Андрей Павлович", secret="test-secret", allocator=allocator
    )
    assert first.findings[0].token == "<ФИО1>"
    assert second.findings[0].token == "<ФИО2>"


def test_finding_ids_include_location() -> None:
    from app.masking.text import TokenAllocator

    allocator = TokenAllocator()
    first = mask_text(
        "Смирнова Ольга Викторовна",
        secret="test-secret",
        base_location={"paragraph": 1},
        allocator=allocator,
    )
    allocator2 = TokenAllocator()
    second = mask_text(
        "Смирнова Ольга Викторовна",
        secret="test-secret",
        base_location={"paragraph": 2},
        allocator=allocator2,
    )
    assert first.findings[0].id != second.findings[0].id
