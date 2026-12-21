"""Pydantic-схемы API для Case Knowledge Base (CKB).

Контракт: docs/design/CKB_API_CONTRACT.md (design-only, GATE 2).
Схемы не монтируются в router/main и не импортируют runtime-сервисы.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Enums (compatible with app.models.ckb DB enums; no ACTIVE mode)
# ---------------------------------------------------------------------------


class CkbMode(StrEnum):
    """Режимы CKB. ACTIVE намеренно отсутствует (D-002/P0-F)."""

    off = "off"
    build_only = "build_only"
    shadow = "shadow"
    manual_preview = "manual_preview"


class CkbBuildMode(StrEnum):
    """Тип запуска сборки (запрос)."""

    full = "full"
    incremental = "incremental"


class CkbBuildStatus(StrEnum):
    """Статус build-run. Значения совместимы с DB enum CkbBuildStatus."""

    QUEUED = "queued"
    RUNNING = "running"
    VALIDATING = "validating"
    PUBLISHED = "published"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"
    PARTIAL = "partial"


class CkbPublicationStatus(StrEnum):
    """Статус публикации snapshot. Значения совместимы с DB enum."""

    none = "none"
    staged = "staged"
    validated = "validated"
    published = "published"
    rolled_back = "rolled_back"
    superseded = "superseded"


class CkbErrorCode(StrEnum):
    """Машинно-читаемые коды ошибок CKB API."""

    CKB_DISABLED = "CKB_DISABLED"
    CKB_MODE_FORBIDDEN = "CKB_MODE_FORBIDDEN"
    CASE_NOT_FOUND = "CASE_NOT_FOUND"
    CASE_ACCESS_DENIED = "CASE_ACCESS_DENIED"
    BUILD_NOT_FOUND = "BUILD_NOT_FOUND"
    BUILD_CONFLICT = "BUILD_CONFLICT"
    SNAPSHOT_NOT_PUBLISHED = "SNAPSHOT_NOT_PUBLISHED"
    SNAPSHOT_STALE = "SNAPSHOT_STALE"
    INVALID_REQUEST = "INVALID_REQUEST"
    PROVENANCE_INTEGRITY_ERROR = "PROVENANCE_INTEGRITY_ERROR"
    PUBLISH_ATOMICITY_ERROR = "PUBLISH_ATOMICITY_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class CkbAnchorValidationStatus(StrEnum):
    verified = "verified"
    ambiguous = "ambiguous"
    invalid = "invalid"
    stale = "stale"
    unverified = "unverified"


class CkbRecordType(StrEnum):
    assertion = "assertion"
    event = "event"
    entity = "entity"
    document_chunk = "document_chunk"
    wiki_page = "wiki_page"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

_MAX_ERROR_MESSAGE_LEN = 500
_MAX_ERROR_DETAIL_KEY_LEN = 64
_MAX_ERROR_DETAIL_STR_LEN = 200
_MAX_ERROR_DETAILS = 20


class CkbErrorOut(BaseModel):
    """Безопасная ошибка CKB: без stacktrace, PII и сырого текста документов."""

    model_config = ConfigDict(extra="forbid")

    code: CkbErrorCode
    message: str = Field(min_length=1, max_length=_MAX_ERROR_MESSAGE_LEN)
    case_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    snapshot_id: uuid.UUID | None = None
    details: dict[str, str | int | bool | None] = Field(default_factory=dict)

    @field_validator("details")
    @classmethod
    def _validate_details(
        cls, value: dict[str, str | int | bool | None]
    ) -> dict[str, str | int | bool | None]:
        if len(value) > _MAX_ERROR_DETAILS:
            raise ValueError("details содержит слишком много полей")
        cleaned: dict[str, str | int | bool | None] = {}
        for key, item in value.items():
            if len(key) > _MAX_ERROR_DETAIL_KEY_LEN:
                raise ValueError("ключ details слишком длинный")
            if isinstance(item, str) and len(item) > _MAX_ERROR_DETAIL_STR_LEN:
                raise ValueError("значение details слишком длинное")
            cleaned[key] = item
        return cleaned


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


class CkbBuildRequest(BaseModel):
    """Запрос на запуск CKB build (case_id берётся из path)."""

    model_config = ConfigDict(extra="forbid")

    mode: CkbBuildMode = CkbBuildMode.incremental
    force: bool = False
    publish: bool = False
    source_document_ids: list[uuid.UUID] | None = None
    max_documents: int | None = Field(default=None, ge=1, le=500)
    dry_run: bool = False
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("source_document_ids")
    @classmethod
    def _validate_source_document_ids(
        cls, value: list[uuid.UUID] | None
    ) -> list[uuid.UUID] | None:
        if value is None:
            return None
        if len(value) > 500:
            raise ValueError("source_document_ids слишком большой")
        if len(set(value)) != len(value):
            raise ValueError("source_document_ids содержит дубликаты")
        return value


class CkbBuildAcceptedOut(BaseModel):
    """Ответ 202 при принятии build-задачи."""

    model_config = ConfigDict(extra="forbid")

    job_id: uuid.UUID
    case_id: uuid.UUID
    kind: Literal["ckb_build"] = "ckb_build"
    status: CkbBuildStatus = CkbBuildStatus.QUEUED
    mode: CkbBuildMode
    requested_by: str | None = Field(default=None, max_length=200)
    created_at: datetime
    queue_position: int | None = Field(default=None, ge=0)
    eta_seconds: int | None = Field(default=None, ge=0)
    poll_url: str = Field(min_length=1, max_length=500)


class CkbBuildStatsOut(BaseModel):
    """Счётчики прогона build (без текста документов)."""

    model_config = ConfigDict(extra="forbid")

    documents_seen: int = Field(default=0, ge=0)
    documents_indexed: int = Field(default=0, ge=0)
    chunks_indexed: int = Field(default=0, ge=0)
    assertions_extracted: int = Field(default=0, ge=0)
    events_extracted: int = Field(default=0, ge=0)
    contradictions_found: int = Field(default=0, ge=0)
    open_questions: int = Field(default=0, ge=0)
    publish_blockers: int = Field(default=0, ge=0)
    duration_ms: int | None = Field(default=None, ge=0)


class CkbBuildStatusOut(BaseModel):
    """Статус CKB build job (polling)."""

    model_config = ConfigDict(extra="forbid")

    job_id: uuid.UUID
    case_id: uuid.UUID
    kind: Literal["ckb_build"] = "ckb_build"
    status: CkbBuildStatus
    stage: str = Field(default="", max_length=100)
    progress: int = Field(default=0, ge=0, le=100)
    error: CkbErrorOut | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    queue_position: int | None = Field(default=None, ge=0)
    eta_seconds: int | None = Field(default=None, ge=0)
    requested_mode: CkbBuildMode
    effective_mode: CkbMode
    snapshot_id: uuid.UUID | None = None
    publication_status: CkbPublicationStatus = CkbPublicationStatus.none
    input_snapshot_hash: str | None = Field(default=None, max_length=200)
    stats: CkbBuildStatsOut = Field(default_factory=CkbBuildStatsOut)

    @model_validator(mode="after")
    def _validate_error_case_scope(self) -> CkbBuildStatusOut:
        if self.error is not None and self.error.case_id not in (None, self.case_id):
            raise ValueError("error.case_id не совпадает с case_id ответа")
        if self.error is not None and self.error.job_id not in (None, self.job_id):
            raise ValueError("error.job_id не совпадает с job_id ответа")
        return self


class CkbCaseStatusOut(BaseModel):
    """Текущее состояние CKB для дела."""

    model_config = ConfigDict(extra="forbid")

    case_id: uuid.UUID
    feature_enabled: bool
    mode: CkbMode
    latest_job: CkbBuildStatusOut | None = None
    current_snapshot_id: uuid.UUID | None = None
    current_snapshot_status: CkbPublicationStatus = CkbPublicationStatus.none
    current_snapshot_published_at: datetime | None = None
    current_wiki_version_id: uuid.UUID | None = None
    documents_indexed: int = Field(default=0, ge=0)
    chunks_indexed: int = Field(default=0, ge=0)
    last_error: CkbErrorOut | None = None
    stale: bool = False

    @model_validator(mode="after")
    def _validate_case_scope(self) -> CkbCaseStatusOut:
        if self.latest_job is not None and self.latest_job.case_id != self.case_id:
            raise ValueError("latest_job.case_id не совпадает с case_id")
        if self.last_error is not None and self.last_error.case_id not in (None, self.case_id):
            raise ValueError("last_error.case_id не совпадает с case_id")
        return self


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------


class CkbQueryRequest(BaseModel):
    """Read-only запрос к опубликованному CKB snapshot."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=10, ge=1, le=50)
    snapshot_id: uuid.UUID | None = None
    include_quotes: bool = True
    include_debug_scores: bool = False

    @field_validator("query")
    @classmethod
    def _validate_query(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("query не может быть пустым")
        return stripped


class CkbSourceRefOut(BaseModel):
    """Ссылка на проверяемый источник (provenance anchor)."""

    model_config = ConfigDict(extra="forbid")

    case_id: uuid.UUID
    snapshot_id: uuid.UUID
    wiki_version_id: uuid.UUID | None = None
    document_id: uuid.UUID
    document_version_id: uuid.UUID | None = None
    source_span_id: uuid.UUID | None = None
    page_no: int | None = Field(default=None, ge=0)
    paragraph_no: int | None = Field(default=None, ge=0)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    anchor_validation_status: CkbAnchorValidationStatus | None = None

    @model_validator(mode="after")
    def _validate_span(self) -> CkbSourceRefOut:
        if (
            self.char_start is not None
            and self.char_end is not None
            and self.char_end < self.char_start
        ):
            raise ValueError("char_end не может быть меньше char_start")
        return self


class CkbCitationOut(BaseModel):
    """Цитата с проверяемым anchor; quote ограничен по длине."""

    model_config = ConfigDict(extra="forbid")

    citation_id: str = Field(min_length=1, max_length=100)
    source: CkbSourceRefOut
    quote: str | None = Field(default=None, max_length=1000)
    quote_sha256: str | None = Field(default=None, max_length=128)


class CkbQueryItemOut(BaseModel):
    """Один результат query (bounded excerpt, не весь документ)."""

    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=1, le=1000)
    score: float | None = None
    record_type: CkbRecordType
    record_id: uuid.UUID | str = Field(max_length=100)
    title: str | None = Field(default=None, max_length=500)
    text: str = Field(default="", max_length=4000)
    citations: list[CkbCitationOut] = Field(default_factory=list)
    verification_status: str | None = Field(default=None, max_length=50)
    review_status: str | None = Field(default=None, max_length=50)
    truth_status: Literal["UNDETERMINED"] | None = None

    @field_validator("citations")
    @classmethod
    def _validate_citations(cls, value: list[CkbCitationOut]) -> list[CkbCitationOut]:
        if len(value) > 20:
            raise ValueError("слишком много citations в одном item")
        return value


class CkbQueryResponseOut(BaseModel):
    """Ответ read-only query по опубликованному snapshot."""

    model_config = ConfigDict(extra="forbid")

    case_id: uuid.UUID
    query_id: uuid.UUID
    snapshot_id: uuid.UUID
    wiki_version_id: uuid.UUID | None = None
    mode: CkbMode
    items: list[CkbQueryItemOut] = Field(default_factory=list)
    degraded: bool = False
    warnings: list[str] = Field(default_factory=list)

    @field_validator("warnings")
    @classmethod
    def _validate_warnings(cls, value: list[str]) -> list[str]:
        if len(value) > 50:
            raise ValueError("слишком много warnings")
        for item in value:
            if len(item) > 300:
                raise ValueError("warning слишком длинный")
        return value

    @field_validator("items")
    @classmethod
    def _validate_items(cls, value: list[CkbQueryItemOut]) -> list[CkbQueryItemOut]:
        if len(value) > 100:
            raise ValueError("слишком много items")
        return value

    @model_validator(mode="after")
    def _validate_item_case_scope(self) -> CkbQueryResponseOut:
        for item in self.items:
            for citation in item.citations:
                if citation.source.case_id != self.case_id:
                    raise ValueError("citation.source.case_id не совпадает с case_id ответа")
                if citation.source.snapshot_id != self.snapshot_id:
                    raise ValueError(
                        "citation.source.snapshot_id не совпадает с snapshot_id ответа"
                    )
        return self


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


class CkbPreviewPageOut(BaseModel):
    """Метаданные страницы preview (без raw markdown текста документа)."""

    model_config = ConfigDict(extra="forbid")

    page_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    path: str = Field(min_length=1, max_length=500)
    checksum_sha256: str | None = Field(default=None, max_length=128)

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        if normalized.startswith("/") or normalized.startswith("../") or "/../" in normalized:
            raise ValueError("path должен быть относительным безопасным путём")
        if "/.staging/" in f"/{normalized}" or normalized.startswith(".staging/"):
            raise ValueError("staging path запрещён в preview")
        return value


class CkbPreviewOut(BaseModel):
    """Read-only preview опубликованного snapshot."""

    model_config = ConfigDict(extra="forbid")

    case_id: uuid.UUID
    snapshot_id: uuid.UUID
    wiki_version_id: uuid.UUID | None = None
    publication_status: CkbPublicationStatus
    pages: list[CkbPreviewPageOut] = Field(default_factory=list)
    rendered_at: datetime | None = None

    @field_validator("pages")
    @classmethod
    def _validate_pages(cls, value: list[CkbPreviewPageOut]) -> list[CkbPreviewPageOut]:
        if len(value) > 500:
            raise ValueError("слишком много страниц preview")
        return value


# ---------------------------------------------------------------------------
# EvidencePack candidate (shadow-only)
# ---------------------------------------------------------------------------


class CkbEvidenceCandidateItemOut(BaseModel):
    """Кандидат evidence item из CKB (без production substitution)."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(min_length=1, max_length=100)
    fact_text: str = Field(min_length=1, max_length=4000)
    source: CkbSourceRefOut
    citations: list[CkbCitationOut] = Field(default_factory=list)
    verification_status: str | None = Field(default=None, max_length=50)
    review_status: str | None = Field(default=None, max_length=50)
    truth_status: Literal["UNDETERMINED"] | None = None
    mapping_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("citations")
    @classmethod
    def _validate_citations(cls, value: list[CkbCitationOut]) -> list[CkbCitationOut]:
        if len(value) > 20:
            raise ValueError("слишком много citations в candidate item")
        return value


class CkbEvidencePackCandidateOut(BaseModel):
    """Shadow-only кандидат EvidencePack/context; не для production."""

    model_config = ConfigDict(extra="forbid")

    case_id: uuid.UUID
    snapshot_id: uuid.UUID
    wiki_version_id: uuid.UUID | None = None
    adapter: Literal["ckb_shadow_v1"] = "ckb_shadow_v1"
    source: Literal["ckb_shadow"] = "ckb_shadow"
    production_eligible: Literal[False] = False
    generated_at: datetime
    candidate_evidence_pack: dict[str, Any] = Field(default_factory=dict)
    candidate_context: dict[str, Any] = Field(default_factory=dict)
    diagnostics: dict[str, int | str | bool | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_scope(self) -> CkbEvidencePackCandidateOut:
        # Контракт: только shadow, только non-production.
        if self.source != "ckb_shadow" or self.production_eligible is not False:
            raise ValueError("candidate EvidencePack должен быть shadow-only и non-production")
        return self


# ---------------------------------------------------------------------------
# Convenience aliases requested by task name
# ---------------------------------------------------------------------------

BuildRequest = CkbBuildRequest
BuildStatus = CkbBuildStatus
QueryRequest = CkbQueryRequest
QueryResponse = CkbQueryResponseOut
PreviewResponse = CkbPreviewOut
EvidencePackCandidate = CkbEvidencePackCandidateOut

__all__ = [
    "BuildRequest",
    "BuildStatus",
    "CkbAnchorValidationStatus",
    "CkbBuildAcceptedOut",
    "CkbBuildMode",
    "CkbBuildRequest",
    "CkbBuildStatsOut",
    "CkbBuildStatus",
    "CkbBuildStatusOut",
    "CkbCaseStatusOut",
    "CkbCitationOut",
    "CkbErrorCode",
    "CkbErrorOut",
    "CkbEvidenceCandidateItemOut",
    "CkbEvidencePackCandidateOut",
    "CkbMode",
    "CkbPreviewOut",
    "CkbPreviewPageOut",
    "CkbPublicationStatus",
    "CkbQueryItemOut",
    "CkbQueryRequest",
    "CkbQueryResponseOut",
    "CkbRecordType",
    "CkbSourceRefOut",
    "EvidencePackCandidate",
    "PreviewResponse",
    "QueryRequest",
    "QueryResponse",
]
