"""Остаточные PII в политике уголовного контура.

Проверяем согласованность `policy.residual_pii` с маскировкой `CaseVault`:
обычные слова и токены не должны блокировать внешнюю отправку, а настоящие
ФИО, телефоны, даты и идентификаторы — должны.
"""
from __future__ import annotations

import pytest

from app.criminal.policy import residual_pii
from app.criminal.vault import CaseVault
from app.masking import MaskingError, assert_external_safe


def test_line_break_does_not_glue_common_words_into_person() -> None:
    """«Тест Тестович» + перенос строки + «Права» — не одно ФИО."""
    text = (
        "Тест Тестович\n"
        "Права, предусмотренные ст. 47 УПК РФ, разъяснены."
    )
    assert residual_pii(text) == []


def test_testimony_words_are_not_person() -> None:
    assert residual_pii("Показания записаны с моих слов верно.") == []
    assert residual_pii("Пробный экземпляр протокола.") == []


def test_allowed_vault_tokens_are_not_residual_pii() -> None:
    text = (
        "Допрошен [ЛИЦО-1], дело [ДЕЛО-1], событие [ДАТА:D+1], "
        "орган [ОРГ-2], адрес [АДРЕС-3], телефон [ТЕЛ-4], "
        "документ [ДОК-5], [ИДЕНТ-6]. [ДАТА:D-120]"
    )
    assert residual_pii(text) == []


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Иванов Иван Иванович", "person"),
        ("Смирнова Ольга Викторовна", "person"),
        ("Петров П.П.", "person"),
        ("И.И. Петров", "person"),
        ("Допрошен: Свидетель 0001 Пробный Пробович", "person"),
        ("+7 916 123-45-67", "phone"),
        ("8 (916) 123-45-67", "phone"),
        ("79161234567", "phone"),
        ("15.03.2024", "calendar_date"),
        ("2024-03-15", "calendar_date"),
        ("СНИЛС 123-456-789 01", "identifier"),
        ("ИНН 7707083893", "identifier"),
        ("паспорт 45 06 123456", "identifier"),
        ("770708389312", "identifier"),
    ],
)
def test_real_pii_is_still_detected(text: str, category: str) -> None:
    assert category in residual_pii(text)


def test_empty_and_ordinary_protocol_are_clean() -> None:
    assert residual_pii("") == []
    assert residual_pii("   \n\t ") == []
    text = (
        "Протокол допроса свидетеля\n"
        "Права, предусмотренные ст. 56 УПК РФ, разъяснены.\n"
        "Показания записаны с моих слов верно.\n"
        "Замечаний к протоколу не поступило.\n"
    )
    assert residual_pii(text) == []


def test_masked_case_header_passes_external_guard() -> None:
    text = (
        "ПРОТОКОЛ допроса свидетеля № 1\n"
        "Уголовное дело № 1-247/2026\n"
        "Дата: 14.03.2024\n"
        "Допрошен: Свидетель 0001 Пробный Пробович\n"
        "Показания записаны с моих слов верно.\n"
    )
    vault = CaseVault.build("case-1", [text])
    masked, report = vault.mask(text)

    assert "1-247/2026" not in masked
    assert "Пробный" not in masked
    assert not report.leaks
    assert residual_pii(masked) == []
    assert_external_safe(masked)


@pytest.mark.parametrize(
    "text",
    [
        "Допрошен Иванов Иван Иванович.",
        "Допрошен Петров П.П.",
    ],
)
def test_external_guard_rejects_unmasked_person(text: str) -> None:
    assert "person" in residual_pii(text)
    with pytest.raises(MaskingError):
        assert_external_safe(text)
