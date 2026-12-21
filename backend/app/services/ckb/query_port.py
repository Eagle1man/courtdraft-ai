"""Read-only DB-backed CKB query port for shadow EvidencePack adapter.

Uses CkbRepository/CkbQueryService semantics (published/current snapshot, case scope)
but returns a rich projection suitable for evidencepack_adapter. No writes.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.ckb_repository import CkbNotFoundError, CkbRepository
from app.services.ckb.publisher import CkbPublishError, CkbWikiPublisher
from app.services.ckb.query_service import CkbQueryAccessDenied, CkbQueryError


def _clean_case_id(case_id: str | uuid.UUID | None) -> uuid.UUID:
    if case_id is None:
        raise CkbQueryAccessDenied("case_id is required")
    if isinstance(case_id, uuid.UUID):
        return case_id
    try:
        return uuid.UUID(str(case_id).strip())
    except (ValueError, AttributeError) as exc:
        raise CkbQueryAccessDenied("case_id must be UUID") from exc


def _clean_optional_uuid(value: str | uuid.UUID | None, *, field: str) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return uuid.UUID(text)
    except ValueError as exc:
        raise CkbQueryError(f"{field} must be UUID") from exc


class RepositoryCkbQueryPort:
    """Read-only async query port over CkbRepository/DB.

    The port is case-scoped and exposes only published/current snapshot data.
    It performs no mutations and no staging access.
    """

    def __init__(self, *, session: AsyncSession, publisher: CkbWikiPublisher | None = None) -> None:
        self._session = session
        self._publisher = publisher

    async def query_records(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        case_uuid = _clean_case_id(case_id)
        requested_version = _clean_optional_uuid(version, field="version")
        repo = CkbRepository(self._session)

        if requested_version is None:
            wiki_version = await repo.get_current_published_wiki_version(case_uuid)
            if wiki_version is None:
                raise CkbNotFoundError("published wiki version not found")
        else:
            wiki_version = await repo.get_wiki_version(case_uuid, requested_version)
            if wiki_version is None:
                raise CkbNotFoundError("wiki version not found for case")
            if wiki_version.publication_status != "published":
                raise CkbQueryAccessDenied("requested wiki version is not published")

        self._verify_manifest_matches(case_uuid=case_uuid, wiki_version=wiki_version)

        assertions = await repo.list_assertions(case_uuid)
        events = await repo.list_events(case_uuid)
        contradictions = await repo.list_contradictions(case_uuid)
        questions = await repo.list_questions(case_uuid)
        source_spans = await repo.list_source_spans(case_uuid)

        return {
            "case_id": str(case_uuid),
            "wiki_version_id": str(wiki_version.id),
            "build_id": str(wiki_version.wiki_build_id),
            "publication_status": wiki_version.publication_status,
            "is_current": bool(wiki_version.is_current),
            "snapshot_path": wiki_version.snapshot_path,
            "manifest_sha256": wiki_version.manifest_sha256,
            "input_snapshot_hash": wiki_version.input_snapshot_hash,
            "question": question,
            "source_spans": [self._span_payload(span, case_uuid) for span in source_spans],
            "assertions": [
                self._assertion_payload(assertion, case_uuid, wiki_version_id=wiki_version.id)
                for assertion in assertions
            ],
            "events": [self._event_payload(event, case_uuid) for event in events],
            "contradictions": [
                self._contradiction_payload(item, case_uuid) for item in contradictions
            ],
            "questions": [self._question_payload(item, case_uuid) for item in questions],
            "provenance": {
                "source": "ckb_repository",
                "case_id": str(case_uuid),
                "wiki_version_id": str(wiki_version.id),
                "build_id": str(wiki_version.wiki_build_id),
                "publication_status": wiki_version.publication_status,
                "is_current": bool(wiki_version.is_current),
                "read_only": True,
            },
        }

    def _verify_manifest_matches(self, *, case_uuid: uuid.UUID, wiki_version: Any) -> None:
        snapshot_path = str(wiki_version.snapshot_path or "").replace("\\", "/")
        if snapshot_path.startswith(".staging/") or "/.staging/" in snapshot_path:
            raise CkbQueryAccessDenied("staging snapshot access is forbidden")
        if self._publisher is None:
            return
        manifest = self._publisher.read_published_manifest(case_id=str(case_uuid))
        if manifest is None:
            raise CkbNotFoundError("published manifest not found")
        manifest_version_id = str(manifest.get("wiki_version_id") or "")
        if manifest_version_id != str(wiki_version.id):
            raise CkbPublishError("published manifest does not match DB current version")

    @staticmethod
    def _span_payload(span: Any, case_id: uuid.UUID) -> dict[str, Any]:
        return {
            "case_id": str(case_id),
            "source_span_id": str(span.id),
            "document_id": str(span.document_id),
            "document_version_id": str(span.document_version_id),
            "canonical_text_version": span.canonical_text_version,
            "page_no": span.page_no,
            "paragraph_no": span.paragraph_no,
            "char_start": span.char_start,
            "char_end": span.char_end,
            "quote_exact": span.quote_exact,
            "quote_normalized": span.quote_normalized,
            "quote_sha256": span.quote_sha256,
            "validation_status": span.validation_status,
            "anchor_confidence": span.anchor_confidence,
            "locator_hash": span.locator_hash,
            "validator": span.validator,
            "validated_at": span.validated_at.isoformat() if span.validated_at else None,
            "source_type": span.source_kind,
            "provenance": {
                "source": "ckb_source_span",
                "case_id": str(case_id),
                "document_id": str(span.document_id),
                "document_version_id": str(span.document_version_id),
                "source_span_id": str(span.id),
                "validation_status": span.validation_status,
            },
        }

    @staticmethod
    def _assertion_payload(
        assertion: Any,
        case_id: uuid.UUID,
        *,
        wiki_version_id: uuid.UUID,
    ) -> dict[str, Any]:
        return {
            "case_id": str(case_id),
            "assertion_id": str(assertion.id),
            "assertion_type": assertion.assertion_type,
            "subject": assertion.subject,
            "predicate": assertion.predicate,
            "object": assertion.object,
            "text": " ".join(
                part
                for part in [assertion.subject, assertion.predicate, assertion.object]
                if isinstance(part, str) and part.strip()
            ).strip(),
            "review_status": assertion.review_status,
            "verification_status": assertion.verification_status,
            "truth_status": assertion.truth_status,
            "confidence": assertion.confidence,
            "event_id": str(assertion.event_id) if assertion.event_id else None,
            "source_evidence_ids": [str(x) for x in (assertion.source_evidence_ids or [])],
            "source_span_ids": [str(x) for x in (assertion.source_evidence_ids or [])],
            "wiki_version_id": str(wiki_version_id),
            "provenance": {
                "source": "ckb_assertion",
                "case_id": str(case_id),
                "assertion_id": str(assertion.id),
                "review_status": assertion.review_status,
                "verification_status": assertion.verification_status,
                "truth_status": assertion.truth_status,
                **(assertion.provenance_json or {}),
            },
        }

    @staticmethod
    def _event_payload(event: Any, case_id: uuid.UUID) -> dict[str, Any]:
        return {
            "case_id": str(case_id),
            "event_id": str(event.id),
            "title": event.title,
            "event_type": event.event_type,
            "status": event.status,
            "review_status": event.review_status,
            "lifecycle_status": event.lifecycle_status,
            "time_start": event.time_start.isoformat() if event.time_start else None,
            "time_end": event.time_end.isoformat() if event.time_end else None,
            "time_label": event.time_label,
            "time_precision": event.time_precision,
            "provenance": {
                "source": "ckb_event",
                "case_id": str(case_id),
                "event_id": str(event.id),
                **(event.provenance_json or {}),
            },
        }

    @staticmethod
    def _contradiction_payload(item: Any, case_id: uuid.UUID) -> dict[str, Any]:
        return {
            "case_id": str(case_id),
            "contradiction_id": str(item.id),
            "contradiction_type": item.contradiction_type,
            "status": item.status,
            "severity": item.severity,
            "resolution_status": item.resolution_status,
            "left_assertion_id": str(item.left_assertion_id) if item.left_assertion_id else None,
            "right_assertion_id": str(item.right_assertion_id) if item.right_assertion_id else None,
            "left_event_id": str(item.left_event_id) if item.left_event_id else None,
            "right_event_id": str(item.right_event_id) if item.right_event_id else None,
            "resolution_note": item.resolution_note,
            "provenance": {
                "source": "ckb_contradiction",
                "case_id": str(case_id),
                "contradiction_id": str(item.id),
                **(item.provenance_json or {}),
            },
        }

    @staticmethod
    def _question_payload(item: Any, case_id: uuid.UUID) -> dict[str, Any]:
        return {
            "case_id": str(case_id),
            "question_id": str(item.id),
            "question_type": item.question_type,
            "status": item.status,
            "priority": item.priority,
            "question_text": item.question_text,
            "build_id": str(item.build_id) if item.build_id else None,
            "related_assertion_ids": [str(x) for x in (item.related_assertion_ids or [])],
            "related_event_ids": [str(x) for x in (item.related_event_ids or [])],
            "related_source_span_ids": [str(x) for x in (item.related_source_span_ids or [])],
            "provenance": {
                "source": "ckb_question",
                "case_id": str(case_id),
                "question_id": str(item.id),
            },
        }
