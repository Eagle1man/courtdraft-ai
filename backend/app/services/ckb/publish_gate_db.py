"""DB-level CKB publish gate (read-only, fail-closed).

Проверяет инварианты публикации по данным в БД. Не меняет состояние, не публикует.
Используется как caller-side gate до/вместо in-memory snapshot gate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.ckb_repository import CkbRepository
from app.models.ckb import (
    CkbAssertion,
    CkbAssertionEvidenceLink,
    CkbBuildRun,
    CkbContradiction,
    CkbDocumentVersion,
    CkbEntity,
    CkbEntityMention,
    CkbEvent,
    CkbEventIdentityDecision,
    CkbEventMention,
    CkbQuestion,
    CkbQuestionStatus,
    CkbSourceSpan,
    CkbSourceSpanValidationStatus,
    CkbTruthStatus,
    CkbWikiVersion,
)
from app.models.entities import Case


class CkbPublishGateDbError(ValueError):
    """Invalid gate input."""


@dataclass(frozen=True, slots=True)
class CkbPublishGateBlocker:
    code: str
    reason: str
    entity_type: str | None = None
    entity_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CkbPublishGateDbResult:
    allowed: bool
    case_id: str
    build_id: str | None
    wiki_version_id: str | None
    blockers: list[CkbPublishGateBlocker]

    @property
    def reasons(self) -> list[str]:
        return [b.reason for b in self.blockers]


def _as_uuid(value: uuid.UUID | str | None, *, field_name: str) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise CkbPublishGateDbError(f"invalid {field_name}: {value!r}") from exc


def _block(
    blockers: list[CkbPublishGateBlocker],
    *,
    code: str,
    reason: str,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    **details: Any,
) -> None:
    blockers.append(
        CkbPublishGateBlocker(
            code=code,
            reason=reason,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            details=details,
        )
    )


async def _resolve_session(repo_or_session: CkbRepository | AsyncSession) -> AsyncSession:
    if isinstance(repo_or_session, CkbRepository):
        return repo_or_session._session
    if isinstance(repo_or_session, AsyncSession):
        return repo_or_session
    raise CkbPublishGateDbError(
        "repo_or_session must be AsyncSession or CkbRepository"
    )


async def _scalar_all(session: AsyncSession, stmt: Any) -> list[Any]:
    return list((await session.execute(stmt)).scalars().all())


async def _row_all(session: AsyncSession, stmt: Any) -> list[Any]:
    return list((await session.execute(stmt)).all())


async def evaluate_publish_gate_db(
    repo_or_session: CkbRepository | AsyncSession,
    case_id: uuid.UUID | str,
    *,
    build_id: uuid.UUID | str | None = None,
    wiki_version_id: uuid.UUID | str | None = None,
) -> CkbPublishGateDbResult:
    """Evaluate DB-level publish gate for a case/build/version.

    Read-only. Fail-closed: missing data or scope mismatch produces blockers.
    """
    session = await _resolve_session(repo_or_session)
    case_uuid = _as_uuid(case_id, field_name="case_id")
    if case_uuid is None:
        raise CkbPublishGateDbError("case_id is required")
    build_uuid = _as_uuid(build_id, field_name="build_id")
    wiki_version_uuid = _as_uuid(wiki_version_id, field_name="wiki_version_id")

    blockers: list[CkbPublishGateBlocker] = []

    case_row = (
        await session.execute(select(Case.id).where(Case.id == case_uuid))
    ).scalar_one_or_none()
    if case_row is None:
        _block(
            blockers,
            code="missing_case",
            reason=f"case not found: {case_uuid}",
            entity_type="cases",
            entity_id=case_uuid,
        )

    # Fail-closed: caller must specify what is being evaluated.
    if build_uuid is None and wiki_version_uuid is None:
        _block(
            blockers,
            code="missing_target",
            reason="build_id or wiki_version_id is required",
            entity_type="publish_target",
        )

    build_row: CkbBuildRun | None = None
    if build_uuid is not None:
        build_row = (
            await session.execute(select(CkbBuildRun).where(CkbBuildRun.id == build_uuid))
        ).scalar_one_or_none()
        if build_row is None:
            _block(
                blockers,
                code="missing_build",
                reason=f"build not found: {build_uuid}",
                entity_type="ckb_build_runs",
                entity_id=build_uuid,
            )
        elif build_row.case_id != case_uuid:
            _block(
                blockers,
                code="build_case_mismatch",
                reason="build belongs to a different case",
                entity_type="ckb_build_runs",
                entity_id=build_uuid,
                build_case_id=str(build_row.case_id),
                expected_case_id=str(case_uuid),
            )

    wiki_version_row: CkbWikiVersion | None = None
    if wiki_version_uuid is not None:
        wiki_version_row = (
            await session.execute(
                select(CkbWikiVersion).where(CkbWikiVersion.id == wiki_version_uuid)
            )
        ).scalar_one_or_none()
        if wiki_version_row is None:
            _block(
                blockers,
                code="missing_wiki_version",
                reason=f"wiki version not found: {wiki_version_uuid}",
                entity_type="ckb_wiki_versions",
                entity_id=wiki_version_uuid,
            )
        elif wiki_version_row.case_id != case_uuid:
            _block(
                blockers,
                code="wiki_version_case_mismatch",
                reason="wiki version belongs to a different case",
                entity_type="ckb_wiki_versions",
                entity_id=wiki_version_uuid,
                version_case_id=str(wiki_version_row.case_id),
                expected_case_id=str(case_uuid),
            )
        elif build_uuid is not None and wiki_version_row.wiki_build_id != build_uuid:
            _block(
                blockers,
                code="wiki_version_build_mismatch",
                reason="wiki version is not linked to requested build",
                entity_type="ckb_wiki_versions",
                entity_id=wiki_version_uuid,
                wiki_build_id=str(wiki_version_row.wiki_build_id),
                expected_build_id=str(build_uuid),
            )

    # If target is missing/mismatched, still run case-level checks below (fail-closed, informative)
    # but the result will already be blocked.

    # 1) Open/deferred questions
    question_stmt = select(CkbQuestion).where(CkbQuestion.case_id == case_uuid)
    if build_uuid is not None:
        question_stmt = question_stmt.where(
            (CkbQuestion.build_id == build_uuid) | (CkbQuestion.build_id.is_(None))
        )
    questions = await _scalar_all(session, question_stmt)
    for q in questions:
        if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
            _block(
                blockers,
                code="unresolved_question",
                reason=f"unresolved question: {q.id} status={q.status}",
                entity_type="ckb_questions",
                entity_id=q.id,
                status=q.status,
                build_id=str(q.build_id) if q.build_id else None,
            )

    # 2) Unresolved contradictions
    contradictions = await _scalar_all(
        session, select(CkbContradiction).where(CkbContradiction.case_id == case_uuid)
    )
    for c in contradictions:
        if str(c.resolution_status).lower() != "resolved":
            _block(
                blockers,
                code="unresolved_contradiction",
                reason=f"unresolved contradiction: {c.id} status={c.resolution_status}",
                entity_type="ckb_contradictions",
                entity_id=c.id,
                resolution_status=c.resolution_status,
                status=c.status,
            )

    # 3) Non-verified source spans
    spans = await _scalar_all(
        session, select(CkbSourceSpan).where(CkbSourceSpan.case_id == case_uuid)
    )
    for span in spans:
        if span.validation_status != CkbSourceSpanValidationStatus.VERIFIED.value:
            _block(
                blockers,
                code="non_verified_source_span",
                reason=f"non-verified source span: {span.id} status={span.validation_status}",
                entity_type="ckb_source_spans",
                entity_id=span.id,
                validation_status=span.validation_status,
                document_version_id=str(span.document_version_id),
            )

    # 4) truth_status != UNDETERMINED
    assertions = await _scalar_all(
        session, select(CkbAssertion).where(CkbAssertion.case_id == case_uuid)
    )
    for a in assertions:
        if a.truth_status != CkbTruthStatus.UNDETERMINED.value:
            _block(
                blockers,
                code="invalid_truth_status",
                reason=(
                    f"assertion truth_status is not UNDETERMINED: {a.id} "
                    f"status={a.truth_status}"
                ),
                entity_type="ckb_assertions",
                entity_id=a.id,
                truth_status=a.truth_status,
            )

    # 5) Missing evidence links
    if assertions:
        assertion_ids = [a.id for a in assertions]
        link_rows = await _scalar_all(
            session,
            select(CkbAssertionEvidenceLink.assertion_id).where(
                CkbAssertionEvidenceLink.case_id == case_uuid,
                CkbAssertionEvidenceLink.assertion_id.in_(assertion_ids),
            ),
        )
        linked = set(link_rows)
        for a in assertions:
            has_json_refs = bool(a.source_evidence_ids)
            has_links = a.id in linked
            if not has_json_refs or not has_links:
                _block(
                    blockers,
                    code="missing_evidence_links",
                    reason=f"assertion missing evidence links: {a.id}",
                    entity_type="ckb_assertions",
                    entity_id=a.id,
                    has_source_evidence_ids=has_json_refs,
                    has_evidence_link_rows=has_links,
                )

    # 6) Cross-case linked IDs (fail-closed data integrity check)
    await _collect_cross_case_blockers(session, case_uuid, blockers)

    return CkbPublishGateDbResult(
        allowed=len(blockers) == 0,
        case_id=str(case_uuid),
        build_id=str(build_uuid) if build_uuid else None,
        wiki_version_id=str(wiki_version_uuid) if wiki_version_uuid else None,
        blockers=blockers,
    )


async def _collect_cross_case_blockers(
    session: AsyncSession,
    case_id: uuid.UUID,
    blockers: list[CkbPublishGateBlocker],
) -> None:
    # source_spans -> document_versions
    rows = await _row_all(
        session,
        select(CkbSourceSpan.id, CkbSourceSpan.document_version_id)
        .join(CkbDocumentVersion, CkbSourceSpan.document_version_id == CkbDocumentVersion.id)
        .where(CkbSourceSpan.case_id == case_id, CkbDocumentVersion.case_id != case_id),
    )
    for span_id, dv_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="source span linked to document version from another case",
            entity_type="ckb_source_spans",
            entity_id=span_id,
            document_version_id=str(dv_id),
        )

    # assertions -> entities/events/assertions
    assertion_fk_checks: list[tuple[str, Any]] = [
        ("subject_entity_id", CkbEntity),
        ("object_entity_id", CkbEntity),
        ("event_id", CkbEvent),
        ("supersedes_assertion_id", CkbAssertion),
        ("superseded_by_assertion_id", CkbAssertion),
    ]
    for field_name, target_model in assertion_fk_checks:
        fk_col = getattr(CkbAssertion, field_name)
        target = aliased(target_model) if target_model is CkbAssertion else target_model
        target_id = target.id
        target_case = target.case_id
        rows = await _row_all(
            session,
            select(CkbAssertion.id, fk_col)
            .select_from(CkbAssertion)
            .join(target, fk_col == target_id)
            .where(CkbAssertion.case_id == case_id, target_case != case_id),
        )
        for assertion_id, fk_value in rows:
            _block(
                blockers,
                code="cross_case_link",
                reason=f"assertion linked to {field_name} from another case",
                entity_type="ckb_assertions",
                entity_id=assertion_id,
                field=field_name,
                linked_id=str(fk_value),
            )

    # evidence links -> assertion/span
    rows = await _row_all(
        session,
        select(CkbAssertionEvidenceLink.id, CkbAssertionEvidenceLink.assertion_id)
        .join(CkbAssertion, CkbAssertionEvidenceLink.assertion_id == CkbAssertion.id)
        .where(CkbAssertionEvidenceLink.case_id == case_id, CkbAssertion.case_id != case_id),
    )
    for link_id, assertion_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="evidence link points to assertion from another case",
            entity_type="ckb_assertion_evidence_links",
            entity_id=link_id,
            assertion_id=str(assertion_id),
        )
    rows = await _row_all(
        session,
        select(CkbAssertionEvidenceLink.id, CkbAssertionEvidenceLink.source_span_id)
        .join(CkbSourceSpan, CkbAssertionEvidenceLink.source_span_id == CkbSourceSpan.id)
        .where(CkbAssertionEvidenceLink.case_id == case_id, CkbSourceSpan.case_id != case_id),
    )
    for link_id, span_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="evidence link points to source span from another case",
            entity_type="ckb_assertion_evidence_links",
            entity_id=link_id,
            source_span_id=str(span_id),
        )

    # entity mentions -> entity/span
    rows = await _row_all(
        session,
        select(CkbEntityMention.id, CkbEntityMention.entity_id)
        .join(CkbEntity, CkbEntityMention.entity_id == CkbEntity.id)
        .where(CkbEntityMention.case_id == case_id, CkbEntity.case_id != case_id),
    )
    for mention_id, entity_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="entity mention points to entity from another case",
            entity_type="ckb_entity_mentions",
            entity_id=mention_id,
            entity_id_ref=str(entity_id),
        )
    rows = await _row_all(
        session,
        select(CkbEntityMention.id, CkbEntityMention.source_span_id)
        .join(CkbSourceSpan, CkbEntityMention.source_span_id == CkbSourceSpan.id)
        .where(
            CkbEntityMention.case_id == case_id,
            CkbEntityMention.source_span_id.is_not(None),
            CkbSourceSpan.case_id != case_id,
        ),
    )
    for mention_id, span_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="entity mention points to source span from another case",
            entity_type="ckb_entity_mentions",
            entity_id=mention_id,
            source_span_id=str(span_id),
        )

    # event mentions -> event/assertion/span
    for field_name, target_model in (
        ("event_id", CkbEvent),
        ("assertion_id", CkbAssertion),
        ("source_span_id", CkbSourceSpan),
    ):
        fk_col = getattr(CkbEventMention, field_name)
        rows = await _row_all(
            session,
            select(CkbEventMention.id, fk_col)
            .join(target_model, fk_col == target_model.id)
            .where(
                CkbEventMention.case_id == case_id,
                fk_col.is_not(None),
                target_model.case_id != case_id,
            ),
        )
        for mention_id, fk_value in rows:
            _block(
                blockers,
                code="cross_case_link",
                reason=f"event mention linked to {field_name} from another case",
                entity_type="ckb_event_mentions",
                entity_id=mention_id,
                field=field_name,
                linked_id=str(fk_value),
            )

    # contradictions -> assertions/events
    for field_name, target_model in (
        ("left_assertion_id", CkbAssertion),
        ("right_assertion_id", CkbAssertion),
        ("left_event_id", CkbEvent),
        ("right_event_id", CkbEvent),
    ):
        fk_col = getattr(CkbContradiction, field_name)
        rows = await _row_all(
            session,
            select(CkbContradiction.id, fk_col)
            .join(target_model, fk_col == target_model.id)
            .where(
                CkbContradiction.case_id == case_id,
                fk_col.is_not(None),
                target_model.case_id != case_id,
            ),
        )
        for contradiction_id, fk_value in rows:
            _block(
                blockers,
                code="cross_case_link",
                reason=f"contradiction linked to {field_name} from another case",
                entity_type="ckb_contradictions",
                entity_id=contradiction_id,
                field=field_name,
                linked_id=str(fk_value),
            )

    # questions -> build
    rows = await _row_all(
        session,
        select(CkbQuestion.id, CkbQuestion.build_id)
        .join(CkbBuildRun, CkbQuestion.build_id == CkbBuildRun.id)
        .where(
            CkbQuestion.case_id == case_id,
            CkbQuestion.build_id.is_not(None),
            CkbBuildRun.case_id != case_id,
        ),
    )
    for question_id, build_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="question linked to build from another case",
            entity_type="ckb_questions",
            entity_id=question_id,
            build_id=str(build_id),
        )

    # event identity decisions -> mentions/events
    for field_name, target_model in (
        ("left_event_mention_id", CkbEventMention),
        ("right_event_mention_id", CkbEventMention),
        ("left_event_id", CkbEvent),
        ("right_event_id", CkbEvent),
    ):
        fk_col = getattr(CkbEventIdentityDecision, field_name)
        rows = await _row_all(
            session,
            select(CkbEventIdentityDecision.id, fk_col)
            .join(target_model, fk_col == target_model.id)
            .where(
                CkbEventIdentityDecision.case_id == case_id,
                fk_col.is_not(None),
                target_model.case_id != case_id,
            ),
        )
        for row_id, fk_value in rows:
            _block(
                blockers,
                code="cross_case_link",
                reason=f"event identity decision linked to {field_name} from another case",
                entity_type="ckb_event_identity_decisions",
                entity_id=row_id,
                field=field_name,
                linked_id=str(fk_value),
            )

    # wiki versions -> build
    rows = await _row_all(
        session,
        select(CkbWikiVersion.id, CkbWikiVersion.wiki_build_id)
        .join(CkbBuildRun, CkbWikiVersion.wiki_build_id == CkbBuildRun.id)
        .where(CkbWikiVersion.case_id == case_id, CkbBuildRun.case_id != case_id),
    )
    for version_id, build_id in rows:
        _block(
            blockers,
            code="cross_case_link",
            reason="wiki version linked to build from another case",
            entity_type="ckb_wiki_versions",
            entity_id=version_id,
            wiki_build_id=str(build_id),
        )
