"""Тесты единого аудита документа."""

from __future__ import annotations

from app.draft_orchestrator.cross_section import SectionText
from app.draft_orchestrator.document_audit import (
    DocumentAuditRequest,
    audit_document,
    format_audit,
)
from app.verification.source_integrity import SourceRef


def _clean_sections() -> list[SectionText]:
    return [
        SectionText(key="introductory", title="Вводная", text="Суд установил обстоятельства дела."),
        SectionText(key="operative", title="Резолютивная", text="Суд решил взыскать сумму."),
    ]


def test_clean_document_no_review_required() -> None:
    """Чистый документ без противоречий не требует проверки."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Суд установил обстоятельства дела. Суд решил взыскать сумму."},
        citations=[SourceRef(document="a.txt", quote="обстоятельства дела")],
        claims=[("Обстоятельства установлены", [SourceRef(document="a.txt", quote="Суд установил")])],
        expected_order=["introductory", "operative"],
    )

    report = audit_document(request)

    assert report.review_required is False
    assert report.blocking_reasons == []
    assert report.cross_section.review_required is False
    assert report.source_integrity_valid == 1
    assert report.source_integrity_checked == 1
    assert report.claims_supported == 1
    assert report.claims_checked == 1


def test_cross_section_blocking_sets_review_required_and_reason() -> None:
    """Блокирующая cross-section проблема делает аудит блокирующим."""
    request = DocumentAuditRequest(
        sections=[SectionText(key="introductory", title="Вводная", text="Текст.")],
        expected_order=["introductory", "operative"],
    )

    report = audit_document(request)

    assert report.review_required is True
    assert report.cross_section.review_required is True
    assert any("cross-section:MISSING_SECTION" in reason for reason in report.blocking_reasons)
    assert any("operative" in reason for reason in report.blocking_reasons)


def test_invalid_citation_sets_review_required() -> None:
    """Невалидная цитата приводит к review_required и причине."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "В документе есть другой текст."},
        citations=[SourceRef(document="a.txt", quote="отсутствующая цитата")],
    )

    report = audit_document(request)

    assert report.review_required is True
    assert report.source_integrity_checked == 1
    assert report.source_integrity_valid == 0
    assert any("source:QUOTE_NOT_FOUND" in reason for reason in report.blocking_reasons)


def test_no_sources_does_not_fail() -> None:
    """Отсутствие sources при отсутствии проверок не ломает аудит."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={},
        citations=[],
        claims=[],
    )

    report = audit_document(request)

    assert report.source_integrity_checked == 0
    assert report.source_integrity_valid == 0
    assert report.claims_checked == 0
    assert report.claims_supported == 0
    assert report.review_required is False


def test_claim_supported() -> None:
    """Подтверждённое утверждение учитывается как supported."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Ответчик признал долг полностью."},
        claims=[("Долг признан", [SourceRef(document="a.txt", quote="признал долг")])],
    )

    report = audit_document(request)

    assert report.claims_checked == 1
    assert report.claims_supported == 1
    assert report.claim_results[0].status.value == "SUPPORTED"
    assert report.review_required is False


def test_claim_unsupported() -> None:
    """Неподтверждённое утверждение делает аудит блокирующим."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "В тексте нет нужной цитаты."},
        claims=[("Долг признан", [SourceRef(document="a.txt", quote="признал долг")])],
    )

    report = audit_document(request)

    assert report.claims_checked == 1
    assert report.claims_supported == 0
    assert report.claim_results[0].status.value == "UNSUPPORTED"
    assert report.review_required is True
    assert any("claim:UNSUPPORTED" in reason for reason in report.blocking_reasons)


def test_claim_contradicted() -> None:
    """Противоречащее утверждение помечается как требующее проверки."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Ответчик признал долг."},
        claims=[
            (
                "Долг признан",
                [SourceRef(document="a.txt", quote="признал долг")],
                ["протокол: иная версия"],
            )
        ],
    )

    report = audit_document(request)

    assert report.claims_checked == 1
    assert report.claims_supported == 0
    assert report.claim_results[0].status.value == "CONTRADICTED"
    assert report.review_required is True
    assert any("claim:CONTRADICTED" in reason for reason in report.blocking_reasons)


def test_empty_citations_and_claims() -> None:
    """Пустые citations/claims не дают ложных проблем."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Любой текст."},
        citations=[],
        claims=[],
    )

    report = audit_document(request)

    assert report.source_results == []
    assert report.claim_results == []
    assert report.source_integrity_checked == 0
    assert report.claims_checked == 0
    assert report.review_required is False


def test_source_counters_valid_checked() -> None:
    """Счётчики источников отражают валидные и проверенные ссылки."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Суд установил факт. Суд решил."},
        citations=[
            SourceRef(document="a.txt", quote="Суд установил"),
            SourceRef(document="a.txt", quote="нет такой цитаты"),
            SourceRef(document="missing.txt", quote="Суд решил"),
        ],
    )

    report = audit_document(request)

    assert report.source_integrity_checked == 3
    assert report.source_integrity_valid == 1
    assert report.review_required is True


def test_format_audit_contains_key_strings() -> None:
    """Markdown-отчёт содержит ключевые секции и статусы."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Суд установил обстоятельства дела."},
        citations=[SourceRef(document="a.txt", quote="не найдено")],
        claims=[("Факт подтверждён", [SourceRef(document="a.txt", quote="установил")])],
        expected_order=["introductory", "operative"],
    )

    report = audit_document(request)
    text = format_audit(report)

    assert "# Аудит документа" in text
    assert "## Cross-section проблемы" in text
    assert "## Проверка источников" in text
    assert "## Проверка утверждений" in text
    assert "## Блокирующие причины" in text
    assert "QUOTE_NOT_FOUND" in text
    assert "SUPPORTED" in text
    assert "ТРЕБУЕТ ПРОВЕРКИ" in text


def test_report_serialization_model_dump() -> None:
    """Отчёт сериализуется через model_dump."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={"a.txt": "Суд установил обстоятельства дела."},
        citations=[SourceRef(document="a.txt", quote="Суд установил")],
        claims=[("Факт", [SourceRef(document="a.txt", quote="Суд установил")])],
    )

    report = audit_document(request)
    data = report.model_dump()

    assert isinstance(data, dict)
    assert data["review_required"] is False
    assert data["source_integrity_checked"] == 1
    assert data["claims_supported"] == 1
    assert data["cross_section"]["complete"] is True
    assert data["source_results"][0]["status"] == "VALID"


def test_format_audit_clean_report_contains_ok() -> None:
    """Чистый отчёт форматируется как OK без блокирующих причин."""
    report = audit_document(
        DocumentAuditRequest(
            sections=_clean_sections(),
            sources={"a.txt": "Суд установил обстоятельства дела."},
            citations=[SourceRef(document="a.txt", quote="Суд установил")],
            claims=[("Факт", [SourceRef(document="a.txt", quote="Суд установил")])],
        )
    )

    text = format_audit(report)

    assert "Статус: **OK**" in text
    assert "Блокирующих причин нет." in text
    assert "Проблем не найдено." in text


def test_missing_document_citation_is_blocking_reason() -> None:
    """Отсутствующий документ даёт человекочитаемую причину."""
    request = DocumentAuditRequest(
        sections=_clean_sections(),
        sources={},
        citations=[SourceRef(document="missing.txt", quote="любой текст")],
    )

    report = audit_document(request)

    assert report.review_required is True
    assert report.source_results[0].status.value == "DOCUMENT_NOT_FOUND"
    assert any("missing.txt" in reason for reason in report.blocking_reasons)
    assert any("source:DOCUMENT_NOT_FOUND" in reason for reason in report.blocking_reasons)
