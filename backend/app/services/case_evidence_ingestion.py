"""Сервис Case Evidence ingestion (этап 1.1, аддитивно).

Регистрирует manifest+dedup и durable job/steps вокруг ingestion под feature flag
`case_ingest_enabled`, сохраняя совместимость со старым путем. Поддерживает
claim/lease/heartbeat/retry/backoff и возобновление по шагам (идемпотентно):
при сбое/истекшем lease обработка продолжается с последнего завершенного шага.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.case_evidence import (
    DocumentIngestionJobRepository,
    DocumentManifestRepository,
    DocumentPageRepository,
    DocumentProcessingStepRepository,
    DocumentSpanRepository,
    utcnow,
)
from app.db.repositories import AuditRepository, DocumentRepository
from app.embeddings import get_embedding_provider
from app.embeddings.base import EmbeddingProvider
from app.ingestion.chunking import Chunk, chunk_text
from app.ingestion.extract import (
    ExtractedDocument,
    ExtractionError,
    extract_text,
    guess_document_type,
)
from app.ingestion.pipeline import IngestionError, IngestionResult, _index_chunks
from app.models.entities import (
    CaseDocument,
    DocumentChunk,
    DocumentIngestionJob,
    DocumentManifest,
    DocumentManifestStatus,
    IngestionJobStatus,
)
from app.rag.shared import get_store
from app.rag.store import VectorStore
from app.services.document_limit import ensure_document_limit
from app.services.document_versions import NORMALIZATION_VERSION, compute_text_hash
from app.storage.case_files import StorageError, resolve, save_original
from app.verification.evidence_integrity import (
    EvidenceFragmentStatus,
    FragmentInput,
    validate_fragment,
)

logger = logging.getLogger(__name__)

STEP_SAVE_ORIGINAL = "save_original"
STEP_EXTRACT = "extract"
STEP_PERSIST = "persist_document_chunks"
STEP_INDEX = "index"
STEP_FINALIZE = "finalize"

EXTRACTOR_VERSION = "extract.v1"
CHUNKER_VERSION = "chunk.v1"
SPAN_EXTRACTOR_VERSION = f"{EXTRACTOR_VERSION}+{CHUNKER_VERSION}"
PROVENANCE_VERSION = "provenance.v1"
PIPELINE_VERSION = "case_evidence.v1.1"


@dataclass(slots=True)
class RegisteredManifest:
    manifest: DocumentManifest
    job: DocumentIngestionJob | None
    duplicate: bool


@dataclass(slots=True)
class TracedIngestionResult(IngestionResult):
    manifest_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    pages_written: int = 0
    spans_written: int = 0
    step_results: dict[str, Any] = field(default_factory=dict)


class CaseEvidenceIngestionService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.manifests = DocumentManifestRepository(session)
        self.jobs = DocumentIngestionJobRepository(session)
        self.steps = DocumentProcessingStepRepository(session)
        self.pages = DocumentPageRepository(session)
        self.spans = DocumentSpanRepository(session)

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "case_ingest_enabled", False))

    async def check_document_limit(self, case_id: uuid.UUID) -> None:
        """Не принимать материалы сверх `case_ingest_max_documents`.

        Считаются и манифесты (принятые, но ещё не обработанные), и готовые
        документы: обычный путь `ingest_document` манифестов не создаёт, и
        при включении трассируемого режима на существующем деле предел не
        должен «сбрасываться в ноль». Берётся максимум, а не сумма: у
        обработанного документа есть и манифест, и документ — это одна
        позиция, а не две.
        """
        limit = int(getattr(self.settings, "case_ingest_max_documents", 0) or 0)
        manifests = await self.manifests.count_for_case(case_id)
        documents = await DocumentRepository(self.session).count_for_case(case_id)
        ensure_document_limit(max(manifests, documents), limit)

    @staticmethod
    def source_hash(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    # ── Registration / dedup ─────────────────────────────────────────────

    async def enqueue_upload(
        self,
        *,
        case_id: uuid.UUID,
        filename: str,
        data: bytes,
        media_type: str = "",
    ) -> RegisteredManifest:
        """Зарегистрировать материал, сохранить blob ref и поставить job в очередь.

        Используется worker-loop'ом: обработка выполняется позже через
        `claim_next -> process_job` без передачи `data` из HTTP.
        """
        return await self.register_upload(
            case_id=case_id,
            filename=filename,
            data=data,
            media_type=media_type,
            persist_blob=True,
            enqueue_only=True,
        )

    async def register_upload(
        self,
        *,
        case_id: uuid.UUID,
        filename: str,
        data: bytes,
        media_type: str = "",
        stored_filename: str | None = None,
        storage_path: str = "",
        persist_blob: bool = False,
        enqueue_only: bool = False,
    ) -> RegisteredManifest:
        """Создать/найти manifest и durable job для загрузки.

        Дедупликация по (case_id, source_hash). Для дубля возвращается
        существующий manifest и duplicate=True.

        `persist_blob=True` сохраняет исходные байты в storage и записывает
        `storage_path` (blob/storage ref) — это позволяет worker-loop обрабатывать
        job без передачи `data` из HTTP.
        """
        digest = self.source_hash(data)
        existing = await self.manifests.find_by_hash(case_id, digest)
        if existing is not None:
            # Если оригинал уже известен в деле, но blob ref отсутствует — можно дозаписать.
            if persist_blob and not (existing.storage_path or "").strip():
                with contextlib.suppress(Exception):
                    blob_path = self.persist_original_bytes(
                        case_id=case_id,
                        sha256=digest,
                        filename=existing.original_filename or filename,
                        data=data,
                    )
                    await self.manifests.update(existing.id, storage_path=blob_path)
            job = await self.jobs.find_active_for_manifest(existing.id)
            if job is None:
                job = await self.jobs.find_latest_for_manifest(existing.id)
            if job is None:
                job = await self.jobs.create(
                    case_id=case_id,
                    manifest_id=existing.id,
                    scope="document",
                    step="deduplicated",
                    status=IngestionJobStatus.COMPLETED.value,
                    attempts=1,
                    max_attempts=int(getattr(self.settings, "case_ingest_retry_limit", 3) or 3),
                    started_at=utcnow(),
                    finished_at=utcnow(),
                    payload={"filename": filename, "duplicate": True, "sha256": digest},
                    result={"duplicate_of": str(existing.id)},
                )
                await self.session.commit()
            else:
                await self.session.commit()
            return RegisteredManifest(manifest=existing, job=job, duplicate=True)

        # Предел проверяется до сохранения blob и создания manifest: 501-й
        # документ не должен попадать ни в очередь, ни в хранилище. Дубли
        # выше уже отсеяны — повторная загрузка того же файла не занимает
        # новую позицию.
        await self.check_document_limit(case_id)

        blob_path = storage_path or ""
        if persist_blob and not blob_path:
            blob_path = self.persist_original_bytes(
                case_id=case_id, sha256=digest, filename=filename, data=data
            )

        manifest = await self.manifests.create(
            case_id=case_id,
            original_filename=filename[:500],
            stored_filename=(stored_filename or filename)[:500],
            storage_path=blob_path or "",
            media_type=(media_type or "")[:150],
            source_hash=digest,
            file_size=len(data),
            status=DocumentManifestStatus.QUEUED.value,
            is_duplicate=False,
            document_version=1,
            metadata_json={"uploader": "api", "slice": "1.1", "filename": filename[:500]},
        )
        job = await self.jobs.create(
            case_id=case_id,
            manifest_id=manifest.id,
            scope="document",
            step="queued",
            status=IngestionJobStatus.QUEUED.value,
            attempts=0,
            max_attempts=int(getattr(self.settings, "case_ingest_retry_limit", 3) or 3),
            payload={
                "filename": filename,
                "sha256": digest,
                "media_type": media_type,
                "size": len(data),
                "storage_path": blob_path or "",
            },
            result={},
        )
        if not enqueue_only:
            await self.manifests.update(manifest.id, status=DocumentManifestStatus.PROCESSING.value)
        await self.session.commit()
        return RegisteredManifest(manifest=manifest, job=job, duplicate=False)

    def persist_original_bytes(
        self, *, case_id: uuid.UUID, sha256: str, filename: str, data: bytes
    ) -> str:
        """Сохранить исходные байты в storage и вернуть относительный blob ref."""
        return save_original(self.settings, case_id, sha256, filename, data)

    def load_manifest_bytes(self, manifest: DocumentManifest) -> bytes:
        """Прочитать исходные байты по blob/storage ref манифеста."""
        path = resolve(self.settings, manifest.storage_path or "")
        if path is None:
            raise IngestionError(
                "Исходный файл не найден в storage (storage_path отсутствует или недоступен)"
            )
        return path.read_bytes()

    # ── Lease / retry / step helpers ─────────────────────────────────────

    async def claim_job(
        self, *, worker_id: str, lease_seconds: int = 120, case_id: uuid.UUID | None = None
    ) -> DocumentIngestionJob | None:
        job = await self.jobs.claim_next(
            worker_id=worker_id, lease_seconds=lease_seconds, case_id=case_id
        )
        if job:
            await self.session.commit()
        return job

    async def heartbeat(
        self, job_id: uuid.UUID, *, worker_id: str, lease_seconds: int = 120
    ) -> bool:
        ok = await self.jobs.renew_lease(job_id, worker_id=worker_id, lease_seconds=lease_seconds)
        if ok:
            await self.session.commit()
        return ok

    async def requeue_expired_leases(self) -> int:
        n = await self.jobs.requeue_expired()
        if n:
            await self.session.commit()
        return n

    async def bulk_ingest_local(
        self,
        *,
        case_id: uuid.UUID,
        files: list[tuple[str, bytes, str]] | None = None,
        count: int = 500,
        worker_id: str = "bulk-local",
        store: VectorStore | None = None,
        embeddings: EmbeddingProvider | None = None,
    ) -> dict[str, Any]:
        """Сервисный harness массового приёма с реальной обработкой (локально, безопасно).

        `files`: список (filename, data, media_type). Если не задан, генерируются
        синтетические текстовые документы. Обработка выполняется трассируемым путём
        (manifest/job/steps/pages/spans) без remote/paid вызовов при mock store/embeddings.
        """
        if files is None:
            files = [
                (
                    f"bulk-{i:04d}.txt",
                    f"Документ {i:04d}. Истец просит взыскать сумму по договору. ".encode() * 8,
                    "text/plain",
                )
                for i in range(count)
            ]

        embedding_provider = embeddings or get_embedding_provider()
        vector_store = store or get_store(self.settings)
        processed = 0
        failed = 0
        duplicates = 0
        results: list[dict[str, Any]] = []

        for filename, data, media_type in files:
            reg = await self.register_upload(
                case_id=case_id, filename=filename, data=data, media_type=media_type
            )
            if reg.duplicate:
                duplicates += 1
                results.append(
                    {
                        "filename": filename,
                        "status": "duplicate",
                        "manifest_id": str(reg.manifest.id),
                    }
                )
                continue
            if reg.job is None:
                failed += 1
                results.append({"filename": filename, "status": "failed", "error": "no_job"})
                continue
            try:
                res = await self.ingest_registered_document(
                    case_id=case_id,
                    manifest_id=reg.manifest.id,
                    job_id=reg.job.id,
                    filename=filename,
                    data=data,
                    mime_type=media_type,
                    store=vector_store,
                    embeddings=embedding_provider,
                    actor="bulk_harness",
                    worker_id=worker_id,
                )
                processed += 1
                results.append(
                    {
                        "filename": filename,
                        "status": "completed",
                        "manifest_id": str(reg.manifest.id),
                        "document_id": str(res.document_id),
                        "chunks": res.chunk_count,
                        "pages": res.pages_written,
                        "spans": res.spans_written,
                    }
                )
            except Exception as exc:
                failed += 1
                results.append({"filename": filename, "status": "failed", "error": str(exc)[:300]})

        manifests = await self.manifests.list_for_case(case_id, limit=max(1000, len(files) + 10))
        status_counts: dict[str, int] = {}
        for m in manifests:
            status_counts[m.status] = status_counts.get(m.status, 0) + 1

        return {
            "total": len(files),
            "processed": processed,
            "failed": failed,
            "duplicates": duplicates,
            "manifest_status_counts": status_counts,
            "results_sample": results[:10],
        }

    @staticmethod
    def _backoff_seconds(attempt: int) -> int:
        # 2,4,8,16... capped
        return int(min(300, max(2, 2 ** max(1, attempt))))

    async def _begin_step(
        self, job_id: uuid.UUID, manifest_id: uuid.UUID | None, step: str, attempt: int
    ) -> uuid.UUID:
        row = await self.steps.create(
            job_id=job_id,
            manifest_id=manifest_id,
            step=step,
            status="running",
            attempt=attempt,
            started_at=utcnow(),
            details={},
        )
        await self.jobs.update(job_id, step=step)
        await self.session.flush()
        return row.id

    async def _complete_step(
        self,
        step_id: uuid.UUID,
        job_id: uuid.UUID,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        await self.steps.update(
            step_id, status="completed", finished_at=utcnow(), details=details or {}
        )
        await self.session.flush()

    async def _fail_step(self, step_id: uuid.UUID, job_id: uuid.UUID, error: str) -> None:
        await self.steps.update(step_id, status="failed", finished_at=utcnow(), error=error[:1000])
        await self.session.flush()

    async def _record_step_failure(
        self,
        job_id: uuid.UUID,
        manifest_id: uuid.UUID | None,
        step: str,
        attempt: int,
        exc: Exception,
    ) -> None:
        """Зафиксировать failed step после rollback (running-запись могла откатиться)."""
        try:
            await self.steps.create(
                job_id=job_id,
                manifest_id=manifest_id,
                step=step,
                status="failed",
                attempt=attempt,
                finished_at=utcnow(),
                error=str(exc)[:1000],
            )
            await self.jobs.update(job_id, error=str(exc)[:1000], step=step)
            await self.session.commit()
        except Exception:
            await self.session.rollback()

    async def _step_completed(self, job_id: uuid.UUID, step: str) -> bool:
        return await self.steps.has_completed(job_id, step)

    # ── Traced ingestion (step-wise, resumable/idempotent) ───────────────

    async def ingest_registered_document(
        self,
        *,
        case_id: uuid.UUID,
        manifest_id: uuid.UUID,
        job_id: uuid.UUID,
        filename: str,
        data: bytes,
        document_type: str = "",
        mime_type: str = "",
        store: VectorStore | None = None,
        embeddings: EmbeddingProvider | None = None,
        actor: str = "api",
        worker_id: str = "inline",
    ) -> TracedIngestionResult:
        """Пошаговая обработка зарегистрированного manifest/job.

        Идемпотентность/resume: завершенные шаги пропускаются при повторном вызове
        (если артефакты уже сохранены). Извлечение/чанкинг при resume могут
        выполняться повторно (детерминированно) для восстановления промежуточного
        состояния, но запись артефактов идемпотентна (replace/upsert).
        """
        manifest = await self.manifests.get(manifest_id)
        if manifest is None:
            raise IngestionError("Manifest не найден")
        job = await self.jobs.get(job_id)
        if job is None:
            raise IngestionError("Job не найдена")
        attempt = max(1, int(job.attempts or 1))

        started = datetime.now(UTC)
        warnings: list[str] = []
        audit = AuditRepository(self.session)
        documents = DocumentRepository(self.session)
        embedding_provider = embeddings or get_embedding_provider()
        cfg = self.settings

        # Worker выставил lease перед вызовом; не снимаем его, иначе
        # незавершённое задание нельзя будет восстановить после сбоя.
        await self.jobs.update(
            job_id,
            status=IngestionJobStatus.RUNNING.value,
            lease_owner=worker_id,
            started_at=job.started_at or utcnow(),
            error="",
        )
        await self.session.flush()

        # 1) save_original
        original_path = manifest.storage_path or ""
        if not await self._step_completed(job_id, STEP_SAVE_ORIGINAL):
            sid = await self._begin_step(job_id, manifest_id, STEP_SAVE_ORIGINAL, attempt)
            try:
                if not original_path:
                    try:
                        original_path = save_original(
                            cfg, case_id, manifest.source_hash, filename, data
                        )
                    except (StorageError, OSError) as exc:
                        warnings.append(
                            f"{filename}: оригинал не сохранён ({str(exc)[:120]}). "
                            "Текст извлечён и доступен, но исходный файл скачать нельзя."
                        )
                        original_path = ""
                await self.manifests.update(manifest_id, storage_path=original_path or "")
                await self._complete_step(sid, job_id, details={"storage_path": original_path})
                await self.session.commit()
            except Exception as exc:
                await self.session.rollback()
                await self._record_step_failure(
                    job_id, manifest_id, STEP_SAVE_ORIGINAL, attempt, exc
                )
                raise
        else:
            # refresh if path became known
            m2 = await self.manifests.get(manifest_id)
            if m2 and m2.storage_path:
                original_path = m2.storage_path

        # 2) extract
        sid = await self._begin_step(job_id, manifest_id, STEP_EXTRACT, attempt)
        try:
            extracted = extract_text(filename, data, mime_type=mime_type, settings=cfg)
            ocr_info = extracted.metadata.get("ocr")
            await self._complete_step(
                sid,
                job_id,
                details={
                    "page_count": extracted.page_count,
                    "chars": len(extracted.text),
                    "text_source": extracted.metadata.get("text_source", "native"),
                    "has_ocr": bool(ocr_info.get("used")) if isinstance(ocr_info, dict) else False,
                    "versions": self._version_metadata(
                        extractor_version=EXTRACTOR_VERSION,
                        ocr_version=self._ocr_version(extracted) or None,
                    ),
                },
            )
            await self.session.commit()
        except ExtractionError as exc:
            await self.session.rollback()
            await self._record_step_failure(job_id, manifest_id, STEP_EXTRACT, attempt, exc)
            raise
        except Exception as exc:
            await self.session.rollback()
            await self._record_step_failure(job_id, manifest_id, STEP_EXTRACT, attempt, exc)
            raise IngestionError(str(exc)) from exc

        from app.ingestion.injection import find_injection

        injection = find_injection(extracted.text)
        if injection:
            extracted.metadata["injection"] = injection
            kinds = ", ".join(sorted({item["kind"] for item in injection}))
            warnings.append(
                f"{filename}: в тексте есть фразы, похожие на инструкции модели ({kinds}). "
                "Документ сохранён целиком, но проверьте его."
            )
        if isinstance(ocr_info, dict) and ocr_info.get("used"):
            warnings.append(
                f"{filename}: текст распознан OCR "
                f"({ocr_info.get('engine')}, {ocr_info.get('languages')}) — "
                "возможны ошибки распознавания."
            )
            for ocr_warning in list(ocr_info.get("warnings") or [])[:3]:
                warnings.append(f"{filename}: {ocr_warning}")

        resolved_type = document_type or guess_document_type(filename, extracted.text)
        chunks = chunk_text(
            extracted.text, document_id=str(uuid.uuid4()), pages=extracted.pages, settings=cfg
        )
        # temporary ids above; will rebuild with real document_id after persist step

        # 3) persist document/chunks (+ pages)
        document: CaseDocument | None = None
        if await self._step_completed(job_id, STEP_PERSIST) and manifest.case_document_id:
            document = await documents.get(manifest.case_document_id)

        if document is None:
            sid = await self._begin_step(job_id, manifest_id, STEP_PERSIST, attempt)
            try:
                existing_doc = await documents.find_by_sha256(manifest.source_hash, case_id=case_id)
                if existing_doc is not None:
                    document = existing_doc
                else:
                    document = await documents.add(
                        CaseDocument(
                            case_id=case_id,
                            filename=filename,
                            document_type=resolved_type,
                            mime_type=mime_type
                            or str(extracted.metadata.get("detected_mime_type", "")),
                            page_count=extracted.page_count,
                            text=extracted.text,
                            metadata_json={
                                **extracted.metadata,
                                "ingested_at": started.isoformat(),
                                "original_path": original_path,
                                "original_size": len(data),
                                "manifest_id": str(manifest_id),
                            },
                            sha256=manifest.source_hash,
                        )
                    )
                    await self.session.flush()

                # rebuild chunks with real document id and anchor
                chunks = chunk_text(
                    extracted.text,
                    document_id=str(document.id),
                    pages=extracted.pages,
                    settings=cfg,
                )
                chunk_rows = [
                    DocumentChunk(
                        document_id=document.id,
                        case_id=case_id,
                        chunk_index=chunk.index,
                        text=chunk.text,
                        page=chunk.page,
                        paragraph=chunk.paragraph,
                        character_start=chunk.character_start,
                        character_end=chunk.character_end,
                        anchor=chunk.anchor,
                    )
                    for chunk in chunks
                ]
                if chunk_rows:
                    await documents.replace_chunks(document.id, chunk_rows)

                page_rows = self._build_page_rows(
                    case_id=case_id,
                    manifest_id=manifest_id,
                    case_document_id=document.id,
                    extracted=extracted,
                )
                if page_rows:
                    await self.pages.replace_for_manifest(manifest_id, page_rows)

                extractor_version = EXTRACTOR_VERSION
                ocr_version = self._ocr_version(extracted)
                await self.manifests.update(
                    manifest_id,
                    case_document_id=document.id,
                    page_count=extracted.page_count,
                    extractor_version=extractor_version,
                    ocr_version=ocr_version,
                    storage_path=original_path or manifest.storage_path or "",
                    metadata_json={
                        **(manifest.metadata_json or {}),
                        "text_source": extracted.metadata.get("text_source", "native"),
                        "versions": self._version_metadata(
                            embedding_model=(manifest.embedding_model or None),
                            extractor_version=extractor_version,
                            ocr_version=ocr_version,
                        ),
                    },
                )
                await self._complete_step(
                    sid,
                    job_id,
                    details={
                        "document_id": str(document.id),
                        "chunks": len(chunks),
                        "pages": len(page_rows),
                        "versions": self._version_metadata(
                            embedding_model=(manifest.embedding_model or None),
                            extractor_version=extractor_version,
                            ocr_version=ocr_version,
                        ),
                    },
                )
                await self.session.commit()  # durable persist step
            except Exception as exc:
                await self.session.rollback()
                await self._record_step_failure(job_id, manifest_id, STEP_PERSIST, attempt, exc)
                raise
        else:
            # Resume: пересобрать chunks/pages для индекса и spans.
            chunks = chunk_text(
                extracted.text,
                document_id=str(document.id),
                pages=extracted.pages,
                settings=cfg,
            )

        # 4) index
        indexed = 0
        if not await self._step_completed(job_id, STEP_INDEX):
            sid = await self._begin_step(job_id, manifest_id, STEP_INDEX, attempt)
            try:
                if chunks and document is not None:
                    indexed = await _index_chunks(
                        document,
                        chunks,
                        resolved_type,
                        store=store or get_store(cfg),
                        embeddings=embedding_provider,
                        settings=cfg,
                        warnings=warnings,
                    )
                embedding_model = (
                    getattr(embedding_provider, "model_name", None)
                    or type(embedding_provider).__name__
                )
                current_manifest = await self.manifests.get(manifest_id)
                current_metadata = (
                    current_manifest.metadata_json if current_manifest is not None else {}
                ) or {}
                await self.manifests.update(
                    manifest_id,
                    embedding_model=str(embedding_model)[:100],
                    metadata_json={**current_metadata},
                )
                await self._complete_step(
                    sid,
                    job_id,
                    details={
                        "indexed": indexed,
                        "embedding_model": str(embedding_model),
                        "versions": self._version_metadata(
                            embedding_model=str(embedding_model),
                            extractor_version=EXTRACTOR_VERSION,
                        ),
                    },
                )
                await self.session.commit()
            except Exception as exc:
                await self.session.rollback()
                await self._record_step_failure(job_id, manifest_id, STEP_INDEX, attempt, exc)
                raise
        else:
            # best-effort: if chunks exist assume previously indexed; keep 0 if unknown
            indexed = len(chunks) if chunks else 0

        # 5) finalize (spans + statuses)
        pages_written = 0
        spans_written = 0
        if not await self._step_completed(job_id, STEP_FINALIZE):
            sid = await self._begin_step(job_id, manifest_id, STEP_FINALIZE, attempt)
            try:
                page_rows = self._build_page_rows(
                    case_id=case_id,
                    manifest_id=manifest_id,
                    case_document_id=document.id if document else None,
                    extracted=extracted,
                )
                span_rows = self._build_span_rows(
                    case_id=case_id,
                    manifest_id=manifest_id,
                    case_document_id=document.id if document else None,
                    chunks=chunks,
                )

                integrity_enabled = self._integrity_enabled(cfg)
                source_version = ""
                span_validation: dict[str, dict[str, Any]] = {}
                integrity_summary: dict[str, Any] = {"enabled": integrity_enabled}
                if integrity_enabled:
                    try:
                        source_text_hash = compute_text_hash(extracted.text or "")
                        source_version = self._source_version(
                            source_hash=manifest.source_hash,
                            document_version=getattr(manifest, "document_version", None),
                            text_hash=source_text_hash,
                            extractor_version=EXTRACTOR_VERSION,
                        )
                        span_validation = self._validate_span_rows(
                            span_rows=span_rows,
                            source_text=extracted.text,
                            source_version=source_version,
                        )
                        self._apply_integrity_to_span_rows(
                            span_rows=span_rows,
                            source_version=source_version,
                            validation_by_index=span_validation,
                        )
                        integrity_summary = {
                            "enabled": True,
                            "source_version": source_version,
                            "text_hash": source_text_hash,
                            "validated": len(span_validation),
                            "review_required": sum(
                                1
                                for v in span_validation.values()
                                if v.get("suggested_status")
                                != EvidenceFragmentStatus.SOURCE_VERIFIED.value
                            ),
                        }
                    except Exception as exc:
                        # Ошибка валидации не должна валить ingestion.
                        logger.warning(
                            "case_evidence_integrity: finalize validation failed "
                            "manifest_id=%s error_type=%s",
                            manifest_id,
                            type(exc).__name__,
                        )
                        integrity_summary = {
                            "enabled": True,
                            "error_type": type(exc).__name__,
                        }

                if page_rows:
                    pages_written = await self.pages.replace_for_manifest(manifest_id, page_rows)
                if span_rows:
                    spans_written = await self.spans.replace_for_manifest(manifest_id, span_rows)
                    # Стабильные CaseEvidenceSpan ссылки из ingestion spans.
                    with contextlib.suppress(Exception):
                        saved_spans = await self.spans.list_for_manifest(
                            manifest_id, limit=20000
                        )
                        from app.services.case_evidence_trace import (
                            dual_write_ingestion_spans,
                        )

                        span_dicts = []
                        for span in saved_spans:
                            span_dicts.append(
                                {
                                    "id": span.id,
                                    "page_id": span.page_id,
                                    "chunk_index": span.chunk_index,
                                    "page_number": span.page_number,
                                    "page_label": span.page_label,
                                    "char_start": span.char_start,
                                    "char_end": span.char_end,
                                    "quote": span.quote,
                                    "text_hash": span.text_hash,
                                    "extractor_version": span.extractor_version,
                                    "metadata_json": span.metadata_json or {},
                                }
                            )
                        await dual_write_ingestion_spans(
                            self.session,
                            case_id=case_id,
                            manifest_id=manifest_id,
                            document_id=document.id if document else None,
                            spans=span_dicts,
                            settings=cfg,
                        )
                        if integrity_enabled and span_validation:
                            try:
                                from sqlalchemy import select

                                from app.models.entities import CaseEvidenceSpan

                                result = await self.session.execute(
                                    select(CaseEvidenceSpan).where(
                                        CaseEvidenceSpan.case_id == case_id,
                                        CaseEvidenceSpan.manifest_id == manifest_id,
                                    )
                                )
                                evidence_spans = list(result.scalars().all())
                                for ev in evidence_spans:
                                    meta = dict(ev.metadata_json or {})
                                    if meta.get("source") != "ingestion_span":
                                        continue
                                    key = str(meta.get("chunk_index"))
                                    verdict = span_validation.get(key)
                                    if verdict is None:
                                        continue
                                    meta["source_version"] = source_version
                                    meta["text_hash"] = ev.text_hash
                                    meta["integrity"] = {
                                        "status": verdict.get("status"),
                                        "suggested_status": verdict.get("suggested_status"),
                                        "match_mode": verdict.get("match_mode"),
                                        "reason": verdict.get("reason"),
                                    }
                                    ev.metadata_json = meta
                                    suggested = verdict.get("suggested_status")
                                    if suggested == EvidenceFragmentStatus.SOURCE_VERIFIED.value:
                                        ev.status = EvidenceFragmentStatus.SOURCE_VERIFIED.value
                                    elif suggested in {
                                        EvidenceFragmentStatus.REVIEW_REQUIRED.value,
                                        EvidenceFragmentStatus.SOURCE_UNAVAILABLE.value,
                                    }:
                                        ev.status = suggested
                                    else:
                                        ev.status = EvidenceFragmentStatus.REVIEW_REQUIRED.value
                                await self.session.flush()
                            except Exception as exc:
                                logger.warning(
                                    "case_evidence_integrity: failed to apply status "
                                    "manifest_id=%s error_type=%s",
                                    manifest_id,
                                    type(exc).__name__,
                                )

                result_payload = {
                    "document_id": str(document.id) if document else None,
                    "chunk_count": len(chunks),
                    "indexed_count": indexed,
                    "sha256": manifest.source_hash,
                    "pages": pages_written,
                    "spans": spans_written,
                    "versions": self._version_metadata(
                        embedding_model=getattr(embedding_provider, "model_name", None)
                        or type(embedding_provider).__name__,
                        extractor_version=EXTRACTOR_VERSION,
                        ocr_version=self._ocr_version(extracted),
                    ),
                }
                if integrity_enabled:
                    result_payload["integrity"] = integrity_summary
                mcur = await self.manifests.get(manifest_id)
                mmeta = dict((mcur.metadata_json if mcur else {}) or {})
                mmeta["versions"] = result_payload["versions"]
                if integrity_enabled and source_version:
                    mmeta["source_version"] = source_version
                    mmeta["text_hash"] = integrity_summary.get("text_hash", "")
                await self.manifests.update(
                    manifest_id,
                    case_document_id=document.id if document else None,
                    status=DocumentManifestStatus.COMPLETED.value,
                    page_count=extracted.page_count,
                    error="",
                    metadata_json=mmeta,
                )
                await self.jobs.update(
                    job_id,
                    status=IngestionJobStatus.COMPLETED.value,
                    step="completed",
                    finished_at=utcnow(),
                    lease_owner="",
                    lease_until=None,
                    error="",
                    result=result_payload,
                )
                await self._complete_step(sid, job_id, details=result_payload)
                await self.session.commit()
            except Exception as exc:
                await self.session.rollback()
                await self._record_step_failure(job_id, manifest_id, STEP_FINALIZE, attempt, exc)
                raise
        else:
            # ensure counts/status available on idempotent re-run of completed job
            pages_written = len(await self.pages.list_for_manifest(manifest_id))
            spans_written = len(await self.spans.list_for_manifest(manifest_id, limit=20000))
            mcur = await self.manifests.get(manifest_id)
            result_payload = {
                "document_id": str(document.id)
                if document
                else (str(mcur.case_document_id) if mcur and mcur.case_document_id else None),
                "chunk_count": len(chunks),
                "indexed_count": indexed,
                "sha256": manifest.source_hash,
                "pages": pages_written,
                "spans": spans_written,
                "versions": self._version_metadata(
                    embedding_model=getattr(embedding_provider, "model_name", None)
                    or type(embedding_provider).__name__,
                    extractor_version=EXTRACTOR_VERSION,
                    ocr_version=self._ocr_version(extracted),
                ),
            }
            if mcur and mcur.status != DocumentManifestStatus.COMPLETED.value:
                mmeta = dict(mcur.metadata_json or {})
                mmeta["versions"] = result_payload["versions"]
                await self.manifests.update(
                    manifest_id,
                    status=DocumentManifestStatus.COMPLETED.value,
                    page_count=extracted.page_count,
                    case_document_id=document.id if document else mcur.case_document_id,
                    error="",
                    metadata_json=mmeta,
                )
            await self.jobs.update(
                job_id,
                status=IngestionJobStatus.COMPLETED.value,
                step="completed",
                finished_at=job.finished_at or utcnow(),
                lease_owner="",
                lease_until=None,
                error="",
                result=result_payload,
            )
            await self.session.commit()

        await audit.log(
            "document.ingested_traced",
            case_id=case_id,
            actor=actor,
            document_id=str(document.id) if document else "",
            filename=filename,
            manifest_id=str(manifest_id),
            job_id=str(job_id),
            chunks=len(chunks),
            indexed=indexed,
            warnings=len(warnings),
            extractor_version=EXTRACTOR_VERSION,
            ocr_version=self._ocr_version(extracted),
            embedding_model=getattr(embedding_provider, "model_name", None)
            or type(embedding_provider).__name__,
        )

        return TracedIngestionResult(
            document_id=document.id if document else manifest_id,
            filename=filename,
            sha256=manifest.source_hash,
            document_type=resolved_type,
            page_count=extracted.page_count,
            character_count=len(extracted.text),
            chunk_count=len(chunks),
            indexed_count=indexed,
            embedding_status=embedding_provider.status.value,
            warnings=warnings,
            chunks=chunks,
            took_ms=int((datetime.now(UTC) - started).total_seconds() * 1000),
            manifest_id=manifest_id,
            job_id=job_id,
            pages_written=pages_written,
            spans_written=spans_written,
            step_results={
                "versions": self._version_metadata(
                    embedding_model=getattr(embedding_provider, "model_name", None)
                    or type(embedding_provider).__name__,
                    extractor_version=EXTRACTOR_VERSION,
                    ocr_version=self._ocr_version(extracted),
                )
            },
        )

    async def process_job(
        self,
        job_id: uuid.UUID,
        *,
        data: bytes | None = None,
        worker_id: str = "worker",
        store: VectorStore | None = None,
        embeddings: EmbeddingProvider | None = None,
        lease_seconds: int = 120,
    ) -> TracedIngestionResult | None:
        """Обработать/возобновить job по id.

        Если `data` не переданы, исходные байты читаются из blob/storage ref
        (`manifest.storage_path`), что позволяет worker-loop работать без HTTP.
        """
        job = await self.jobs.get(job_id)
        if job is None:
            return None
        if job.manifest_id is None:
            return None
        manifest = await self.manifests.get(job.manifest_id)
        if manifest is None:
            return None

        job_id_val = job.id
        manifest_id_val = manifest.id
        case_id_val = manifest.case_id
        payload = dict(job.payload or {})
        filename = str(payload.get("filename") or manifest.original_filename or "document")
        media_type = str(payload.get("media_type") or manifest.media_type or "")

        # Гарантируем lease/ownership при worker-обработке (и при resume после claim).
        await self.jobs.update(
            job_id_val,
            status=IngestionJobStatus.RUNNING.value,
            lease_owner=worker_id,
            lease_until=None,
            error="",
        )
        await self.jobs.renew_lease(job_id_val, worker_id=worker_id, lease_seconds=lease_seconds)
        await self.session.commit()

        try:
            if data is None:
                data = self.load_manifest_bytes(manifest)
            # Зафиксируем blob ref в payload, если известен.
            if manifest.storage_path and payload.get("storage_path") != manifest.storage_path:
                payload["storage_path"] = manifest.storage_path
                await self.jobs.update(job_id_val, payload=payload)
                await self.session.commit()

            return await self.ingest_registered_document(
                case_id=case_id_val,
                manifest_id=manifest_id_val,
                job_id=job_id_val,
                filename=filename,
                data=data,
                mime_type=media_type,
                store=store,
                embeddings=embeddings,
                actor="worker",
                worker_id=worker_id,
            )
        except Exception as exc:
            # После rollback в шагах объекты сессии могут быть expired; перечитываем по id.
            fresh_job = await self.jobs.get(job_id_val)
            fresh_manifest = await self.manifests.get(manifest_id_val)
            if fresh_job is not None and fresh_manifest is not None:
                await self._handle_job_exception(fresh_job, fresh_manifest, exc)
            raise

    async def _handle_job_exception(
        self, job: DocumentIngestionJob, manifest: DocumentManifest, exc: Exception
    ) -> None:
        err = str(exc)[:1000]
        attempts = int(job.attempts or 0)
        max_attempts = int(
            job.max_attempts or getattr(self.settings, "case_ingest_retry_limit", 3) or 3
        )
        if attempts < max_attempts and not isinstance(exc, IngestionError):
            await self.jobs.schedule_retry(
                job.id,
                error=err,
                backoff_seconds=self._backoff_seconds(attempts),
                max_attempts=max_attempts,
            )
            await self.manifests.update(
                manifest.id, status=DocumentManifestStatus.QUEUED.value, error=err
            )
            await self.session.commit()
            return
        await self.jobs.update(
            job.id,
            status=IngestionJobStatus.FAILED.value,
            finished_at=utcnow(),
            lease_owner="",
            lease_until=None,
            error=err,
            step="failed",
        )
        await self.manifests.update(
            manifest.id, status=DocumentManifestStatus.FAILED.value, error=err
        )
        await self.session.commit()

    # ── Builders (pages/spans) ───────────────────────────────────────────

    @staticmethod
    def _ocr_version(extracted: ExtractedDocument) -> str:
        meta = extracted.metadata or {}
        ocr = meta.get("ocr") if isinstance(meta, dict) else None
        if not isinstance(ocr, dict) or not ocr.get("used"):
            return ""
        engine = str(ocr.get("engine") or "ocr")
        langs = str(ocr.get("languages") or "")
        dpi = str(ocr.get("dpi") or "")
        parts = [engine]
        if langs:
            parts.append(langs)
        if dpi:
            parts.append(f"dpi{dpi}")
        return ":".join(parts)

    @classmethod
    def _version_metadata(
        cls,
        *,
        embedding_model: str | None = None,
        extractor_version: str | None = None,
        ocr_version: str | None = None,
    ) -> dict[str, str]:
        versions = {
            "pipeline": PIPELINE_VERSION,
            "extractor": extractor_version or EXTRACTOR_VERSION,
            "chunker": CHUNKER_VERSION,
            "provenance": PROVENANCE_VERSION,
        }
        if ocr_version:
            versions["ocr"] = ocr_version
        if embedding_model:
            versions["embedding_model"] = str(embedding_model)
        return versions

    @classmethod
    def _page_offsets_map(cls, extracted: ExtractedDocument) -> dict[int, tuple[int, int]]:
        pages = extracted.pages or []
        offsets = list(getattr(extracted, "page_offsets", []) or [])
        if not pages:
            return {}
        # 1) Prefer explicit offsets if aligned by index.
        if offsets and len(offsets) == len(pages):
            result: dict[int, tuple[int, int]] = {}
            for i, page in enumerate(pages):
                start = int(offsets[i])
                end = start + len(page.text or "")
                result[int(page.number)] = (max(0, start), max(start, end))
            return result
        # 2) Fallback: derive by sequential search/join logic in full text.
        result = {}
        cursor = 0
        full = extracted.text or ""
        for i, page in enumerate(pages):
            text = page.text or ""
            if not text:
                result[int(page.number)] = (cursor, cursor)
                continue
            probe = text[:120]
            pos = full.find(probe, cursor)
            if pos < 0:
                pos = cursor
            start = pos
            end = pos + len(text)
            result[int(page.number)] = (start, end)
            cursor = end + (2 if i < len(pages) - 1 else 0)
        return result

    @classmethod
    def _ocr_page_confidence_map(cls, extracted: ExtractedDocument) -> dict[int, float | None]:
        meta = extracted.metadata or {}
        ocr = meta.get("ocr") if isinstance(meta, dict) else None
        if not isinstance(ocr, dict):
            return {}
        pages = ocr.get("pages")
        if not isinstance(pages, list):
            return {}
        out: dict[int, float | None] = {}
        for item in pages:
            if not isinstance(item, dict):
                continue
            with contextlib.suppress(TypeError, ValueError):
                page_value = item.get("page")
                if page_value is None:
                    continue
                pno = int(page_value)
                conf = item.get("confidence")
                out[pno] = float(conf) if isinstance(conf, (int, float)) else None
        return out

    @staticmethod
    def _integrity_enabled(settings: Settings) -> bool:
        return bool(getattr(settings, "case_evidence_integrity_enabled", False))

    @staticmethod
    def _source_version(
        *,
        source_hash: str,
        document_version: int | None,
        text_hash: str,
        extractor_version: str,
    ) -> str:
        dv = document_version if document_version is not None else 0
        return (
            f"sha256:{source_hash}"
            f"|dv:{dv}"
            f"|th:{text_hash}"
            f"|ev:{extractor_version}"
            f"|norm:{NORMALIZATION_VERSION}"
        )

    def _validate_span_rows(
        self,
        *,
        span_rows: list[dict[str, Any]],
        source_text: str | None,
        source_version: str,
    ) -> dict[str, dict[str, Any]]:
        """Валидация spans; возвращает карту chunk_index -> результат.

        Не выбрасывает исключения: ошибка на конкретном span помечает его как
        REVIEW_REQUIRED и логируется без quote/текста документа.
        """
        results: dict[str, dict[str, Any]] = {}
        for row in span_rows:
            chunk_index = row.get("chunk_index")
            key = str(chunk_index)
            try:
                fragment = FragmentInput(
                    quote=str(row.get("quote") or ""),
                    char_start=row.get("char_start"),
                    char_end=row.get("char_end"),
                    text_hash=row.get("text_hash"),
                    source_version=source_version,
                )
                verdict = validate_fragment(
                    fragment,
                    source_text=source_text,
                    source_version=source_version,
                    expected_version=source_version,
                )
                results[key] = {
                    "ok": verdict.ok,
                    "status": verdict.status.value,
                    "reason": verdict.reason,
                    "suggested_status": verdict.suggested_fragment_status.value,
                    "match_mode": verdict.match_mode,
                }
                if verdict.suggested_fragment_status != EvidenceFragmentStatus.SOURCE_VERIFIED:
                    logger.warning(
                        "case_evidence_integrity: span needs review "
                        "chunk_index=%s status=%s reason=%s",
                        chunk_index,
                        verdict.status.value,
                        verdict.reason,
                    )
            except Exception as exc:
                results[key] = {
                    "ok": False,
                    "status": "VALIDATION_ERROR",
                    "reason": type(exc).__name__,
                    "suggested_status": EvidenceFragmentStatus.REVIEW_REQUIRED.value,
                    "match_mode": "absent",
                }
                logger.warning(
                    "case_evidence_integrity: validation error chunk_index=%s error_type=%s",
                    chunk_index,
                    type(exc).__name__,
                )
        return results

    def _apply_integrity_to_span_rows(
        self,
        *,
        span_rows: list[dict[str, Any]],
        source_version: str,
        validation_by_index: dict[str, dict[str, Any]],
    ) -> None:
        for row in span_rows:
            meta = dict(row.get("metadata_json") or {})
            meta["source_version"] = source_version
            meta["text_hash"] = row.get("text_hash")
            key = str(row.get("chunk_index"))
            verdict = validation_by_index.get(key)
            if verdict is not None:
                meta["integrity"] = {
                    "status": verdict.get("status"),
                    "suggested_status": verdict.get("suggested_status"),
                    "match_mode": verdict.get("match_mode"),
                    "reason": verdict.get("reason"),
                }
            row["metadata_json"] = meta

    @classmethod
    def _build_page_rows(
        cls,
        *,
        case_id: uuid.UUID,
        manifest_id: uuid.UUID,
        case_document_id: uuid.UUID | None,
        extracted: ExtractedDocument,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        pages = extracted.pages or []
        text_source = str((extracted.metadata or {}).get("text_source", "native"))
        offset_map = cls._page_offsets_map(extracted)
        ocr_conf_map = cls._ocr_page_confidence_map(extracted)
        versions = cls._version_metadata(
            extractor_version=EXTRACTOR_VERSION, ocr_version=cls._ocr_version(extracted)
        )

        if not pages:
            text = extracted.text or ""
            rows.append(
                {
                    "case_id": case_id,
                    "manifest_id": manifest_id,
                    "case_document_id": case_document_id,
                    "page_number": 1,
                    "page_label": "1",
                    "text": text,
                    "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "extraction_method": text_source,
                    "ocr_confidence": None,
                    "needs_review": bool((extracted.metadata or {}).get("injection")),
                    "metadata_json": {
                        "char_start": 0,
                        "char_end": len(text),
                        "offsets_available": True,
                        "bbox_available": False,
                        "versions": versions,
                    },
                }
            )
            return rows

        for idx, p in enumerate(pages, start=1):
            text = p.text or ""
            page_no = int(getattr(p, "number", 0) or idx)
            start_end = offset_map.get(page_no)
            char_start = start_end[0] if start_end else None
            char_end = start_end[1] if start_end else None
            ocr_conf = ocr_conf_map.get(page_no)
            meta = {
                "char_start": char_start,
                "char_end": char_end,
                "offsets_available": char_start is not None and char_end is not None,
                "bbox_available": False,
                "ocr_confidence": ocr_conf,
                "versions": versions,
            }
            rows.append(
                {
                    "case_id": case_id,
                    "manifest_id": manifest_id,
                    "case_document_id": case_document_id,
                    "page_number": page_no,
                    "page_label": str(getattr(p, "number", page_no)),
                    "text": text,
                    "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "extraction_method": text_source,
                    "ocr_confidence": ocr_conf,
                    "needs_review": bool((extracted.metadata or {}).get("injection")),
                    "metadata_json": meta,
                }
            )
        return rows

    @classmethod
    def _build_span_rows(
        cls,
        *,
        case_id: uuid.UUID,
        manifest_id: uuid.UUID,
        case_document_id: uuid.UUID | None,
        chunks: list[Chunk],
        extractor_version: str = SPAN_EXTRACTOR_VERSION,
    ) -> list[dict[str, Any]]:
        spans: list[dict[str, Any]] = []
        for idx, chunk in enumerate(chunks or []):
            text = getattr(chunk, "text", "") or ""
            char_start = getattr(chunk, "character_start", None)
            char_end = getattr(chunk, "character_end", None)
            bbox = getattr(chunk, "bbox", None) if hasattr(chunk, "bbox") else None
            spans.append(
                {
                    "case_id": case_id,
                    "manifest_id": manifest_id,
                    "case_document_id": case_document_id,
                    "chunk_index": idx,
                    "page_number": getattr(chunk, "page", None),
                    "page_label": str(getattr(chunk, "page", "") or ""),
                    "char_start": char_start,
                    "char_end": char_end,
                    "bbox": bbox,  # если недоступно в экстракторе — остается null
                    "quote": text[:2000],
                    "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "extractor_version": extractor_version,
                    "metadata_json": {
                        "anchor": getattr(chunk, "anchor", ""),
                        "section": getattr(chunk, "section", ""),
                        "paragraph": getattr(chunk, "paragraph", None),
                        "offsets_available": char_start is not None and char_end is not None,
                        "bbox_available": bbox is not None,
                        "versions": {
                            "extractor": EXTRACTOR_VERSION,
                            "chunker": CHUNKER_VERSION,
                            "provenance": PROVENANCE_VERSION,
                        },
                    },
                }
            )
        return spans

    # ── Compatibility helpers (old finalize path still usable) ───────────

    async def finalize_success(
        self,
        *,
        manifest_id: uuid.UUID,
        job_id: uuid.UUID | None,
        case_document_id: uuid.UUID | None,
        page_count: int | None = None,
        spans: list[dict[str, Any]] | None = None,
        pages: list[dict[str, Any]] | None = None,
        result: dict[str, Any] | None = None,
        storage_path: str | None = None,
    ) -> None:
        now = utcnow()
        values: dict[str, Any] = {
            "case_document_id": case_document_id,
            "status": DocumentManifestStatus.COMPLETED.value,
            "page_count": page_count,
            "error": "",
        }
        if storage_path is not None:
            values["storage_path"] = storage_path
        await self.manifests.update(manifest_id, **values)
        if pages:
            await self.pages.replace_for_manifest(manifest_id, pages)
        if spans:
            await self.spans.replace_for_manifest(manifest_id, spans)
        if job_id is not None:
            await self.jobs.update(
                job_id,
                status=IngestionJobStatus.COMPLETED.value,
                step="completed",
                finished_at=now,
                error="",
                result=result or {},
            )
            await self.steps.create(
                job_id=job_id,
                manifest_id=manifest_id,
                step=STEP_FINALIZE,
                status="completed",
                attempt=1,
                finished_at=now,
                details=result or {},
            )
        await self.session.commit()

    async def finalize_failure(
        self,
        *,
        manifest_id: uuid.UUID,
        job_id: uuid.UUID | None,
        error: str,
    ) -> None:
        now = utcnow()
        await self.manifests.update(
            manifest_id,
            status=DocumentManifestStatus.FAILED.value,
            error=error[:1000],
        )
        if job_id is not None:
            await self.jobs.update(
                job_id,
                status=IngestionJobStatus.FAILED.value,
                step="failed",
                finished_at=now,
                error=error[:1000],
            )
            await self.steps.create(
                job_id=job_id,
                manifest_id=manifest_id,
                step="failed",
                status="failed",
                attempt=1,
                finished_at=now,
                error=error[:1000],
            )
        await self.session.commit()
