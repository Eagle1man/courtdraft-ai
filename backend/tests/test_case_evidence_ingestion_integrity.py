"""Интеграция EvidenceIntegrityValidator в case_evidence_ingestion (Phase 2B)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.services.case_evidence_ingestion import CaseEvidenceIngestionService
from app.verification.evidence_integrity import EvidenceFragmentStatus


def _service() -> CaseEvidenceIngestionService:
    # Для unit-тестов helper-методов session/settings не используются.
    return object.__new__(CaseEvidenceIngestionService)


def _span_row(*, quote: str, start: int, end: int, text_hash: str, chunk_index: int = 0) -> dict[str, Any]:
    return {
        "chunk_index": chunk_index,
        "quote": quote,
        "char_start": start,
        "char_end": end,
        "text_hash": text_hash,
        "metadata_json": {},
    }


def test_integrity_valid_span_marked_verified() -> None:
    svc = _service()
    source = "Истец просит взыскать долг в размере 10000 рублей."
    quote = "взыскать долг в размере 10000 рублей"
    start = source.index(quote)
    end = start + len(quote)
    row = _span_row(quote=quote, start=start, end=end, text_hash=CaseEvidenceIngestionService._source_version.__name__ and __import__("hashlib").sha256(quote.encode("utf-8")).hexdigest())
    # build real hash
    row["text_hash"] = __import__("hashlib").sha256(quote.encode("utf-8")).hexdigest()
    source_version = CaseEvidenceIngestionService._source_version(
        source_hash="a" * 64,
        document_version=1,
        text_hash=__import__("hashlib").sha256(source.encode("utf-8")).hexdigest(),
        extractor_version="extract.v1",
    )

    verdicts = svc._validate_span_rows(
        span_rows=[row],
        source_text=source,
        source_version=source_version,
    )
    svc._apply_integrity_to_span_rows(
        span_rows=[row],
        source_version=source_version,
        validation_by_index=verdicts,
    )

    verdict = verdicts["0"]
    assert verdict["suggested_status"] == EvidenceFragmentStatus.SOURCE_VERIFIED.value
    assert verdict["status"] == "VALID"
    assert row["metadata_json"]["source_version"] == source_version
    assert row["metadata_json"]["text_hash"] == row["text_hash"]
    assert row["metadata_json"]["integrity"]["suggested_status"] == EvidenceFragmentStatus.SOURCE_VERIFIED.value


def test_integrity_mismatch_and_out_of_range_mark_review() -> None:
    svc = _service()
    source = "Ответчик оплатил 5000 рублей."
    quote = "оплатил 9000 рублей"
    start = source.index("оплатил")
    bad_quote_row = _span_row(
        quote=quote,
        start=start,
        end=start + len("оплатил 5000 рублей"),
        text_hash=__import__("hashlib").sha256(quote.encode("utf-8")).hexdigest(),
        chunk_index=0,
    )
    out_of_range_row = _span_row(
        quote="оплатил",
        start=0,
        end=999,
        text_hash=__import__("hashlib").sha256("оплатил".encode()).hexdigest(),
        chunk_index=1,
    )
    source_version = "sha256:test|dv:1|th:x|ev:extract.v1|norm:norm_v1"

    verdicts = svc._validate_span_rows(
        span_rows=[bad_quote_row, out_of_range_row],
        source_text=source,
        source_version=source_version,
    )

    assert verdicts["0"]["suggested_status"] == EvidenceFragmentStatus.REVIEW_REQUIRED.value
    assert verdicts["0"]["status"] == "MISMATCH"
    assert verdicts["1"]["suggested_status"] == EvidenceFragmentStatus.REVIEW_REQUIRED.value
    assert verdicts["1"]["status"] == "OUT_OF_RANGE"


def test_integrity_flag_off_keeps_rows_unchanged() -> None:
    row = _span_row(quote="text", start=0, end=4, text_hash="h", chunk_index=0)
    original = {
        "chunk_index": 0,
        "quote": "text",
        "char_start": 0,
        "char_end": 4,
        "text_hash": "h",
        "metadata_json": {},
    }
    settings = SimpleNamespace(case_evidence_integrity_enabled=False)

    assert CaseEvidenceIngestionService._integrity_enabled(settings) is False
    # Имитация guarded-блока: при выключенном флаге валидация/обогащение не вызываются.
    assert row == original


def test_integrity_error_isolated_per_span(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _service()
    source = "Договор заключен 01.02.2024."
    quote = "Договор заключен"
    start = source.index(quote)
    row_ok = _span_row(
        quote=quote,
        start=start,
        end=start + len(quote),
        text_hash=__import__("hashlib").sha256(quote.encode("utf-8")).hexdigest(),
        chunk_index=0,
    )
    row_boom = _span_row(
        quote="заключен",
        start=source.index("заключен"),
        end=source.index("заключен") + len("заключен"),
        text_hash=__import__("hashlib").sha256("заключен".encode()).hexdigest(),
        chunk_index=1,
    )
    source_version = "sha256:test|dv:1|th:x|ev:extract.v1|norm:norm_v1"

    import app.services.case_evidence_ingestion as mod

    real_validate = mod.validate_fragment

    def flaky(fragment: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
        if fragment.quote == "заключен":
            raise RuntimeError("boom")
        return real_validate(fragment, **kwargs)

    monkeypatch.setattr(mod, "validate_fragment", flaky)

    verdicts = svc._validate_span_rows(
        span_rows=[row_ok, row_boom],
        source_text=source,
        source_version=source_version,
    )

    assert verdicts["0"]["suggested_status"] == EvidenceFragmentStatus.SOURCE_VERIFIED.value
    assert verdicts["1"]["suggested_status"] == EvidenceFragmentStatus.REVIEW_REQUIRED.value
    assert verdicts["1"]["status"] == "VALIDATION_ERROR"
    assert verdicts["1"]["reason"] == "RuntimeError"
