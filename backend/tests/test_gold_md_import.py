"""Проверки разбора дела из одного Markdown-файла."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.gold_md_import import (
    clean_markdown,
    import_markdown,
    slugify,
    split_documents,
)

SAMPLE = """# Материалы дела № 2-101/2025

## Таблица контрольных цифр

| Параметр | Значение |
|---|---|
| Сумма долга | 90 000 руб. |

## ДОКУМЕНТ 1. Исковое заявление
**Дата:** 10.09.2024
**Истец:** Иванов Иван Иванович
Телефон: +7 (999) 123-45-67

## ДОКУМЕНТ 2. Расписка
Передал 100 000 руб.

## Проверка соответствия
Ответы сходятся.
"""


def test_control_sections_do_not_become_documents() -> None:
    documents, control = split_documents(SAMPLE)
    assert [number for number, _, _ in documents] == [1, 2]
    assert [title for _, title, _ in documents] == ["Исковое заявление", "Расписка"]
    joined = "\n".join(control)
    assert "контрольных цифр" in joined
    assert "Проверка соответствия" in joined


def test_markdown_markup_is_removed() -> None:
    cleaned = clean_markdown("**Дата:** 10.09.2024\n## Заголовок\n| a | b |\n|---|---|\n| 1 | 2 |")
    assert cleaned == "Дата: 10.09.2024\nЗаголовок\n| a | b |\n| 1 | 2 |"


def test_service_note_is_removed_from_document() -> None:
    """«Связь с делом: …» — пометка составителя, в тексте документа её нет."""
    cleaned = clean_markdown("Оплачено 150 000 руб.\n\nСвязь с делом: всё сходится.\n")
    assert cleaned == "Оплачено 150 000 руб.\n"


def test_slug_is_safe_for_file_name() -> None:
    assert slugify("Расчёт процентов по ст. 395 ГК РФ") == "расчет-процентов-по-ст-395-гк-рф"
    assert slugify("   ") == "документ"


def test_import_writes_documents_and_masks_pii(tmp_path: Path) -> None:
    source = tmp_path / "материалы.md"
    source.write_text(SAMPLE, encoding="utf-8")

    result = import_markdown(source, tmp_path / "source", secret="test-secret")
    assert result["case_id"] == "case-2-101-2025"
    documents = result["documents"]
    assert isinstance(documents, list)
    assert [doc["name"] for doc in documents] == ["01-исковое-заявление.txt", "02-расписка.txt"]

    first = str(documents[0]["text"])
    assert "Иванов" not in first
    assert "123-45-67" not in first
    assert "<ФИО1>" in first
    assert "**" not in first

    control = str(result["control"])
    assert "контрольных цифр" in control


def test_import_refuses_file_without_documents(tmp_path: Path) -> None:
    source = tmp_path / "пусто.md"
    source.write_text("# Дело\n\nПросто текст без разделов.", encoding="utf-8")
    with pytest.raises(ValueError, match="ДОКУМЕНТ"):
        import_markdown(source, tmp_path / "source", secret="test-secret")


def test_import_writes_files_on_disk(tmp_path: Path) -> None:
    source = tmp_path / "дело.md"
    source.write_text(SAMPLE, encoding="utf-8")

    from scripts.gold_md_import import main

    out = tmp_path / "source"
    assert main(["--source", str(source), "--out", str(out)]) == 0
    case_dir = out / "case-2-101-2025"
    assert (case_dir / "01-исковое-заявление.txt").is_file()
    assert (case_dir / "CONTROL.md").is_file()
    manifest = json.loads((case_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["docs"] == 2
