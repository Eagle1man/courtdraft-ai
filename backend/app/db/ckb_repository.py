"""Repository API для CKB storage/domain слоя.

Только DB-операции. Без LLM/RAG/API/wiring. Транзакции управляются вызывающим
через session_scope(); методы используют flush() как существующие репозитории.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ckb import (
    CkbAssertion,
    CkbAssertionEvidenceLink,
    CkbBuildRun,
    CkbCanonicalText,
    CkbContradiction,
    CkbDocumentVersion,
    CkbEntity,
    CkbEntityMention,
    CkbEvent,
    CkbEventIdentityDecision,
    CkbEventMention,
    CkbLegacyMapping,
    CkbPublicationPointer,
    CkbPublicationStatus,
    CkbQuestion,
    CkbSourceSpan,
    CkbWikiVersion,
)


class CkbCaseScopeError(ValueError):
    """Попытка связать CKB-объекты разных дел."""


class CkbNotFoundError(LookupError):
    """Объект CKB не найден в пределах дела."""


@dataclass(frozen=True, slots=True)
class CkbPublishCandidateResult:
    wiki_version: CkbWikiVersion
    pointer: CkbPublicationPointer


_ModelT = TypeVar("_ModelT")


class CkbRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- helpers ---

    async def _get_case_scoped(
        self, model: type[_ModelT], object_id: uuid.UUID, case_id: uuid.UUID
    ) -> _ModelT:
        stmt = select(model).where(model.id == object_id, model.case_id == case_id)  # type: ignore[attr-defined]
        obj = (await self._session.execute(stmt)).scalar_one_or_none()
        if obj is None:
            raise CkbNotFoundError(f"{model.__name__} {object_id} not found in case {case_id}")
        return obj

    async def _require_same_case(
        self, model: type[Any], object_id: uuid.UUID | None, case_id: uuid.UUID, *, field: str
    ) -> None:
        if object_id is None:
            return
        stmt = select(model.id).where(model.id == object_id, model.case_id == case_id)
        found = (await self._session.execute(stmt)).scalar_one_or_none()
        if found is None:
            raise CkbCaseScopeError(f"{field}={object_id} does not belong to case {case_id}")

    # --- document versions / canonical texts (P0-A) ---

    async def create_document_version(self, **values: Any) -> CkbDocumentVersion:
        row = CkbDocumentVersion(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_document_version(
        self, case_id: uuid.UUID, version_id: uuid.UUID
    ) -> CkbDocumentVersion | None:
        stmt = select(CkbDocumentVersion).where(
            CkbDocumentVersion.id == version_id, CkbDocumentVersion.case_id == case_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_document_versions(
        self, case_id: uuid.UUID, *, document_id: uuid.UUID | None = None
    ) -> list[CkbDocumentVersion]:
        stmt = select(CkbDocumentVersion).where(CkbDocumentVersion.case_id == case_id)
        if document_id is not None:
            stmt = stmt.where(CkbDocumentVersion.document_id == document_id)
        stmt = stmt.order_by(
            CkbDocumentVersion.ingested_at.desc(), CkbDocumentVersion.created_at.desc()
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def upsert_canonical_text(self, **values: Any) -> CkbCanonicalText:
        case_id = values["case_id"]
        document_version_id = values["document_version_id"]
        await self._require_same_case(
            CkbDocumentVersion, document_version_id, case_id, field="document_version_id"
        )
        stmt = select(CkbCanonicalText).where(
            CkbCanonicalText.case_id == case_id,
            CkbCanonicalText.document_version_id == document_version_id,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            row = CkbCanonicalText(**values)
            self._session.add(row)
            await self._session.flush()
            return row
        for key, value in values.items():
            setattr(existing, key, value)
        await self._session.flush()
        return existing

    async def get_canonical_text_by_document_version(
        self, case_id: uuid.UUID, document_version_id: uuid.UUID
    ) -> CkbCanonicalText | None:
        stmt = select(CkbCanonicalText).where(
            CkbCanonicalText.case_id == case_id,
            CkbCanonicalText.document_version_id == document_version_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    # --- source spans ---

    async def create_source_span(self, **values: Any) -> CkbSourceSpan:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbDocumentVersion,
            values.get("document_version_id"),
            case_id,
            field="document_version_id",
        )
        row = CkbSourceSpan(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_source_span(
        self, case_id: uuid.UUID, source_span_id: uuid.UUID
    ) -> CkbSourceSpan | None:
        stmt = select(CkbSourceSpan).where(
            CkbSourceSpan.id == source_span_id, CkbSourceSpan.case_id == case_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_source_spans(
        self,
        case_id: uuid.UUID,
        *,
        document_version_id: uuid.UUID | None = None,
        validation_status: str | None = None,
    ) -> list[CkbSourceSpan]:
        stmt = select(CkbSourceSpan).where(CkbSourceSpan.case_id == case_id)
        if document_version_id is not None:
            stmt = stmt.where(CkbSourceSpan.document_version_id == document_version_id)
        if validation_status is not None:
            stmt = stmt.where(CkbSourceSpan.validation_status == validation_status)
        stmt = stmt.order_by(
            CkbSourceSpan.document_id,
            CkbSourceSpan.page_no,
            CkbSourceSpan.char_start,
            CkbSourceSpan.created_at,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    # --- build runs ---

    async def create_build_run(self, **values: Any) -> CkbBuildRun:
        row = CkbBuildRun(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_build_run(self, case_id: uuid.UUID, build_id: uuid.UUID) -> CkbBuildRun | None:
        stmt = select(CkbBuildRun).where(CkbBuildRun.id == build_id, CkbBuildRun.case_id == case_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def transition_build_run_status(
        self,
        case_id: uuid.UUID,
        build_id: uuid.UUID,
        *,
        status: str,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        error_json: dict[str, Any] | None = None,
        counters_json: dict[str, Any] | None = None,
    ) -> CkbBuildRun:
        run = await self._get_case_scoped(CkbBuildRun, build_id, case_id)
        run.status = status
        if started_at is not None:
            run.started_at = started_at
        if finished_at is not None:
            run.finished_at = finished_at
        if error_json is not None:
            run.error_json = error_json
        if counters_json is not None:
            run.counters_json = counters_json
        await self._session.flush()
        return run

    async def list_build_runs(self, case_id: uuid.UUID) -> list[CkbBuildRun]:
        stmt = (
            select(CkbBuildRun)
            .where(CkbBuildRun.case_id == case_id)
            .order_by(CkbBuildRun.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    # --- wiki versions / publication ---

    async def create_wiki_version(self, **values: Any) -> CkbWikiVersion:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbBuildRun, values.get("wiki_build_id"), case_id, field="wiki_build_id"
        )
        row = CkbWikiVersion(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_wiki_version(
        self, case_id: uuid.UUID, wiki_version_id: uuid.UUID
    ) -> CkbWikiVersion | None:
        stmt = select(CkbWikiVersion).where(
            CkbWikiVersion.id == wiki_version_id, CkbWikiVersion.case_id == case_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_wiki_versions(self, case_id: uuid.UUID) -> list[CkbWikiVersion]:
        stmt = (
            select(CkbWikiVersion)
            .where(CkbWikiVersion.case_id == case_id)
            .order_by(CkbWikiVersion.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_current_published_wiki_version(self, case_id: uuid.UUID) -> CkbWikiVersion | None:
        stmt = select(CkbWikiVersion).where(
            CkbWikiVersion.case_id == case_id,
            CkbWikiVersion.is_current.is_(True),
            CkbWikiVersion.publication_status == CkbPublicationStatus.PUBLISHED.value,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def publish_wiki_version_candidate(
        self,
        case_id: uuid.UUID,
        wiki_version_id: uuid.UUID,
        *,
        published_at: datetime | None = None,
        publish_idempotency_key: str | None = None,
    ) -> CkbPublishCandidateResult:
        """Mark a staged/validated version as current published (DB-side pointer/state).

        Atomicity across FS+DB is owned by publisher service (SUBAGENT 9). This method
        enforces DB invariants: case scope, single current published per case, pointer update.
        """
        version = await self._get_case_scoped(CkbWikiVersion, wiki_version_id, case_id)
        now = published_at or datetime.now(UTC)

        await self._session.execute(
            update(CkbWikiVersion)
            .where(
                CkbWikiVersion.case_id == case_id,
                CkbWikiVersion.is_current.is_(True),
                CkbWikiVersion.id != wiki_version_id,
            )
            .values(is_current=False, publication_status=CkbPublicationStatus.SUPERSEDED.value)
        )

        version.is_current = True
        version.publication_status = CkbPublicationStatus.PUBLISHED.value
        version.published_at = now

        stmt = select(CkbPublicationPointer).where(CkbPublicationPointer.case_id == case_id)
        pointer = (await self._session.execute(stmt)).scalar_one_or_none()
        if pointer is None:
            pointer = CkbPublicationPointer(case_id=case_id)
            self._session.add(pointer)
        pointer.current_wiki_version_id = version.id
        pointer.publish_idempotency_key = publish_idempotency_key
        pointer.last_publish_status = CkbPublicationStatus.PUBLISHED.value
        pointer.last_error_json = None
        pointer.publish_lock_token = None
        pointer.publish_lock_acquired_at = None

        await self._session.flush()
        return CkbPublishCandidateResult(wiki_version=version, pointer=pointer)

    # --- entities / mentions ---

    async def create_entity(self, **values: Any) -> CkbEntity:
        row = CkbEntity(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_entities(
        self, case_id: uuid.UUID, *, entity_type: str | None = None
    ) -> list[CkbEntity]:
        stmt = select(CkbEntity).where(CkbEntity.case_id == case_id)
        if entity_type is not None:
            stmt = stmt.where(CkbEntity.entity_type == entity_type)
        stmt = stmt.order_by(CkbEntity.canonical_name, CkbEntity.created_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def create_entity_mention(self, **values: Any) -> CkbEntityMention:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbEntity, values.get("entity_id"), case_id, field="entity_id"
        )
        await self._require_same_case(
            CkbSourceSpan, values.get("source_span_id"), case_id, field="source_span_id"
        )
        row = CkbEntityMention(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    # --- assertions ---

    async def create_assertion(self, **values: Any) -> CkbAssertion:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbEntity, values.get("subject_entity_id"), case_id, field="subject_entity_id"
        )
        await self._require_same_case(
            CkbEntity, values.get("object_entity_id"), case_id, field="object_entity_id"
        )
        await self._require_same_case(CkbEvent, values.get("event_id"), case_id, field="event_id")
        await self._require_same_case(
            CkbAssertion,
            values.get("supersedes_assertion_id"),
            case_id,
            field="supersedes_assertion_id",
        )
        row = CkbAssertion(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_assertion(
        self, case_id: uuid.UUID, assertion_id: uuid.UUID
    ) -> CkbAssertion | None:
        stmt = select(CkbAssertion).where(
            CkbAssertion.id == assertion_id, CkbAssertion.case_id == case_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_assertions(
        self, case_id: uuid.UUID, *, review_status: str | None = None
    ) -> list[CkbAssertion]:
        stmt = select(CkbAssertion).where(CkbAssertion.case_id == case_id)
        if review_status is not None:
            stmt = stmt.where(CkbAssertion.review_status == review_status)
        stmt = stmt.order_by(CkbAssertion.created_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def mark_assertion_superseded(
        self,
        case_id: uuid.UUID,
        *,
        old_assertion_id: uuid.UUID,
        new_assertion_id: uuid.UUID,
    ) -> tuple[CkbAssertion, CkbAssertion]:
        old = await self._get_case_scoped(CkbAssertion, old_assertion_id, case_id)
        new = await self._get_case_scoped(CkbAssertion, new_assertion_id, case_id)
        old.review_status = "superseded"
        old.superseded_by_assertion_id = new.id
        if new.supersedes_assertion_id is None:
            new.supersedes_assertion_id = old.id
        await self._session.flush()
        return old, new

    async def add_assertion_evidence_link(self, **values: Any) -> CkbAssertionEvidenceLink:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbAssertion, values.get("assertion_id"), case_id, field="assertion_id"
        )
        await self._require_same_case(
            CkbSourceSpan, values.get("source_span_id"), case_id, field="source_span_id"
        )
        row = CkbAssertionEvidenceLink(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_assertion_evidence_links(
        self, case_id: uuid.UUID, assertion_id: uuid.UUID
    ) -> list[CkbAssertionEvidenceLink]:
        await self._require_same_case(CkbAssertion, assertion_id, case_id, field="assertion_id")
        stmt = (
            select(CkbAssertionEvidenceLink)
            .where(
                CkbAssertionEvidenceLink.case_id == case_id,
                CkbAssertionEvidenceLink.assertion_id == assertion_id,
            )
            .order_by(CkbAssertionEvidenceLink.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    # --- events / mentions / identity decisions ---

    async def create_event(self, **values: Any) -> CkbEvent:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbEvent, values.get("merged_into_event_id"), case_id, field="merged_into_event_id"
        )
        await self._require_same_case(
            CkbEvent, values.get("supersedes_event_id"), case_id, field="supersedes_event_id"
        )
        row = CkbEvent(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_events(self, case_id: uuid.UUID) -> list[CkbEvent]:
        stmt = (
            select(CkbEvent).where(CkbEvent.case_id == case_id).order_by(CkbEvent.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def create_event_mention(self, **values: Any) -> CkbEventMention:
        case_id = values["case_id"]
        await self._require_same_case(CkbEvent, values.get("event_id"), case_id, field="event_id")
        await self._require_same_case(
            CkbAssertion, values.get("assertion_id"), case_id, field="assertion_id"
        )
        await self._require_same_case(
            CkbSourceSpan, values.get("source_span_id"), case_id, field="source_span_id"
        )
        row = CkbEventMention(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_event_mentions(
        self, case_id: uuid.UUID, *, event_id: uuid.UUID | None = None
    ) -> list[CkbEventMention]:
        stmt = select(CkbEventMention).where(CkbEventMention.case_id == case_id)
        if event_id is not None:
            stmt = stmt.where(CkbEventMention.event_id == event_id)
        stmt = stmt.order_by(CkbEventMention.created_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def add_event_identity_decision(self, **values: Any) -> CkbEventIdentityDecision:
        case_id = values["case_id"]
        for field in ("left_event_mention_id", "right_event_mention_id"):
            await self._require_same_case(CkbEventMention, values.get(field), case_id, field=field)
        for field in ("left_event_id", "right_event_id"):
            await self._require_same_case(CkbEvent, values.get(field), case_id, field=field)
        row = CkbEventIdentityDecision(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_event_identity_decisions(
        self, case_id: uuid.UUID
    ) -> list[CkbEventIdentityDecision]:
        stmt = (
            select(CkbEventIdentityDecision)
            .where(CkbEventIdentityDecision.case_id == case_id)
            .order_by(CkbEventIdentityDecision.decided_at, CkbEventIdentityDecision.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    # --- contradictions / questions ---

    async def create_contradiction(self, **values: Any) -> CkbContradiction:
        case_id = values["case_id"]
        for field, model in (
            ("left_assertion_id", CkbAssertion),
            ("right_assertion_id", CkbAssertion),
            ("left_event_id", CkbEvent),
            ("right_event_id", CkbEvent),
        ):
            await self._require_same_case(model, values.get(field), case_id, field=field)
        row = CkbContradiction(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_contradictions(
        self, case_id: uuid.UUID, *, status: str | None = None
    ) -> list[CkbContradiction]:
        stmt = select(CkbContradiction).where(CkbContradiction.case_id == case_id)
        if status is not None:
            stmt = stmt.where(CkbContradiction.status == status)
        stmt = stmt.order_by(CkbContradiction.created_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def create_question(self, **values: Any) -> CkbQuestion:
        case_id = values["case_id"]
        await self._require_same_case(
            CkbBuildRun, values.get("build_id"), case_id, field="build_id"
        )
        row = CkbQuestion(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_questions(
        self, case_id: uuid.UUID, *, status: str | None = None
    ) -> list[CkbQuestion]:
        stmt = select(CkbQuestion).where(CkbQuestion.case_id == case_id)
        if status is not None:
            stmt = stmt.where(CkbQuestion.status == status)
        stmt = stmt.order_by(CkbQuestion.created_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())

    # --- legacy mapping (P0-C) ---

    async def create_legacy_mapping(self, **values: Any) -> CkbLegacyMapping:
        row = CkbLegacyMapping(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_legacy_mappings(
        self,
        case_id: uuid.UUID,
        *,
        legacy_table: str | None = None,
        ckb_table: str | None = None,
    ) -> list[CkbLegacyMapping]:
        stmt = select(CkbLegacyMapping).where(CkbLegacyMapping.case_id == case_id)
        if legacy_table is not None:
            stmt = stmt.where(CkbLegacyMapping.legacy_table == legacy_table)
        if ckb_table is not None:
            stmt = stmt.where(CkbLegacyMapping.ckb_table == ckb_table)
        stmt = stmt.order_by(CkbLegacyMapping.created_at)
        return list((await self._session.execute(stmt)).scalars().all())
