"""Репозитории для Case Evidence ingestion (этап 1.1, аддитивно)."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import (
    CaseAmountEvidenceLink,
    CaseAmountItem,
    CaseEvent,
    CaseEventIdentityDecision,
    CaseEventMention,
    CaseEventMergeLog,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
    DocumentIngestionJob,
    DocumentManifest,
    DocumentPage,
    DocumentProcessingStep,
    DocumentSpan,
    EventTypeProfile,
    IngestionJobStatus,
    LegalAct,
    LegalEdition,
    LegalProvision,
    LegalSourceSnapshot,
)


class DocumentManifestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, manifest_id: uuid.UUID) -> DocumentManifest | None:
        return await self._session.get(DocumentManifest, manifest_id)

    async def find_by_hash(self, case_id: uuid.UUID, source_hash: str) -> DocumentManifest | None:
        stmt = (
            select(DocumentManifest)
            .where(
                DocumentManifest.case_id == case_id,
                DocumentManifest.source_hash == source_hash,
            )
            .order_by(DocumentManifest.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def create(self, **values: Any) -> DocumentManifest:
        row = DocumentManifest(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_for_case(self, case_id: uuid.UUID, limit: int = 1000) -> list[DocumentManifest]:
        stmt = (
            select(DocumentManifest)
            .where(DocumentManifest.case_id == case_id)
            .order_by(DocumentManifest.created_at)
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def update(self, manifest_id: uuid.UUID, **values: Any) -> None:
        if not values:
            return
        await self._session.execute(
            update(DocumentManifest).where(DocumentManifest.id == manifest_id).values(**values)
        )

    async def count_for_case(self, case_id: uuid.UUID) -> int:
        from sqlalchemy import func

        stmt = (
            select(func.count())
            .select_from(DocumentManifest)
            .where(DocumentManifest.case_id == case_id)
        )
        return int((await self._session.execute(stmt)).scalar_one() or 0)


class DocumentIngestionJobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, **values: Any) -> DocumentIngestionJob:
        row = DocumentIngestionJob(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get(self, job_id: uuid.UUID) -> DocumentIngestionJob | None:
        return await self._session.get(DocumentIngestionJob, job_id)

    async def update(self, job_id: uuid.UUID, **values: Any) -> None:
        if not values:
            return
        await self._session.execute(
            update(DocumentIngestionJob).where(DocumentIngestionJob.id == job_id).values(**values)
        )

    async def find_active_for_manifest(self, manifest_id: uuid.UUID) -> DocumentIngestionJob | None:
        stmt = (
            select(DocumentIngestionJob)
            .where(
                DocumentIngestionJob.manifest_id == manifest_id,
                DocumentIngestionJob.status.in_(
                    [
                        IngestionJobStatus.QUEUED.value,
                        IngestionJobStatus.RUNNING.value,
                        IngestionJobStatus.RETRY_WAIT.value,
                    ]
                ),
            )
            .order_by(DocumentIngestionJob.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def find_latest_for_manifest(self, manifest_id: uuid.UUID) -> DocumentIngestionJob | None:
        stmt = (
            select(DocumentIngestionJob)
            .where(DocumentIngestionJob.manifest_id == manifest_id)
            .order_by(DocumentIngestionJob.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def list_for_case(
        self, case_id: uuid.UUID, limit: int = 5000
    ) -> list[DocumentIngestionJob]:
        stmt = (
            select(DocumentIngestionJob)
            .where(DocumentIngestionJob.case_id == case_id)
            .order_by(DocumentIngestionJob.created_at)
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 120,
        now: datetime | None = None,
        case_id: uuid.UUID | None = None,
    ) -> DocumentIngestionJob | None:
        """Захватить следующую задачу (queued/retry_wait готовую/expired running).

        Реализация совместима с SQLite (без SKIP LOCKED): select + условный update.
        """
        current = now or utcnow()
        cond = [
            or_(
                DocumentIngestionJob.status == IngestionJobStatus.QUEUED.value,
                DocumentIngestionJob.status == IngestionJobStatus.RETRY_WAIT.value,
                (
                    (DocumentIngestionJob.status == IngestionJobStatus.RUNNING.value)
                    & (DocumentIngestionJob.lease_until.is_not(None))
                    & (DocumentIngestionJob.lease_until < current)
                ),
            )
        ]
        if case_id is not None:
            cond.append(DocumentIngestionJob.case_id == case_id)

        stmt = (
            select(DocumentIngestionJob)
            .where(*cond)
            .order_by(DocumentIngestionJob.created_at.asc())
            .limit(20)
        )
        candidates = list((await self._session.execute(stmt)).scalars().all())
        for job in candidates:
            payload = dict(job.payload or {})
            next_retry_at = payload.get("next_retry_at")
            if job.status == IngestionJobStatus.RETRY_WAIT.value and next_retry_at:
                with contextlib.suppress(Exception):
                    retry_dt = datetime.fromisoformat(str(next_retry_at))
                    if retry_dt.tzinfo is None:
                        retry_dt = retry_dt.replace(tzinfo=UTC)
                    if retry_dt > current:
                        continue

            expected_status = job.status
            expected_owner = job.lease_owner or ""
            lease_until = current + timedelta(seconds=max(30, lease_seconds))
            attempts = int(job.attempts or 0) + 1
            q = (
                update(DocumentIngestionJob)
                .where(
                    DocumentIngestionJob.id == job.id,
                    DocumentIngestionJob.status == expected_status,
                    DocumentIngestionJob.lease_owner == expected_owner,
                )
                .values(
                    status=IngestionJobStatus.RUNNING.value,
                    lease_owner=worker_id,
                    lease_until=lease_until,
                    attempts=attempts,
                    started_at=job.started_at or current,
                    error="",
                )
            )
            res = await self._session.execute(q)
            if getattr(res, "rowcount", 0):
                await self._session.flush()
                return await self.get(job.id)
        return None

    async def renew_lease(
        self,
        job_id: uuid.UUID,
        *,
        worker_id: str,
        lease_seconds: int = 120,
        now: datetime | None = None,
    ) -> bool:
        current = now or utcnow()
        q = (
            update(DocumentIngestionJob)
            .where(
                DocumentIngestionJob.id == job_id,
                DocumentIngestionJob.lease_owner == worker_id,
                DocumentIngestionJob.status == IngestionJobStatus.RUNNING.value,
            )
            .values(lease_until=current + timedelta(seconds=max(30, lease_seconds)))
        )
        res = await self._session.execute(q)
        return bool(getattr(res, "rowcount", 0))

    async def release_lease(self, job_id: uuid.UUID, *, worker_id: str) -> bool:
        q = (
            update(DocumentIngestionJob)
            .where(DocumentIngestionJob.id == job_id, DocumentIngestionJob.lease_owner == worker_id)
            .values(lease_owner="", lease_until=None)
        )
        res = await self._session.execute(q)
        return bool(getattr(res, "rowcount", 0))

    async def schedule_retry(
        self,
        job_id: uuid.UUID,
        *,
        error: str,
        backoff_seconds: int,
        now: datetime | None = None,
        max_attempts: int | None = None,
    ) -> None:
        current = now or utcnow()
        job = await self.get(job_id)
        if job is None:
            return
        attempts = int(job.attempts or 0)
        limit = int(max_attempts if max_attempts is not None else (job.max_attempts or 3))
        payload = dict(job.payload or {})
        payload["last_error"] = error[:500]
        if attempts >= limit:
            await self.update(
                job_id,
                status=IngestionJobStatus.FAILED.value,
                finished_at=current,
                error=error[:1000],
                lease_owner="",
                lease_until=None,
                step="failed",
                payload=payload,
            )
            return
        payload["next_retry_at"] = (
            current + timedelta(seconds=max(1, backoff_seconds))
        ).isoformat()
        await self.update(
            job_id,
            status=IngestionJobStatus.RETRY_WAIT.value,
            error=error[:1000],
            lease_owner="",
            lease_until=None,
            payload=payload,
            step="retry_wait",
        )

    async def requeue_expired(self, *, now: datetime | None = None, limit: int = 100) -> int:
        current = now or utcnow()
        stmt = (
            select(DocumentIngestionJob.id)
            .where(
                DocumentIngestionJob.status == IngestionJobStatus.RUNNING.value,
                DocumentIngestionJob.lease_until.is_not(None),
                DocumentIngestionJob.lease_until < current,
            )
            .limit(limit)
        )
        ids = [row[0] for row in (await self._session.execute(stmt)).all()]
        if not ids:
            return 0
        q = (
            update(DocumentIngestionJob)
            .where(DocumentIngestionJob.id.in_(ids))
            .values(
                status=IngestionJobStatus.QUEUED.value,
                lease_owner="",
                lease_until=None,
                step="requeued",
            )
        )
        res = await self._session.execute(q)
        return int(getattr(res, "rowcount", 0) or 0)


class DocumentProcessingStepRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, **values: Any) -> DocumentProcessingStep:
        row = DocumentProcessingStep(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def update(self, step_id: uuid.UUID, **values: Any) -> None:
        if not values:
            return
        await self._session.execute(
            update(DocumentProcessingStep)
            .where(DocumentProcessingStep.id == step_id)
            .values(**values)
        )

    async def list_for_job(self, job_id: uuid.UUID) -> list[DocumentProcessingStep]:
        stmt = (
            select(DocumentProcessingStep)
            .where(DocumentProcessingStep.job_id == job_id)
            .order_by(DocumentProcessingStep.created_at.asc(), DocumentProcessingStep.id.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def latest_for_step(self, job_id: uuid.UUID, step: str) -> DocumentProcessingStep | None:
        stmt = (
            select(DocumentProcessingStep)
            .where(DocumentProcessingStep.job_id == job_id, DocumentProcessingStep.step == step)
            .order_by(DocumentProcessingStep.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def has_completed(self, job_id: uuid.UUID, step: str) -> bool:
        row = await self.latest_for_step(job_id, step)
        return bool(row and row.status == "completed")


class DocumentPageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def replace_for_manifest(
        self, manifest_id: uuid.UUID, pages: list[dict[str, Any]]
    ) -> int:
        await self._session.execute(
            delete(DocumentPage).where(DocumentPage.manifest_id == manifest_id)
        )
        rows = [DocumentPage(**page) for page in pages]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def list_for_manifest(self, manifest_id: uuid.UUID) -> list[DocumentPage]:
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.manifest_id == manifest_id)
            .order_by(DocumentPage.page_number.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_case(self, case_id: uuid.UUID) -> list[DocumentPage]:
        """Страницы всех документов дела — для провенанса цитат."""
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.case_id == case_id)
            .order_by(DocumentPage.case_document_id, DocumentPage.page_number.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class DocumentSpanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def replace_for_manifest(
        self, manifest_id: uuid.UUID, spans: list[dict[str, Any]]
    ) -> int:
        await self._session.execute(
            delete(DocumentSpan).where(DocumentSpan.manifest_id == manifest_id)
        )
        rows = [DocumentSpan(**span) for span in spans]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def list_for_manifest(
        self, manifest_id: uuid.UUID, limit: int = 10000
    ) -> list[DocumentSpan]:
        stmt = (
            select(DocumentSpan)
            .where(DocumentSpan.manifest_id == manifest_id)
            .order_by(DocumentSpan.chunk_index.asc().nulls_last(), DocumentSpan.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


# ── Stage 1.2: traceable case evidence (dual-write targets) ──────────────


class CaseEvidenceSpanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def replace_for_case(
        self, case_id: uuid.UUID, spans: list[dict[str, Any]], *, source: str | None = None
    ) -> int:
        if source is None:
            await self._session.execute(
                delete(CaseEvidenceSpan).where(CaseEvidenceSpan.case_id == case_id)
            )
        else:
            # JSON-фильтр различается между SQLite и PostgreSQL, поэтому
            # выбираем записи через ORM и удаляем только нужный источник.
            stmt = select(CaseEvidenceSpan).where(CaseEvidenceSpan.case_id == case_id)
            rows = list((await self._session.execute(stmt)).scalars().all())
            for row in rows:
                if (row.metadata_json or {}).get("source") == source:
                    await self._session.delete(row)
        rows = [CaseEvidenceSpan(**span) for span in spans]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def add_many(self, spans: list[dict[str, Any]]) -> int:
        if not spans:
            return 0
        rows = [CaseEvidenceSpan(**span) for span in spans]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def delete_for_case_source(self, case_id: uuid.UUID, source: str) -> int:
        # SQL JSON-фильтр непортируем, поэтому источник проверяется через ORM.
        stmt = select(CaseEvidenceSpan).where(CaseEvidenceSpan.case_id == case_id)
        rows = list((await self._session.execute(stmt)).scalars().all())
        to_delete = [r for r in rows if (r.metadata_json or {}).get("source") == source]
        for r in to_delete:
            await self._session.delete(r)
        await self._session.flush()
        return len(to_delete)

    async def list_for_case(self, case_id: uuid.UUID, limit: int = 5000) -> list[CaseEvidenceSpan]:
        stmt = (
            select(CaseEvidenceSpan)
            .where(CaseEvidenceSpan.case_id == case_id)
            .order_by(CaseEvidenceSpan.created_at.asc(), CaseEvidenceSpan.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CaseFactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, facts: list[dict[str, Any]]) -> int:
        if not facts:
            return 0
        rows = [CaseFact(**fact) for fact in facts]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def replace_for_case_source(
        self, case_id: uuid.UUID, source: str, facts: list[dict[str, Any]]
    ) -> int:
        stmt = select(CaseFact).where(CaseFact.case_id == case_id)
        rows = list((await self._session.execute(stmt)).scalars().all())
        for r in rows:
            if r.source == source or (r.metadata_json or {}).get("source") == source:
                await self._session.delete(r)
        await self._session.flush()
        return await self.add_many(facts)

    async def list_for_case(self, case_id: uuid.UUID, limit: int = 5000) -> list[CaseFact]:
        stmt = (
            select(CaseFact)
            .where(CaseFact.case_id == case_id)
            .order_by(CaseFact.created_at.asc(), CaseFact.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CaseAmountItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, items: list[dict[str, Any]]) -> int:
        if not items:
            return 0
        rows = [CaseAmountItem(**item) for item in items]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def replace_for_case_source(
        self, case_id: uuid.UUID, source: str, items: list[dict[str, Any]]
    ) -> int:
        stmt = select(CaseAmountItem).where(CaseAmountItem.case_id == case_id)
        rows = list((await self._session.execute(stmt)).scalars().all())
        for r in rows:
            if (r.metadata_json or {}).get("source") == source:
                await self._session.delete(r)
        await self._session.flush()
        return await self.add_many(items)

    async def list_for_case(self, case_id: uuid.UUID, limit: int = 5000) -> list[CaseAmountItem]:
        stmt = (
            select(CaseAmountItem)
            .where(CaseAmountItem.case_id == case_id)
            .order_by(CaseAmountItem.created_at.asc(), CaseAmountItem.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


# ── Stage 2: legal sources registry (scaffold) ───────────────────────────


class LegalActRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, **values: Any) -> LegalAct:
        act_id = values.get("act_id")
        existing = None
        if act_id:
            existing = (
                await self._session.execute(select(LegalAct).where(LegalAct.act_id == act_id))
            ).scalar_one_or_none()
        if existing:
            for k, v in values.items():
                setattr(existing, k, v)
            obj = existing
        else:
            obj = LegalAct(**values)
            self._session.add(obj)
        await self._session.flush()
        return obj

    async def get_by_code(self, code: str) -> LegalAct | None:
        stmt = select(LegalAct).where(LegalAct.code == code).limit(1)
        return (await self._session.execute(stmt)).scalar_one_or_none()


class LegalProvisionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, **values: Any) -> LegalProvision:
        provision_id = values.get("provision_id")
        existing = None
        if provision_id:
            existing = (
                await self._session.execute(
                    select(LegalProvision).where(LegalProvision.provision_id == provision_id)
                )
            ).scalar_one_or_none()
        if existing:
            for k, v in values.items():
                setattr(existing, k, v)
            obj = existing
        else:
            obj = LegalProvision(**values)
            self._session.add(obj)
        await self._session.flush()
        return obj

    async def find(
        self, act_db_id: uuid.UUID, article: str, part: str | None = None, point: str | None = None
    ) -> LegalProvision | None:
        stmt = select(LegalProvision).where(
            LegalProvision.act_id == act_db_id, LegalProvision.article == article
        )
        if part is not None:
            stmt = stmt.where(LegalProvision.part == part)
        if point is not None:
            stmt = stmt.where(LegalProvision.point == point)
        return (await self._session.execute(stmt.limit(1))).scalar_one_or_none()


class LegalEditionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> LegalEdition:
        obj = LegalEdition(**values)
        self._session.add(obj)
        await self._session.flush()
        return obj

    async def list_for_provision(self, provision_id: uuid.UUID) -> list[LegalEdition]:
        stmt = (
            select(LegalEdition)
            .where(LegalEdition.provision_id == provision_id)
            .order_by(LegalEdition.effective_from.asc().nulls_last())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class LegalSourceSnapshotRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, **values: Any) -> LegalSourceSnapshot:
        sid = values.get("snapshot_id")
        existing = None
        if sid:
            existing = (
                await self._session.execute(
                    select(LegalSourceSnapshot).where(LegalSourceSnapshot.snapshot_id == sid)
                )
            ).scalar_one_or_none()
        if existing:
            for k, v in values.items():
                setattr(existing, k, v)
            obj = existing
        else:
            obj = LegalSourceSnapshot(**values)
            self._session.add(obj)
        await self._session.flush()
        return obj

    async def latest(self, provider: str | None = None) -> LegalSourceSnapshot | None:
        stmt = select(LegalSourceSnapshot).order_by(LegalSourceSnapshot.created_at.desc())
        if provider:
            stmt = stmt.where(LegalSourceSnapshot.provider == provider)
        return (await self._session.execute(stmt.limit(1))).scalar_one_or_none()


def utcnow() -> datetime:
    return datetime.now(UTC)


class CaseFactEvidenceLinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> CaseFactEvidenceLink:
        row = CaseFactEvidenceLink(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_for_fact(
        self, fact_id: uuid.UUID, limit: int = 5000
    ) -> list[CaseFactEvidenceLink]:
        stmt = (
            select(CaseFactEvidenceLink)
            .where(CaseFactEvidenceLink.fact_id == fact_id)
            .order_by(CaseFactEvidenceLink.created_at.asc(), CaseFactEvidenceLink.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def replace_for_fact(
        self, fact_id: uuid.UUID, links: list[dict[str, Any]]
    ) -> int:
        await self._session.execute(
            delete(CaseFactEvidenceLink).where(CaseFactEvidenceLink.fact_id == fact_id)
        )
        rows = [CaseFactEvidenceLink(**link) for link in links]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def delete(self, link_id: uuid.UUID) -> bool:
        row = await self._session.get(CaseFactEvidenceLink, link_id)
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.flush()
        return True


class CaseAmountEvidenceLinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> CaseAmountEvidenceLink:
        row = CaseAmountEvidenceLink(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_for_amount(
        self, amount_item_id: uuid.UUID, limit: int = 5000
    ) -> list[CaseAmountEvidenceLink]:
        stmt = (
            select(CaseAmountEvidenceLink)
            .where(CaseAmountEvidenceLink.amount_item_id == amount_item_id)
            .order_by(
                CaseAmountEvidenceLink.created_at.asc(),
                CaseAmountEvidenceLink.id.asc(),
            )
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def replace_for_amount(
        self, amount_item_id: uuid.UUID, links: list[dict[str, Any]]
    ) -> int:
        await self._session.execute(
            delete(CaseAmountEvidenceLink).where(
                CaseAmountEvidenceLink.amount_item_id == amount_item_id
            )
        )
        rows = [CaseAmountEvidenceLink(**link) for link in links]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)

    async def delete(self, link_id: uuid.UUID) -> bool:
        row = await self._session.get(CaseAmountEvidenceLink, link_id)
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.flush()
        return True


class CaseEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> CaseEvent:
        row = CaseEvent(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get(self, event_id: uuid.UUID) -> CaseEvent | None:
        return await self._session.get(CaseEvent, event_id)

    async def list_for_case(self, case_id: uuid.UUID, limit: int = 5000) -> list[CaseEvent]:
        stmt = (
            select(CaseEvent)
            .where(CaseEvent.case_id == case_id)
            .order_by(CaseEvent.created_at.asc(), CaseEvent.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def update_status(self, event_id: uuid.UUID, status: str, **values: Any) -> None:
        payload: dict[str, Any] = {"status": status, **values}
        await self._session.execute(
            update(CaseEvent).where(CaseEvent.id == event_id).values(**payload)
        )

    async def find_by_identity_key(
        self, case_id: uuid.UUID, identity_key: str
    ) -> CaseEvent | None:
        stmt = (
            select(CaseEvent)
            .where(
                CaseEvent.case_id == case_id,
                CaseEvent.identity_key == identity_key,
            )
            .order_by(CaseEvent.created_at.asc(), CaseEvent.id.asc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def replace_for_case(self, case_id: uuid.UUID, events: list[dict[str, Any]]) -> int:
        await self._session.execute(delete(CaseEvent).where(CaseEvent.case_id == case_id))
        rows = [CaseEvent(**event) for event in events]
        self._session.add_all(rows)
        await self._session.flush()
        return len(rows)


class CaseEventMentionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> CaseEventMention:
        row = CaseEventMention(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_for_case(
        self, case_id: uuid.UUID, limit: int = 5000
    ) -> list[CaseEventMention]:
        stmt = (
            select(CaseEventMention)
            .where(CaseEventMention.case_id == case_id)
            .order_by(CaseEventMention.created_at.asc(), CaseEventMention.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_event(
        self, event_id: uuid.UUID, limit: int = 5000
    ) -> list[CaseEventMention]:
        stmt = (
            select(CaseEventMention)
            .where(CaseEventMention.event_id == event_id)
            .order_by(CaseEventMention.created_at.asc(), CaseEventMention.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def set_event(
        self,
        mention_id: uuid.UUID,
        event_id: uuid.UUID | None,
        *,
        status: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"event_id": event_id}
        if status is not None:
            values["status"] = status
        await self._session.execute(
            update(CaseEventMention).where(CaseEventMention.id == mention_id).values(**values)
        )

    async def set_status(self, mention_id: uuid.UUID, status: str) -> None:
        await self._session.execute(
            update(CaseEventMention)
            .where(CaseEventMention.id == mention_id)
            .values(status=status)
        )


class EventTypeProfileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> EventTypeProfile:
        row = EventTypeProfile(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def get(self, event_type: str, version: str) -> EventTypeProfile | None:
        stmt = (
            select(EventTypeProfile)
            .where(
                EventTypeProfile.event_type == event_type,
                EventTypeProfile.version == version,
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def list_for_type(
        self, event_type: str, limit: int = 5000
    ) -> list[EventTypeProfile]:
        stmt = (
            select(EventTypeProfile)
            .where(EventTypeProfile.event_type == event_type)
            .order_by(EventTypeProfile.created_at.desc(), EventTypeProfile.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CaseEventIdentityDecisionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> CaseEventIdentityDecision:
        row = CaseEventIdentityDecision(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_for_case(
        self, case_id: uuid.UUID, limit: int = 5000
    ) -> list[CaseEventIdentityDecision]:
        stmt = (
            select(CaseEventIdentityDecision)
            .where(CaseEventIdentityDecision.case_id == case_id)
            .order_by(
                CaseEventIdentityDecision.created_at.asc(),
                CaseEventIdentityDecision.id.asc(),
            )
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CaseEventMergeLogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, **values: Any) -> CaseEventMergeLog:
        row = CaseEventMergeLog(**values)
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_for_case(
        self, case_id: uuid.UUID, limit: int = 5000
    ) -> list[CaseEventMergeLog]:
        stmt = (
            select(CaseEventMergeLog)
            .where(CaseEventMergeLog.case_id == case_id)
            .order_by(CaseEventMergeLog.created_at.asc(), CaseEventMergeLog.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())
