from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services.document_versions import (
    NORMALIZATION_VERSION,
    DocumentVersionRegistry,
    compute_source_hash,
    compute_text_hash,
)


def _dt(minute: int = 0) -> datetime:
    return datetime(2026, 12, 5, 12, minute, tzinfo=UTC)


class TestDocumentVersionRegistry:
    def test_first_version_registered(self) -> None:
        registry = DocumentVersionRegistry()
        source = b"PDF-original-bytes"
        text = "Договор аренды от 01.02.2024"

        version = registry.register(
            document_id="doc-1",
            source_hash=compute_source_hash(source),
            text=text,
            parser_version="extract.v1",
            ocr_version="",
            created_at=_dt(),
        )

        assert version.document_id == "doc-1"
        assert version.source_hash == compute_source_hash(source)
        assert version.text_hash == compute_text_hash(text)
        assert version.version == 1
        assert version.parser_version == "extract.v1"
        assert version.ocr_version == ""
        assert version.created_at == _dt()
        assert version.normalization_version == NORMALIZATION_VERSION

    def test_same_source_hash_is_idempotent(self) -> None:
        registry = DocumentVersionRegistry()
        source_hash = compute_source_hash(b"same-bytes")
        text = "Текст документа"

        first = registry.register(
            document_id="doc-1",
            source_hash=source_hash,
            text=text,
            parser_version="extract.v1",
            ocr_version="ocr.v1",
            created_at=_dt(0),
        )
        second = registry.register(
            document_id="doc-1",
            source_hash=source_hash,
            text="  Текст документа  \r\n",  # нормализация выравнивает только безопасные различия
            parser_version="extract.v1",
            ocr_version="ocr.v1",
            created_at=_dt(5),
        )

        assert second == first
        assert second.version == 1
        assert registry.latest("doc-1") == first

    def test_changed_text_creates_new_version(self) -> None:
        registry = DocumentVersionRegistry()
        source_hash = compute_source_hash(b"same-source")

        v1 = registry.register(
            document_id="doc-1",
            source_hash=source_hash,
            text="Версия текста 1",
            parser_version="extract.v1",
            ocr_version="",
        )
        v2 = registry.register(
            document_id="doc-1",
            source_hash=source_hash,
            text="Версия текста 2",
            parser_version="extract.v1",
            ocr_version="",
        )

        assert v1.version == 1
        assert v2.version == 2
        assert v2.source_hash == v1.source_hash
        assert v2.text_hash != v1.text_hash
        assert registry.latest("doc-1") == v2
        assert registry.versions("doc-1") == (v1, v2)

    def test_parser_or_ocr_version_change_creates_new_version(self) -> None:
        registry = DocumentVersionRegistry()
        source_hash = compute_source_hash(b"scan")
        text = "Распознанный текст"

        v1 = registry.register(
            document_id="doc-ocr",
            source_hash=source_hash,
            text=text,
            parser_version="extract.v1",
            ocr_version="tesseract.v5",
        )
        v2 = registry.register(
            document_id="doc-ocr",
            source_hash=source_hash,
            text=text,
            parser_version="extract.v2",
            ocr_version="tesseract.v5",
        )
        v3 = registry.register(
            document_id="doc-ocr",
            source_hash=source_hash,
            text=text,
            parser_version="extract.v2",
            ocr_version="tesseract.v6",
        )

        assert (v1.version, v2.version, v3.version) == (1, 2, 3)
        assert v1.text_hash == v2.text_hash == v3.text_hash
        assert v1.source_hash == v2.source_hash == v3.source_hash

    def test_stale_detection(self) -> None:
        registry = DocumentVersionRegistry()
        source_hash = compute_source_hash(b"source")
        v1 = registry.register(
            document_id="doc-1",
            source_hash=source_hash,
            text="Актуальный текст",
            parser_version="extract.v1",
            ocr_version="ocr.v1",
        )
        v2 = registry.register(
            document_id="doc-1",
            source_hash=source_hash,
            text="Новый текст",
            parser_version="extract.v1",
            ocr_version="ocr.v1",
        )

        # Старая запись неактуальна относительно latest реестра.
        assert registry.is_stale(v1) is True
        assert registry.is_stale(v2) is False

        # Актуальная запись становится stale при смене контекста/данных.
        assert registry.is_stale(v2, text="Другой текст") is True
        assert registry.is_stale(v2, source_hash=compute_source_hash(b"other")) is True
        assert registry.is_stale(v2, parser_version="extract.v2") is True
        assert registry.is_stale(v2, ocr_version="ocr.v2") is True
        assert registry.is_stale(v2, text="Новый текст", parser_version="extract.v1") is False

    def test_resolve_unknown_returns_none(self) -> None:
        registry = DocumentVersionRegistry()
        source_hash = compute_source_hash(b"source")
        registry.register(document_id="doc-1", source_hash=source_hash, text="text")

        assert registry.resolve("doc-1", 1) is not None
        assert registry.resolve("doc-1", 2) is None
        assert registry.resolve("missing", 1) is None
        assert registry.latest("missing") is None

    def test_source_hash_is_not_normalized_but_text_hash_is(self) -> None:
        # Источник с разными пробелами/переводами строк — это разные source bytes.
        raw_a = b"line1\r\nline2"
        raw_b = b"line1\nline2"
        assert compute_source_hash(raw_a) != compute_source_hash(raw_b)

        # Для text_hash нормализация делает эквивалентные тексты одинаковыми.
        assert compute_text_hash("line1\r\nline2  ") == compute_text_hash("line1\nline2")
        assert compute_text_hash("A\u0301") == compute_text_hash("\u00C1")

    def test_register_rejects_invalid_source_hash(self) -> None:
        registry = DocumentVersionRegistry()

        with pytest.raises(ValueError, match="source_hash"):
            registry.register(document_id="doc-1", source_hash="bad", text="text")

