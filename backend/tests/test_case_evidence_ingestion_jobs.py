"""Прямые тесты жизненного цикла Case Evidence ingestion jobs.

Покрывает регистрацию/очередь, lease/claim/heartbeat/requeue, обработку,
идемпотентность, bulk_ingest_local и cross-case границы на уровне сервиса.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.case_evidence import (
    DocumentIngestionJobRepository,
    DocumentManifestRepository,
    DocumentPageRepository,
    DocumentSpanRepository,
)
from app.db.session import create_all, create_engine_and_session, drop_all
from app.embeddings.mock import MockEmbeddingProvider
from app.ingestion.pipeline import IngestionError
from app.models.entities import (
    Case,
    CaseDocument,
    CaseStatus,
    DocumentManifestStatus,
    IngestionJobStatus,
)
from app.rag.store import VectorStore
from app.services.case_evidence_ingestion import CaseEvidenceIngestionService


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'jobs.db').as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        case_ingest_retry_limit=2,
    )


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path):
    settings = _settings(tmp_path)
    manager = create_engine_and_session(settings)
    engine, _ = await manager.__aenter__()
    await create_all(engine)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory, settings
    finally:
        await drop_all(engine)
        await manager.__aexit__(None, None, None)


async def _make_case(session: AsyncSession, *, number: str = "CASE-1") -> Case:
    case = Case(case_number=number, court_name="Суд", case_type="civil", status=CaseStatus.NEW.value)
    session.add(case)
    await session.commit()
    await session.refresh(case)
    return case


async def _store() -> VectorStore:
    from qdrant_client import QdrantClient

    return VectorStore(QdrantClient(":memory:"), dimension=64)


def _text_bytes(label: str) -> bytes:
    return (
        f"Документ {label}. Истец просит взыскать сумму по договору. "
        "Ответчик возражает. Суд рассматривает доказательства."
    ).encode()


async def test_register_upload_creates_manifest_and_queued_job(session_factory, tmp_path: Path) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)

        reg = await svc.register_upload(
            case_id=case.id,
            filename="claim.txt",
            data=_text_bytes("A"),
            media_type="text/plain",
        )

        assert reg.duplicate is False
        assert reg.manifest.case_id == case.id
        assert reg.manifest.original_filename == "claim.txt"
        assert reg.manifest.status == DocumentManifestStatus.PROCESSING.value
        assert reg.manifest.source_hash == svc.source_hash(_text_bytes("A"))
        assert reg.job is not None
        assert reg.job.status == IngestionJobStatus.QUEUED.value
        assert reg.job.manifest_id == reg.manifest.id
        assert reg.job.case_id == case.id
        assert reg.job.attempts == 0

        manifests = await DocumentManifestRepository(session).list_for_case(case.id)
        jobs = await DocumentIngestionJobRepository(session).list_for_case(case.id)
        assert len(manifests) == 1
        assert len(jobs) == 1


async def test_enqueue_upload_persists_blob_and_keeps_manifest_queued(session_factory) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        data = _text_bytes("queued")

        reg = await svc.enqueue_upload(
            case_id=case.id,
            filename="queued.txt",
            data=data,
            media_type="text/plain",
        )

        assert reg.duplicate is False
        assert reg.manifest.status == DocumentManifestStatus.QUEUED.value
        assert reg.manifest.storage_path
        loaded = svc.load_manifest_bytes(reg.manifest)
        assert loaded == data


async def test_register_upload_duplicate_same_file_does_not_create_silent_duplicate(
    session_factory,
) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        data = _text_bytes("same")

        first = await svc.register_upload(case_id=case.id, filename="a.txt", data=data)
        second = await svc.register_upload(case_id=case.id, filename="a-copy.txt", data=data)

        assert first.duplicate is False
        assert second.duplicate is True
        assert second.manifest.id == first.manifest.id

        manifests = await DocumentManifestRepository(session).list_for_case(case.id)
        jobs = await DocumentIngestionJobRepository(session).list_for_case(case.id)
        assert len(manifests) == 1
        # Повторная регистрация возвращает существующий manifest/job, не плодит активные дубли.
        assert len(jobs) == 1
        assert second.job is not None
        assert second.job.id == first.job.id
        assert second.job.manifest_id == first.manifest.id


async def test_claim_job_is_exclusive_and_heartbeat_renews_lease(session_factory) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        reg = await svc.enqueue_upload(case_id=case.id, filename="lease.txt", data=_text_bytes("lease"))
        assert reg.job is not None

        claimed = await svc.claim_job(worker_id="worker-1", lease_seconds=120)
        assert claimed is not None
        assert claimed.id == reg.job.id
        assert claimed.status == IngestionJobStatus.RUNNING.value
        assert claimed.lease_owner == "worker-1"
        assert claimed.lease_until is not None
        first_lease_until = claimed.lease_until

        second = await svc.claim_job(worker_id="worker-2", lease_seconds=120)
        assert second is None

        renewed = await svc.heartbeat(claimed.id, worker_id="worker-1", lease_seconds=300)
        assert renewed is True
        await session.refresh(claimed)
        assert claimed.lease_until is not None

        def _aware(dt: datetime) -> datetime:
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)

        assert _aware(claimed.lease_until) >= _aware(first_lease_until)

        wrong_owner = await svc.heartbeat(claimed.id, worker_id="worker-2", lease_seconds=300)
        assert wrong_owner is False


async def test_expired_lease_requeued_and_claimable_again(session_factory) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        reg = await svc.enqueue_upload(case_id=case.id, filename="expired.txt", data=_text_bytes("expired"))
        assert reg.job is not None

        claimed = await svc.claim_job(worker_id="worker-1", lease_seconds=120)
        assert claimed is not None

        # Имитируем истёкший lease.
        await svc.jobs.update(
            claimed.id,
            lease_until=datetime.now(UTC) - timedelta(seconds=5),
            lease_owner="worker-1",
            status=IngestionJobStatus.RUNNING.value,
        )
        await session.commit()

        requeued = await svc.requeue_expired_leases()
        assert requeued == 1
        await session.refresh(claimed)
        assert claimed.status == IngestionJobStatus.QUEUED.value
        assert claimed.lease_owner == ""
        assert claimed.lease_until is None

        claimed_again = await svc.claim_job(worker_id="worker-2", lease_seconds=120)
        assert claimed_again is not None
        assert claimed_again.id == claimed.id
        assert claimed_again.lease_owner == "worker-2"


async def test_process_job_success_writes_pages_spans_and_completes(session_factory) -> None:
    factory, settings = session_factory
    store = await _store()
    embeddings = MockEmbeddingProvider(dimension=64)
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        reg = await svc.enqueue_upload(case_id=case.id, filename="ok.txt", data=_text_bytes("ok"))
        assert reg.job is not None

        claimed = await svc.claim_job(worker_id="worker-1", lease_seconds=120)
        assert claimed is not None
        result = await svc.process_job(
            claimed.id,
            worker_id="worker-1",
            store=store,
            embeddings=embeddings,
        )

        assert result is not None
        assert result.pages_written >= 1
        assert result.spans_written >= 1
        assert result.chunk_count >= 1

        manifest = await DocumentManifestRepository(session).get(reg.manifest.id)
        job = await DocumentIngestionJobRepository(session).get(reg.job.id)
        assert manifest is not None
        assert job is not None
        await session.refresh(manifest)
        await session.refresh(job)
        assert manifest.status == DocumentManifestStatus.COMPLETED.value
        assert manifest.case_document_id is not None
        assert manifest.error == ""
        assert job.status == IngestionJobStatus.COMPLETED.value
        assert job.error == ""
        assert job.lease_owner == ""
        assert job.finished_at is not None

        pages = await DocumentPageRepository(session).list_for_manifest(reg.manifest.id)
        spans = await DocumentSpanRepository(session).list_for_manifest(reg.manifest.id)
        assert len(pages) == result.pages_written
        assert len(spans) == result.spans_written
        assert len(pages) >= 1
        assert len(spans) >= 1

        doc = await session.get(CaseDocument, manifest.case_document_id)
        assert doc is not None
        assert doc.case_id == case.id


async def test_process_job_failure_marks_job_and_manifest_failed_not_running(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        reg = await svc.enqueue_upload(case_id=case.id, filename="bad.txt", data=_text_bytes("bad"))
        assert reg.job is not None

        async def boom(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            raise IngestionError("synthetic extraction failure")

        monkeypatch.setattr(CaseEvidenceIngestionService, "ingest_registered_document", boom)

        claimed = await svc.claim_job(worker_id="worker-1", lease_seconds=120)
        assert claimed is not None
        with pytest.raises(IngestionError):
            await svc.process_job(claimed.id, worker_id="worker-1")

        manifest = await DocumentManifestRepository(session).get(reg.manifest.id)
        job = await DocumentIngestionJobRepository(session).get(reg.job.id)
        assert manifest is not None
        assert job is not None
        assert job.status == IngestionJobStatus.FAILED.value
        assert job.error
        assert job.lease_owner == ""
        assert job.lease_until is None
        assert manifest.status == DocumentManifestStatus.FAILED.value
        assert manifest.error


async def test_process_job_transient_failure_schedules_retry_not_stuck_running(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        reg = await svc.enqueue_upload(case_id=case.id, filename="retry.txt", data=_text_bytes("retry"))
        assert reg.job is not None

        async def boom(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            raise RuntimeError("transient boom")

        monkeypatch.setattr(CaseEvidenceIngestionService, "ingest_registered_document", boom)

        claimed = await svc.claim_job(worker_id="worker-1", lease_seconds=120)
        assert claimed is not None
        with pytest.raises(RuntimeError):
            await svc.process_job(claimed.id, worker_id="worker-1")

        job = await DocumentIngestionJobRepository(session).get(reg.job.id)
        manifest = await DocumentManifestRepository(session).get(reg.manifest.id)
        assert job is not None
        assert manifest is not None
        assert job.status == IngestionJobStatus.RETRY_WAIT.value
        assert job.lease_owner == ""
        assert job.lease_until is None
        assert job.error
        assert manifest.status == DocumentManifestStatus.QUEUED.value


async def test_idempotent_reprocessing_does_not_duplicate_pages_or_spans(session_factory) -> None:
    factory, settings = session_factory
    store = await _store()
    embeddings = MockEmbeddingProvider(dimension=64)
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)
        reg = await svc.enqueue_upload(case_id=case.id, filename="idem.txt", data=_text_bytes("idem"))
        assert reg.job is not None

        claimed = await svc.claim_job(worker_id="worker-1", lease_seconds=120)
        assert claimed is not None
        first = await svc.process_job(claimed.id, worker_id="worker-1", store=store, embeddings=embeddings)
        assert first is not None

        pages_before = await DocumentPageRepository(session).list_for_manifest(reg.manifest.id)
        spans_before = await DocumentSpanRepository(session).list_for_manifest(reg.manifest.id)

        # Повторная обработка того же завершённого job.
        second = await svc.process_job(claimed.id, worker_id="worker-1", store=store, embeddings=embeddings)
        assert second is not None

        pages_after = await DocumentPageRepository(session).list_for_manifest(reg.manifest.id)
        spans_after = await DocumentSpanRepository(session).list_for_manifest(reg.manifest.id)
        # Replace-стратегия допустима, но количество строк не должно расти.
        assert len(pages_after) == len(pages_before)
        assert len(spans_after) == len(spans_before)
        assert {(p.page_number, p.text_hash) for p in pages_after} == {
            (p.page_number, p.text_hash) for p in pages_before
        }
        assert {(s.chunk_index, s.text_hash, s.char_start, s.char_end) for s in spans_after} == {
            (s.chunk_index, s.text_hash, s.char_start, s.char_end) for s in spans_before
        }

        docs = list(
            (await session.execute(select(CaseDocument).where(CaseDocument.case_id == case.id))).scalars().all()
        )
        assert len(docs) == 1


async def test_bulk_ingest_local_registers_all_and_empty_is_noop(session_factory) -> None:
    factory, settings = session_factory
    store = await _store()
    embeddings = MockEmbeddingProvider(dimension=64)
    async with factory() as session:
        case = await _make_case(session)
        svc = CaseEvidenceIngestionService(session, settings)

        empty = await svc.bulk_ingest_local(case_id=case.id, files=[], store=store, embeddings=embeddings)
        assert empty["total"] == 0
        assert empty["processed"] == 0
        assert empty["failed"] == 0
        assert empty["duplicates"] == 0

        files = [
            ("one.txt", _text_bytes("one"), "text/plain"),
            ("two.txt", _text_bytes("two"), "text/plain"),
            ("three.txt", _text_bytes("three"), "text/plain"),
        ]
        report = await svc.bulk_ingest_local(case_id=case.id, files=files, store=store, embeddings=embeddings)

        assert report["total"] == 3
        assert report["processed"] == 3
        assert report["failed"] == 0
        assert report["duplicates"] == 0
        assert report["manifest_status_counts"].get(DocumentManifestStatus.COMPLETED.value) == 3

        manifests = await DocumentManifestRepository(session).list_for_case(case.id)
        jobs = await DocumentIngestionJobRepository(session).list_for_case(case.id)
        assert len(manifests) == 3
        assert len(jobs) == 3
        assert all(m.status == DocumentManifestStatus.COMPLETED.value for m in manifests)
        assert all(j.status == IngestionJobStatus.COMPLETED.value for j in jobs)


async def test_claim_job_scoped_to_case_does_not_take_other_case_job(session_factory) -> None:
    factory, settings = session_factory
    async with factory() as session:
        case_a = await _make_case(session, number="CASE-A")
        case_b = await _make_case(session, number="CASE-B")
        svc = CaseEvidenceIngestionService(session, settings)

        reg_b = await svc.enqueue_upload(case_id=case_b.id, filename="b.txt", data=_text_bytes("b"))
        assert reg_b.job is not None

        claimed_for_a = await svc.claim_job(worker_id="worker-a", lease_seconds=120, case_id=case_a.id)
        assert claimed_for_a is None

        claimed_for_b = await svc.claim_job(worker_id="worker-b", lease_seconds=120, case_id=case_b.id)
        assert claimed_for_b is not None
        assert claimed_for_b.id == reg_b.job.id
        assert claimed_for_b.case_id == case_b.id
