"""Ложные срабатывания маскировки уголовного контура (CaseVault).

Проверяем, что обычные слова не становятся ЛИЦОМ, номер дела получает
отдельную категорию ДЕЛО, а настоящие ФИО, телефоны и даты по-прежнему
скрываются до внешней отправки.
"""
from __future__ import annotations

import pytest

from app.criminal.policy import residual_pii
from app.criminal.vault import CaseVault
from app.masking import assert_external_safe


def _vault(texts: list[str]) -> CaseVault:
    return CaseVault.build("case-1", texts)


def test_rights_word_is_not_masked_as_person() -> None:
    text = "Права, предусмотренные ст. 47 УПК РФ, разъяснены."
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert masked == text
    assert not report.leaks
    assert not [entry for entry in vault.entries if entry.kind == "ЛИЦО"]


def test_testimony_word_is_not_masked_as_person() -> None:
    text = "Показания записаны с моих слов верно, протокол мною прочитан."
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert masked == text
    assert not report.leaks
    assert not [entry for entry in vault.entries if entry.kind == "ЛИЦО"]


def test_multiline_protocol_does_not_glue_common_words_into_person() -> None:
    """Перенос строки раньше склеивал «Тест Тестович» + «Права» в ФИО."""
    text = (
        "Допрошен: Потерпевший 001 Тест Тестович\n"
        "Права, предусмотренные ст. 42 УПК РФ, разъяснены.\n"
        "Показания записаны с моих слов верно.\n"
    )
    vault = _vault([text])
    values = {entry.value for entry in vault.entries if entry.kind == "ЛИЦО"}
    assert not values & {"Права", "слов", "Тест", "Пробный", "Тестович", "Пробович"}
    masked, report = vault.mask(text)
    assert "Права" in masked
    assert "слов" in masked
    # Пара «имя + отчество» в контексте роли остаётся человеком и скрывается.
    assert "Тест Тестович" not in masked
    assert not report.leaks


def test_common_word_is_not_masked_outside_person_context() -> None:
    vault = _vault([
        "Допрошен: Потерпевший 001 Тест Тестович",
        "Права, предусмотренные ст. 42 УПК РФ, разъяснены.",
    ])
    text = "Тест пройден. Права разъяснены. Пробный экземпляр."
    masked, report = vault.mask(text)
    assert masked == text
    assert not report.leaks


@pytest.mark.parametrize(
    "name",
    [
        "Иванов Иван Иванович",
        "Смирнова Ольга Викторовна",
        "Кузнецов Артём Павлович",
        "Морозова Елена Сергеевна",
    ],
)
def test_full_names_are_still_masked(name: str) -> None:
    vault = _vault([name])
    masked, report = vault.mask(name)
    assert "[ЛИЦО-" in masked
    for part in name.split():
        assert part not in masked
    assert not report.leaks


@pytest.mark.parametrize("name", ["Петров П.П.", "Сидоров С.С."])
def test_surname_with_initials_is_still_masked(name: str) -> None:
    vault = _vault([name])
    masked, report = vault.mask(name)
    assert name.split()[0] not in masked
    assert "[ЛИЦО-" in masked
    assert not report.leaks


def test_case_number_is_tokenized_without_blocking_external_send() -> None:
    text = "Уголовное дело № 1-247/2026. Допрошен Иванов Иван Иванович."
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert "1-247/2026" not in masked
    assert "[ДЕЛО-1]" in masked
    assert not report.leaks
    assert residual_pii(masked) == []
    assert_external_safe(masked)
    restored, problems = vault.unmask(masked)
    assert not problems
    assert "1-247/2026" in restored


def test_phone_and_calendar_date_are_still_masked() -> None:
    text = "Телефон +7 916 123-45-67, дата 15.03.2024."
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert "123-45-67" not in masked
    assert "15.03.2024" not in masked
    assert "[ТЕЛ-1]" in masked
    assert "[ДАТА:D" in masked
    assert not report.leaks


def test_corpus_document_header_no_longer_blocks_external_send() -> None:
    text = (
        "ПРОТОКОЛ допроса свидетеля № 1\n"
        "Уголовное дело № 1-247/2026\n"
        "Дата: 14.03.2024\n"
        "Лист дела: 5\n"
        "\n"
        "Допрошен: Свидетель 0001 Пробный Пробович\n"
        "Об ответственности по ст. 307, 308 УК РФ предупреждён.\n"
        "Права, предусмотренные ст. 56 УПК РФ, разъяснены.\n"
        "Показания записаны с моих слов верно.\n"
    )
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert not report.leaks
    assert "1-247/2026" not in masked
    assert "Права" in masked and "слов" in masked
    assert_external_safe(masked)


def test_document_structure_words_are_not_persons() -> None:
    """«Лист дела» и «Том» — структура документа, а не люди."""
    text = "Лист дела: 5\nТом 2\nОпись документов\nПодпись: ____"
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert "Лист дела" in masked
    assert "Том 2" in masked
    assert not [entry for entry in vault.entries if entry.kind == "ЛИЦО"]
    assert not report.leaks


def test_full_name_with_document_word_surname_is_still_masked() -> None:
    """Фамилия «Лист» в полном ФИО маскируется, а «Лист дела» — нет."""
    text = "Лист Иван Иванович допрошен.\nЛист дела: 5"
    vault = _vault([text])
    masked, report = vault.mask(text)
    assert "Лист Иван Иванович" not in masked
    assert "[ЛИЦО-1]" in masked
    assert "Лист дела" in masked
    assert not report.leaks
