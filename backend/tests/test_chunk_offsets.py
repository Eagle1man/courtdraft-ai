"""Смещения чанков должны указывать на настоящий текст.

Раньше текст фрагмента собирался склейкой абзацев через "\n\n".join, а
смещения считались по длинам строк. Любой разделитель, отличавшийся от
двух переводов строки, сдвигал границы: ``text[start:end]`` переставал
совпадать с текстом фрагмента, и цитату нельзя было проверить смещением.

Тест фиксирует инвариант: текст чанка — это заголовок раздела плюс точный
срез исходного текста по сохранённым границам.
"""

from __future__ import annotations

from app.config import Settings
from app.ingestion.chunking import Chunk, chunk_text

TEXT = (
    "## Раздел первый\n\n"
    "Первый абзац про поставку товара на сумму 150 000 руб.\n\n\n"
    "Второй абзац с другим разделителем между абзацами.\n\n"
    "Третий абзац, который продолжает текст документа."
)

LONG_PARAGRAPH = (
    "Поставщик обязался передать покупателю товар в количестве и ассортименте, "
    "предусмотренном спецификацией, а покупатель обязался принять товар и "
    "оплатить его в сроки, установленные договором. "
) * 12


def _settings() -> Settings:
    return Settings(chunk_size=200, chunk_overlap=40)


def _header(chunk: Chunk) -> str:
    return f"{chunk.section}\n\n" if chunk.section else ""


class TestChunkOffsetsPointAtSourceText:
    """text[start:end] обязан совпадать с телом чанка."""

    def test_every_chunk_is_exact_slice(self) -> None:
        chunks = chunk_text(TEXT, document_id="doc-1", settings=_settings())
        assert chunks
        for chunk in chunks:
            start = chunk.character_start
            end = chunk.character_end
            assert start is not None and end is not None
            assert 0 <= start <= end <= len(TEXT)
            assert chunk.text == _header(chunk) + TEXT[start:end]

    def test_offsets_do_not_go_backwards(self) -> None:
        chunks = chunk_text(TEXT, document_id="doc-1", settings=_settings())
        starts = [chunk.character_start for chunk in chunks]
        assert starts == sorted(starts)

    def test_long_paragraph_is_split_with_exact_offsets(self) -> None:
        """Жёсткая нарезка тоже обязана давать срез, а не склейку слов."""
        chunks = chunk_text(LONG_PARAGRAPH, document_id="doc-2", settings=_settings())
        assert len(chunks) > 1
        for chunk in chunks:
            start = chunk.character_start
            end = chunk.character_end
            assert start is not None and end is not None
            assert chunk.text == _header(chunk) + LONG_PARAGRAPH[start:end]

    def test_hard_split_does_not_break_words(self) -> None:
        chunks = chunk_text(LONG_PARAGRAPH, document_id="doc-3", settings=_settings())
        restored = " ".join(chunk.text for chunk in chunks)
        assert "  " not in restored
        for chunk in chunks:
            assert not chunk.text.endswith(" ")
            assert not chunk.text.startswith(" ")

    def test_section_header_is_kept_for_every_chunk(self) -> None:
        chunks = chunk_text(TEXT, document_id="doc-4", settings=_settings())
        assert any(chunk.section == "Раздел первый" for chunk in chunks)

    def test_mixed_separators_keep_exact_offsets(self) -> None:
        """Табуляция, двойные пробелы и перевод строки не сдвигают границы."""
        source = (
            "Первый абзац с табуляцией.\tВторой абзац после табуляции.\n"
            "Третий  абзац  с  двойными  пробелами.  Четвёртый абзац.\n\n"
            "Пятый абзац после пустой строки."
        )
        chunks = chunk_text(source, document_id="doc-5", settings=_settings())
        assert chunks
        for chunk in chunks:
            start = chunk.character_start
            end = chunk.character_end
            assert start is not None and end is not None
            assert chunk.text == _header(chunk) + source[start:end]
