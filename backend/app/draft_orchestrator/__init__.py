"""Контракт данных оркестратора подготовки проекта судебного акта.

Пакет содержит только модели и валидацию (без оркестратора/генерации).
"""

from app.draft_orchestrator.models import (
    Citation,
    DocumentPlan,
    DraftResult,
    DraftSection,
    EvidenceLink,
    EvidenceMatrix,
    EvidenceRelation,
    FactClaim,
    Issue,
    IssueMatrix,
    IssueStatus,
    SectionStatus,
    validate_draft_result,
)

__all__ = [
    "Citation",
    "DocumentPlan",
    "DraftResult",
    "DraftSection",
    "EvidenceLink",
    "EvidenceMatrix",
    "EvidenceRelation",
    "FactClaim",
    "Issue",
    "IssueMatrix",
    "IssueStatus",
    "SectionStatus",
    "validate_draft_result",
]
