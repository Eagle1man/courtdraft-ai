"""Контракты проверки: утверждение, свидетельство, результат, статус.

Этап 2 ТЗ. Здесь только структуры и правила интерпретации — без
обращений к моделям, базе и сети. Смысл модуля: результат проверки
должен быть однозначно представим, сохраняем и сравним.

Ключевые решения:

* Статус утверждения и статус документа — разные вещи. Утверждение
  может быть `SUPPORTED` и одновременно `CONTRADICTED` другим
  документом; сводить это к одному числу нельзя (ТЗ §9.3).
* `VERIFIED_WITHIN_SCOPE` — не «документ верен», а «обязательные
  проверки выполнены, критических дефектов нет» (ТЗ §14.1).
* Отчёт, относящийся к другой версии текста, недействителен. Версии
  проекта неизменяемы, поэтому достаточно сравнить номер версии.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum

from pydantic import BaseModel, Field


class ClaimStatus(StrEnum):
    """Статус отдельной проверки утверждения (ТЗ §9.3)."""

    SUPPORTED = "SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    VERIFICATION_ERROR = "VERIFICATION_ERROR"
    HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"


class ClaimType(StrEnum):
    """Тип проверяемого утверждения. Нужен для выбора валидатора."""

    FACT = "FACT"
    AMOUNT = "AMOUNT"
    DATE = "DATE"
    LEGAL_REFERENCE = "LEGAL_REFERENCE"
    LEGAL_CONCLUSION = "LEGAL_CONCLUSION"
    PROCEDURAL = "PROCEDURAL"


class DocumentStatus(StrEnum):
    """Статус документа по результатам проверки (ТЗ §14)."""

    DRAFT = "DRAFT"
    VERIFYING = "VERIFYING"
    VERIFIED_WITHIN_SCOPE = "VERIFIED_WITHIN_SCOPE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCKED = "BLOCKED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"


class EvidenceReference(BaseModel):
    """Происхождение свидетельства (additive, proof-level anchors).

    Legacy: `document/quote/locator/exact` сохраняются. Для строгой
    claim↔evidence-span привязки используются span/manifest/page/offset/hash.
    """

    # Legacy fields (compat)
    document: str = ""
    quote: str = ""
    locator: str = ""
    exact: bool = True

    # Proof-level anchors
    source: str = ""  # case_evidence_span | document_span | document_text | ledger | fact
    span_id: str | None = None
    evidence_span_id: str | None = None
    manifest_id: str | None = None
    document_id: str | None = None
    page_number: int | None = None
    page_label: str | None = None
    #: Номер абзаца в документе (1-based). Уточняет место цитаты, но не
    #: является условием полноты провенанса: без него цитата всё равно
    #: проверяема по document_id.
    paragraph: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    text_hash: str | None = None
    #: Полный ли провенанс цитаты. Без `document_id` источник нельзя
    #: проверить, поэтому такая цитата не подтверждает утверждение.
    provenance_complete: bool = True
    match_method: str = (
        ""  # exact_value | exact_text | ledger_span | range | hash | ocr | candidate
    )
    match_score: float | None = None
    confidence: float | None = None
    metadata: dict[str, object] = Field(default_factory=dict)


class CheckResult(BaseModel):
    """Результат одной проверки одного утверждения."""

    check_id: str
    status: ClaimStatus
    validator: str
    reason: str = ""
    sources: list[str] = Field(default_factory=list)
    validator_version: str = "1"


class SupportStatus(StrEnum):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    INSUFFICIENT_CONTEXT = "insufficient_context"
    NOT_APPLICABLE = "not_applicable"


class CoverageStatus(StrEnum):
    COVERED = "covered"
    PARTIAL = "partial"
    MISSING = "missing"
    INSUFFICIENT_CONTEXT = "insufficient_context"


class BindingStatus(StrEnum):
    BOUND = "bound"
    AMBIGUOUS = "ambiguous"
    UNBOUND = "unbound"
    INSUFFICIENT_CONTEXT = "insufficient_context"


class Claim(BaseModel):
    """Проверяемое утверждение черновика (additive proof fields)."""

    claim_id: str
    text: str
    claim_type: ClaimType
    section: str = ""
    materiality: str = "MEDIUM"
    evidence: list[EvidenceReference] = Field(default_factory=list)
    support_status: ClaimStatus = ClaimStatus.INSUFFICIENT_EVIDENCE
    contradiction_status: ClaimStatus = ClaimStatus.NOT_APPLICABLE
    results: list[CheckResult] = Field(default_factory=list)
    review_required: bool = False
    review_reason: str = ""

    # Proof-level (additive)
    binding_status: BindingStatus = BindingStatus.INSUFFICIENT_CONTEXT
    support: SupportStatus = SupportStatus.INSUFFICIENT_CONTEXT
    coverage: CoverageStatus = CoverageStatus.INSUFFICIENT_CONTEXT
    reasons: list[str] = Field(default_factory=list)
    provenance: dict[str, object] = Field(default_factory=dict)
    normalized_value: dict[str, object] = Field(default_factory=dict)
    draft_locator: dict[str, object] = Field(default_factory=dict)
    proof_evidence: list[EvidenceReference] = Field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return (
            self.contradiction_status is ClaimStatus.CONTRADICTED
            or self.support_status is ClaimStatus.CONTRADICTED
            or self.support is SupportStatus.CONTRADICTED
        )


class ScopeReport(BaseModel):
    """Отчёт проверки, привязанный к конкретной версии текста."""

    draft_version: int
    text_sha256: str
    claims: list[Claim] = Field(default_factory=list)
    status: DocumentStatus = DocumentStatus.DRAFT
    claim_proofs: list[dict[str, object]] = Field(default_factory=list)
    claim_proof_summary: dict[str, object] = Field(default_factory=dict)

    @property
    def critical_claims(self) -> list[Claim]:
        return [c for c in self.claims if c.blocked]

    @property
    def review_claims(self) -> list[Claim]:
        return [c for c in self.claims if c.review_required]


def text_checksum(text: str) -> str:
    """Контрольная сумма текста версии.

    Нужна, чтобы отчёт нельзя было применить к изменённому тексту даже
    при совпадении номера версии (например, после ручной правки в базе).
    """
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def is_stale(report_version: int, current_version: int) -> bool:
    """Устарел ли отчёт: относится ли он к другой версии документа."""
    return report_version != current_version


def decide_status(
    *,
    checks_failed: bool = False,
    stale: bool = False,
    critical: int = 0,
    review: int = 0,
    verified_checks: int = 0,
) -> DocumentStatus:
    """Итоговый статус документа по прозрачным правилам (ТЗ §14.1).

    Порядок важен: технический сбой и устаревание перекрывают любые
    «успешные» показатели. Документ не может считаться проверенным,
    если обязательная проверка не выполнялась.
    """
    if checks_failed:
        return DocumentStatus.VERIFICATION_FAILED
    if stale:
        return DocumentStatus.REVIEW_REQUIRED
    if critical > 0:
        return DocumentStatus.BLOCKED
    if verified_checks <= 0:
        # Проверок не было — это не «всё хорошо», а отсутствие проверки.
        return DocumentStatus.REVIEW_REQUIRED
    if review > 0:
        return DocumentStatus.REVIEW_REQUIRED
    return DocumentStatus.VERIFIED_WITHIN_SCOPE


#: Соответствие старым статусам проверки (models.entities.VerificationStatus).
#: Нужно, чтобы существующие записи в БД читались новым кодом без миграции.
_LEGACY_MAP = {
    "PASS": DocumentStatus.VERIFIED_WITHIN_SCOPE,
    "REVIEW_REQUIRED": DocumentStatus.REVIEW_REQUIRED,
    "BLOCKED": DocumentStatus.BLOCKED,
}


def from_legacy_status(value: str) -> DocumentStatus:
    """Перевести сохранённый статус проверки в статус документа."""
    return _LEGACY_MAP.get(str(value), DocumentStatus.REVIEW_REQUIRED)


def scope_report(
    *,
    draft_version: int,
    text: str,
    claims: list[Claim],
    checks_failed: bool = False,
    stale: bool = False,
) -> ScopeReport:
    """Собрать отчёт и посчитать итоговый статус по его содержимому."""
    status = decide_status(
        checks_failed=checks_failed,
        stale=stale,
        critical=len([c for c in claims if c.blocked]),
        review=len([c for c in claims if c.review_required]),
        verified_checks=len([c for c in claims if c.results]),
    )
    return ScopeReport(
        draft_version=draft_version,
        text_sha256=text_checksum(text),
        claims=claims,
        status=status,
    )
