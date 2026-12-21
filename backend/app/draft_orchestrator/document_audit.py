"""Единый аудит собранного проекта документа.

Собирает в один отчёт результаты cross-section проверки, проверки целостности
источников и проверки поддержки утверждений. Модуль только агрегирует готовые
проверки и не придумывает факты, источники или цитаты.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.draft_orchestrator.cross_section import (
    CrossSectionReport,
    SectionText,
    validate_document,
)
from app.verification.source_integrity import (
    ClaimSupportResult,
    ClaimSupportStatus,
    SourceIntegrityResult,
    SourceIntegrityStatus,
    SourceRef,
    check_claim_support,
    check_source_integrity,
)

# Поддерживаем 3-й элемент (contradicted_by) для совместимости с check_claim_support.
ClaimInput = tuple[str, list[SourceRef]] | tuple[str, list[SourceRef], list[str]]


class DocumentAuditRequest(BaseModel):
    """Входные данные для аудита собранного документа."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    sections: list[SectionText] = Field(default_factory=list)
    sources: dict[str, str] = Field(default_factory=dict)
    citations: list[SourceRef] = Field(default_factory=list)
    claims: list[ClaimInput] = Field(default_factory=list)
    expected_order: list[str] | None = None


class DocumentAuditReport(BaseModel):
    """Итоговый отчёт аудита документа."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    cross_section: CrossSectionReport
    source_results: list[SourceIntegrityResult] = Field(default_factory=list)
    claim_results: list[ClaimSupportResult] = Field(default_factory=list)
    source_integrity_valid: int = 0
    source_integrity_checked: int = 0
    claims_supported: int = 0
    claims_checked: int = 0
    review_required: bool = False
    blocking_reasons: list[str] = Field(default_factory=list)


def audit_document(request: DocumentAuditRequest) -> DocumentAuditReport:
    """Провести единый аудит документа по готовым проверкам.

    Проверка не падает на пустых списках цитат/утверждений: в этом случае
    соответствующие счётчики остаются нулевыми.
    """
    cross_section = validate_document(request.sections, expected_order=request.expected_order)

    source_results = [
        check_source_integrity(ref, request.sources) for ref in request.citations
    ]
    claim_results: list[ClaimSupportResult] = []
    for item in request.claims:
        claim = item[0]
        refs = item[1]
        contradicted_by = item[2] if len(item) > 2 else None
        claim_results.append(
            check_claim_support(claim, refs, request.sources, contradicted_by=contradicted_by)
        )

    source_integrity_checked = len(source_results)
    source_integrity_valid = sum(
        1 for result in source_results if result.status is SourceIntegrityStatus.VALID
    )
    claims_checked = len(claim_results)
    claims_supported = sum(
        1 for result in claim_results if result.status is ClaimSupportStatus.SUPPORTED
    )

    blocking_reasons: list[str] = []
    for issue in cross_section.issues:
        if issue.blocking:
            blocking_reasons.append(
                f"[cross-section:{issue.code.value}] {issue.message}"
            )

    for source_result in source_results:
        if source_result.status is not SourceIntegrityStatus.VALID:
            blocking_reasons.append(
                "[source:"
                f"{source_result.status.value}] {source_result.document or '<без имени>'}: "
                f"{source_result.reason}"
            )

    for claim_result in claim_results:
        if claim_result.status is not ClaimSupportStatus.SUPPORTED:
            claim_preview = _preview(claim_result.claim)
            blocking_reasons.append(
                f"[claim:{claim_result.status.value}] {claim_preview}: {claim_result.reason}"
            )

    has_invalid_sources = source_integrity_valid != source_integrity_checked
    has_unsupported_claims = claims_supported != claims_checked
    review_required = (
        cross_section.review_required or has_invalid_sources or has_unsupported_claims
    )

    return DocumentAuditReport(
        cross_section=cross_section,
        source_results=source_results,
        claim_results=claim_results,
        source_integrity_valid=source_integrity_valid,
        source_integrity_checked=source_integrity_checked,
        claims_supported=claims_supported,
        claims_checked=claims_checked,
        review_required=review_required,
        blocking_reasons=blocking_reasons,
    )


def format_audit(report: DocumentAuditReport) -> str:
    """Сформировать markdown-отчёт по результатам аудита."""
    lines: list[str] = ["# Аудит документа", ""]

    status = "ТРЕБУЕТ ПРОВЕРКИ" if report.review_required else "OK"
    lines.append(f"- Статус: **{status}**")
    lines.append(f"- Проверено секций: {len(report.cross_section.checked_sections)}")
    lines.append(
        "- Источники (валидные/проверенные): "
        f"{report.source_integrity_valid}/{report.source_integrity_checked}"
    )
    lines.append(
        "- Утверждения (подтверждённые/проверенные): "
        f"{report.claims_supported}/{report.claims_checked}"
    )
    lines.append("")

    lines.extend(_format_cross_section(report))
    lines.extend(_format_source_results(report))
    lines.extend(_format_claim_results(report))
    lines.extend(_format_blocking_reasons(report))

    return "\n".join(lines).rstrip() + "\n"


def _format_cross_section(report: DocumentAuditReport) -> list[str]:
    lines = ["## Cross-section проблемы", ""]
    issues = report.cross_section.issues
    if not issues:
        lines.append("Проблем не найдено.")
        lines.append("")
        return lines

    lines.append("| Код | Блокирует | Секции | Сообщение |")
    lines.append("|---|---|---|---|")
    for issue in issues:
        sections = ", ".join(issue.sections) if issue.sections else "-"
        blocking = "да" if issue.blocking else "нет"
        message = _escape_table(issue.message)
        lines.append(
            f"| {issue.code.value} | {blocking} | {_escape_table(sections)} | {message} |"
        )
    lines.append("")
    return lines


def _format_source_results(report: DocumentAuditReport) -> list[str]:
    lines = ["## Проверка источников", ""]
    if not report.source_results:
        lines.append("Цитаты для проверки не переданы.")
        lines.append("")
        return lines

    lines.append("| Статус | Документ | Причина |")
    lines.append("|---|---|---|")
    for result in report.source_results:
        document = result.document or "<без имени>"
        lines.append(
            "| "
            f"{result.status.value} | {_escape_table(document)} | {_escape_table(result.reason)} |"
        )
    lines.append("")
    return lines


def _format_claim_results(report: DocumentAuditReport) -> list[str]:
    lines = ["## Проверка утверждений", ""]
    if not report.claim_results:
        lines.append("Утверждения для проверки не переданы.")
        lines.append("")
        return lines

    lines.append("| Статус | Утверждение | Причина |")
    lines.append("|---|---|---|")
    for result in report.claim_results:
        claim_preview = _preview(result.claim)
        lines.append(
            "| "
            f"{result.status.value} | {_escape_table(claim_preview)} | "
            f"{_escape_table(result.reason)} |"
        )
    lines.append("")
    return lines


def _format_blocking_reasons(report: DocumentAuditReport) -> list[str]:
    lines = ["## Блокирующие причины", ""]
    if not report.blocking_reasons:
        lines.append("Блокирующих причин нет.")
        lines.append("")
        return lines
    for reason in report.blocking_reasons:
        lines.append(f"- {reason}")
    lines.append("")
    return lines


def _preview(text: str, limit: int = 80) -> str:
    """Сократить текст для таблицы, не добавляя фактов."""
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 1].rstrip() + "…"


def _escape_table(value: str) -> str:
    """Экранировать символы, ломающие markdown-таблицу."""
    return value.replace("|", "\\|").replace("\n", " ")
