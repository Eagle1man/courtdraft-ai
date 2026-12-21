"""Проверки переноса материалов дел в `data/gold/source`.

Скрипт стоит на границе между хранилищем и разметкой: он решает, что
считать делом, и не пропускает ли он персональные данные дальше.
"""

from __future__ import annotations

from pathlib import Path

from scripts.gold_sources import (
    case_id_from_text,
    content_key,
    document_title,
    has_raw_pii,
    is_stub,
    looks_anonymized,
    prepare_documents,
    read_text_file,
)


def test_case_id_skips_placeholder_number() -> None:
    """«дело № <НОМЕР>» — не номер: иначе все обезличенные дела одно дело."""
    documents = [("01-иск", "рассмотрев дело № <НОМЕР> по иску ФИО к Организация")]
    assert case_id_from_text(documents, "vm-abc") == "vm-abc"


def test_case_id_uses_real_number() -> None:
    documents = [("01-иск", "гражданское дело № 2-7/2013 по иску ФИО")]
    assert case_id_from_text(documents, "vm-abc") == "case-2-7-2013"


def test_anonymized_marker_detected() -> None:
    assert looks_anonymized("ФИО обратился в суд к Организация")
    assert looks_anonymized("Истец <ОБЕЗЛИЧИНО> пояснил")


def test_raw_passport_cancels_anonymized_marker() -> None:
    """Маркер рядом с настоящим номером паспорта — не обезличенный текст."""
    text = "ФИО, паспорт 45 18 765432, выдан ОВД"
    assert has_raw_pii(text)
    assert not looks_anonymized(text)


def test_prepare_documents_keeps_anonymized_prose() -> None:
    """Повторная маскировка портит правовые тексты — готовый текст не трогаем."""
    text = (
        "ФИО обратился в суд, ссылаясь на Федерального Закона "
        "«О защите прав потребителей» и дело № 2-7/2013."
    )
    prepared = prepare_documents([("01-иск", text)], secret="test-secret")
    assert prepared == [("01-иск", text)]


def test_prepare_documents_masks_raw_passport() -> None:
    prepared = prepare_documents(
        [("01-иск", "Истец Иванов Иван Иванович, паспорт 45 18 765432.")],
        secret="test-secret",
    )
    title, text = prepared[0]
    assert title == "01-иск"
    assert "765432" not in text
    assert "Иванов" not in text
    assert not has_raw_pii(text)


def test_stub_lines_from_generation_are_skipped() -> None:
    assert is_stub("Строка 12 для генерации.")
    assert is_stub("Строка 3 для генерации")


def test_document_title_uses_known_names() -> None:
    assert document_title("a1b2_01_claim.txt", 1) == "01-иск"
    assert document_title("a1b2_06_court_findings.txt", 6) == "06-установленные-обстоятельства"
    assert document_title("x_Расчёт процентов.docx", 7).startswith("07-расчёт")


def test_content_key_ignores_whitespace_and_case() -> None:
    left = [("01-иск", "Оплачено  150 000\nруб.")]
    right = [("01-иск", "оплачено 150 000 руб.")]
    assert content_key(left) == content_key(right)


def test_content_key_differs_for_different_documents() -> None:
    left = [("01-иск", "Оплачено 150 000 руб.")]
    right = [("01-иск", "Оплачено 250 000 руб.")]
    assert content_key(left) != content_key(right)


def test_text_is_read_from_cp1251(tmp_path: Path) -> None:
    path = tmp_path / "старое.txt"
    path.write_bytes("ИСКОВОЕ ЗАЯВЛЕНИЕ".encode("cp1251"))
    assert read_text_file(path) == "ИСКОВОЕ ЗАЯВЛЕНИЕ"
