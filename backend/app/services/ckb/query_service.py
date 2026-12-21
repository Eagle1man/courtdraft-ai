"""Read-only query service для опубликованных CKB snapshot.

Ограничения:
- только published snapshot / DB projection;
- требует case_id;
- отклоняет cross-case доступ (все запросы фильтруются по case_id);
- возвращает IDs/evidence refs/statuses, без side effects;
- не читает staging.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.ckb_repository import CkbNotFoundError, CkbRepository
from app.services.ckb.publisher import CkbPublishError, CkbWikiPublisher


class CkbQueryError(ValueError):
    """Ошибка read-only CKB query."""


class CkbQueryAccessDenied(CkbQueryError):  # noqa: N818
    """Запрос отклонён (case scope / cross-case / not published)."""


@dataclass(frozen=True, slots=True)
class CkbPublishedSnapshotRef:
    case_id: str
    wiki_version_id: str
    build_id: str
    publication_status: str
    is_current: bool
    snapshot_path: str
    manifest_sha256: str
    input_snapshot_hash: str


class CkbQueryService:
    def __init__(self, *, storage_root: Path) -> None:
        self._publisher = CkbWikiPublisher(storage_root=storage_root)

    def _require_case_id(self, case_id: uuid.UUID | str | None) -> uuid.UUID:
        if case_id is None:
            raise CkbQueryAccessDenied("case_id is required")
        if isinstance(case_id, uuid.UUID):
            return case_id
        try:
            return uuid.UUID(str(case_id))
        except ValueError as exc:
            raise CkbQueryAccessDenied("case_id must be UUID") from exc

    def _reject_staging_path(self, case_id: str, rel_path: str) -> None:
        # Published manifest may reference only snapshot paths; staging запрещён.
        normalized = rel_path.replace("\\", "/")
        if normalized.startswith(".staging/") or "/.staging/" in normalized:
            raise CkbQueryAccessDenied("staging snapshot access is forbidden")

    async def get_published_snapshot(
        self,
        session: AsyncSession,
        *,
        case_id: uuid.UUID | str,
        wiki_version_id: uuid.UUID | str | None = None,
    ) -> CkbPublishedSnapshotRef:
        case_uuid = self._require_case_id(case_id)
        repo = CkbRepository(session)
        if wiki_version_id is None:
            version = await repo.get_current_published_wiki_version(case_uuid)
            if version is None:
                raise CkbNotFoundError("published wiki version not found")
        else:
            try:
                version_uuid = uuid.UUID(str(wiki_version_id))
            except ValueError as exc:
                raise CkbQueryError("wiki_version_id must be UUID") from exc
            version = await repo.get_wiki_version(case_uuid, version_uuid)
            if version is None:
                # Не раскрываем существование версии в другом case.
                raise CkbNotFoundError("wiki version not found for case")
            if version.publication_status != "published":
                raise CkbQueryAccessDenied("requested wiki version is not published")

        self._reject_staging_path(str(case_uuid), version.snapshot_path)
        manifest = self._publisher.read_published_manifest(case_id=str(case_uuid))
        if manifest is None:
            raise CkbNotFoundError("published manifest not found")
        manifest_version_id = str(manifest.get("wiki_version_id") or "")
        if manifest_version_id != str(version.id):
            # FS CURRENT/manifest и DB current расходятся — fail closed.
            raise CkbPublishError("published manifest does not match DB current version")

        return CkbPublishedSnapshotRef(
            case_id=str(case_uuid),
            wiki_version_id=str(version.id),
            build_id=str(version.wiki_build_id),
            publication_status=version.publication_status,
            is_current=bool(version.is_current),
            snapshot_path=version.snapshot_path,
            manifest_sha256=version.manifest_sha256,
            input_snapshot_hash=version.input_snapshot_hash,
        )

    async def query_published(
        self,
        session: AsyncSession,
        *,
        case_id: uuid.UUID | str,
        wiki_version_id: uuid.UUID | str | None = None,
        include: set[str] | None = None,
    ) -> dict[str, Any]:
        """Возвращает read-only projection опубликованного snapshot."""

        snapshot = await self.get_published_snapshot(
            session, case_id=case_id, wiki_version_id=wiki_version_id
        )
        case_uuid = uuid.UUID(snapshot.case_id)
        repo = CkbRepository(session)

        include_all = not include
        payload: dict[str, Any] = {
            "case_id": snapshot.case_id,
            "wiki_version_id": snapshot.wiki_version_id,
            "build_id": snapshot.build_id,
            "publication_status": snapshot.publication_status,
            "is_current": snapshot.is_current,
            "snapshot_path": snapshot.snapshot_path,
            "manifest_sha256": snapshot.manifest_sha256,
            "input_snapshot_hash": snapshot.input_snapshot_hash,
        }

        def want(name: str) -> bool:
            return include_all or (include is not None and name in include)

        if want("assertions"):
            assertions = await repo.list_assertions(case_uuid)
            payload["assertions"] = [
                {
                    "assertion_id": str(a.id),
                    "assertion_type": a.assertion_type,
                    "review_status": a.review_status,
                    "verification_status": a.verification_status,
                    "truth_status": a.truth_status,
                    "event_id": str(a.event_id) if a.event_id else None,
                    "source_evidence_ids": [str(x) for x in (a.source_evidence_ids or [])],
                }
                for a in assertions
            ]

        if want("events"):
            events = await repo.list_events(case_uuid)
            payload["events"] = [
                {
                    "event_id": str(e.id),
                    "event_type": e.event_type,
                    "status": e.status,
                    "review_status": e.review_status,
                    "lifecycle_status": e.lifecycle_status,
                    "time_label": e.time_label,
                    "time_precision": e.time_precision,
                }
                for e in events
            ]

        if want("entities"):
            entities = await repo.list_entities(case_uuid)
            payload["entities"] = [
                {
                    "entity_id": str(e.id),
                    "entity_type": e.entity_type,
                    "canonical_name": e.canonical_name,
                    "status": e.status,
                }
                for e in entities
            ]

        if want("contradictions"):
            contradictions = await repo.list_contradictions(case_uuid)
            payload["contradictions"] = [
                {
                    "contradiction_id": str(c.id),
                    "contradiction_type": c.contradiction_type,
                    "status": c.status,
                    "severity": c.severity,
                    "resolution_status": c.resolution_status,
                    "left_assertion_id": str(c.left_assertion_id) if c.left_assertion_id else None,
                    "right_assertion_id": (
                        str(c.right_assertion_id) if c.right_assertion_id else None
                    ),
                }
                for c in contradictions
            ]

        if want("questions"):
            questions = await repo.list_questions(case_uuid)
            payload["questions"] = [
                {
                    "question_id": str(q.id),
                    "question_type": q.question_type,
                    "status": q.status,
                    "priority": q.priority,
                    "build_id": str(q.build_id) if q.build_id else None,
                }
                for q in questions
            ]

        if want("source_spans"):
            spans = await repo.list_source_spans(case_uuid)
            payload["source_spans"] = [
                {
                    "source_span_id": str(s.id),
                    "document_id": str(s.document_id),
                    "document_version_id": str(s.document_version_id),
                    "page_no": s.page_no,
                    "char_start": s.char_start,
                    "char_end": s.char_end,
                    "validation_status": s.validation_status,
                    "anchor_confidence": s.anchor_confidence,
                    "quote_sha256": s.quote_sha256,
                }
                for s in spans
            ]

        return payload
