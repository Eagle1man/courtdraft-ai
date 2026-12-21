from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbCaseScopeError, CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - registers tables in Base.metadata
from app.models.entities import Base, Case, CaseDocument


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path):
    db_path = tmp_path / "ckb_storage_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case_and_document(
    session: AsyncSession, *, suffix: str = ""
) -> tuple[Case, CaseDocument]:
    case = Case(case_number=f"A-1{suffix}", court_name="Court", case_type="civil", category="test")
    session.add(case)
    await session.flush()
    doc = CaseDocument(
        case_id=case.id,
        filename=f"doc{suffix}.txt",
        document_type="OTHER",
        mime_type="text/plain",
        page_count=1,
        text="hello",
        metadata_json={},
        sha256="a" * 64,
    )
    session.add(doc)
    await session.flush()
    return case, doc


def _now() -> datetime:
    return datetime.now(UTC)


@pytest.mark.asyncio
async def test_crud_version_canonical_span_and_case_isolation(session_factory) -> None:
    async with session_factory() as session:
        case_a, doc_a = await _make_case_and_document(session, suffix="a")
        case_b, doc_b = await _make_case_and_document(session, suffix="b")
        repo = CkbRepository(session)

        version = await repo.create_document_version(
            case_id=case_a.id,
            document_id=doc_a.id,
            source_text_hash="1" * 64,
            canonical_text_hash="2" * 64,
            canonical_text_version="canon-v1",
            parser_version="parser-v1",
            ocr_version=None,
            normalization_version="norm-v1",
            page_map_json=[{"page_no": 1, "page_start_offset": 0, "page_end_offset": 5}],
            page_count=1,
            char_count=5,
            ingested_at=_now(),
            build_input_fingerprint="fp-1",
            status="verified",
        )
        canonical = await repo.upsert_canonical_text(
            case_id=case_a.id,
            document_version_id=version.id,
            canonical_text_version="canon-v1",
            normalization_version="norm-v1",
            canonical_text="hello",
            canonical_text_hash="2" * 64,
            page_map_json=[{"page_no": 1, "page_start_offset": 0, "page_end_offset": 5}],
        )
        span = await repo.create_source_span(
            case_id=case_a.id,
            document_id=doc_a.id,
            document_version_id=version.id,
            canonical_text_version="canon-v1",
            page_no=1,
            paragraph_no=1,
            char_start=0,
            char_end=5,
            quote_exact="hello",
            quote_normalized="hello",
            quote_sha256="3" * 64,
            bbox_json=None,
            locator_hash="loc-1",
            anchor_confidence=1.0,
            validation_status="verified",
            validator="test",
            validated_at=_now(),
            source_kind="document_page",
        )
        await session.commit()

    async with session_factory() as session:
        repo = CkbRepository(session)
        got_version = await repo.get_document_version(case_a.id, version.id)
        assert got_version is not None
        assert got_version.document_id == doc_a.id
        got_canonical = await repo.get_canonical_text_by_document_version(case_a.id, version.id)
        assert got_canonical is not None
        assert got_canonical.canonical_text == "hello"
        spans = await repo.list_source_spans(case_a.id, document_version_id=version.id)
        assert [s.id for s in spans] == [span.id]

        # case isolation
        assert await repo.get_document_version(case_b.id, version.id) is None
        assert await repo.get_canonical_text_by_document_version(case_b.id, version.id) is None
        assert await repo.list_source_spans(case_b.id) == []
        assert canonical.case_id == case_a.id


@pytest.mark.asyncio
async def test_cross_case_link_rejected(session_factory) -> None:
    async with session_factory() as session:
        case_a, doc_a = await _make_case_and_document(session, suffix="a")
        case_b, _doc_b = await _make_case_and_document(session, suffix="b")
        repo = CkbRepository(session)
        version_a = await repo.create_document_version(
            case_id=case_a.id,
            document_id=doc_a.id,
            source_text_hash="1" * 64,
            canonical_text_hash="2" * 64,
            canonical_text_version="canon-v1",
            parser_version="parser-v1",
            ocr_version=None,
            normalization_version="norm-v1",
            page_map_json=[],
            page_count=0,
            char_count=0,
            ingested_at=_now(),
            build_input_fingerprint="fp",
            status="verified",
        )
        await session.commit()

    async with session_factory() as session:
        repo = CkbRepository(session)
        with pytest.raises(CkbCaseScopeError):
            await repo.create_source_span(
                case_id=case_b.id,
                document_id=doc_a.id,
                document_version_id=version_a.id,
                canonical_text_version="canon-v1",
                page_no=None,
                paragraph_no=None,
                char_start=None,
                char_end=None,
                quote_exact="x",
                quote_normalized="x",
                quote_sha256="4" * 64,
                bbox_json=None,
                locator_hash=None,
                anchor_confidence=0.1,
                validation_status="unverified",
                validator="test",
                validated_at=None,
                source_kind="manual_anchor",
            )


@pytest.mark.asyncio
async def test_publish_candidate_unique_current_and_supersession(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session)
        repo = CkbRepository(session)
        build = await repo.create_build_run(
            case_id=case.id,
            run_id=uuid.uuid4(),
            status="validating",
            mode="build_only",
            started_at=_now(),
            finished_at=None,
            input_snapshot_hash="in-1",
            document_manifest_ids=[],
            document_version_ids=[],
            source_hashes_json={},
            component_versions_json={"schema": "v1"},
            renderer_version="r1",
            schema_version="ckb.v1",
            counters_json={},
            error_json=None,
            idempotency_key="build-1",
        )
        v1 = await repo.create_wiki_version(
            case_id=case.id,
            wiki_build_id=build.id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="snap/v1",
            current_pointer="CURRENT",
            manifest_sha256="m" * 64,
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash="in-1",
            builder_version="b1",
            compat_notes=None,
        )
        v2 = await repo.create_wiki_version(
            case_id=case.id,
            wiki_build_id=build.id,
            publication_status="validated",
            is_current=False,
            previous_version_id=v1.id,
            published_at=None,
            snapshot_path="snap/v2",
            current_pointer="CURRENT",
            manifest_sha256="n" * 64,
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash="in-1",
            builder_version="b1",
            compat_notes=None,
        )
        await repo.publish_wiki_version_candidate(case.id, v1.id, publish_idempotency_key="p1")
        await repo.publish_wiki_version_candidate(case.id, v2.id, publish_idempotency_key="p2")
        await session.commit()

    async with session_factory() as session:
        repo = CkbRepository(session)
        current = await repo.get_current_published_wiki_version(case.id)
        assert current is not None
        assert current.id == v2.id
        versions = await repo.list_wiki_versions(case.id)
        by_id = {v.id: v for v in versions}
        assert by_id[v1.id].publication_status == "superseded"
        assert by_id[v1.id].is_current is False
        assert by_id[v2.id].publication_status == "published"
        assert by_id[v2.id].is_current is True

        # DB-level invariant: only one current published per case
        v1_row = by_id[v1.id]
        v1_row.is_current = True
        v1_row.publication_status = "published"
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


@pytest.mark.asyncio
async def test_assertion_supersession_and_append_only_identity_decisions(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session)
        repo = CkbRepository(session)
        e1 = await repo.create_event(case_id=case.id, title="event 1", provenance_json={})
        e2 = await repo.create_event(case_id=case.id, title="event 2", provenance_json={})
        a1 = await repo.create_assertion(
            case_id=case.id,
            subject="A",
            subject_entity_id=None,
            predicate="owes",
            object="B",
            object_entity_id=None,
            assertion_type="DOCUMENT_STATEMENT",
            modality="asserted",
            polarity="positive",
            source_evidence_ids=[],
            event_id=e1.id,
            time_scope_json=None,
            valid_time=None,
            recorded_at=_now(),
            verification_status="unverified",
            truth_status="UNDETERMINED",
            review_status="pending",
            confidence=None,
            supersedes_assertion_id=None,
            superseded_by_assertion_id=None,
            provenance_json={},
            created_by="system",
        )
        a2 = await repo.create_assertion(
            case_id=case.id,
            subject="A",
            subject_entity_id=None,
            predicate="owes",
            object="B",
            object_entity_id=None,
            assertion_type="DOCUMENT_STATEMENT",
            modality="asserted",
            polarity="positive",
            source_evidence_ids=[],
            event_id=e1.id,
            time_scope_json=None,
            valid_time=None,
            recorded_at=_now(),
            verification_status="unverified",
            truth_status="UNDETERMINED",
            review_status="pending",
            confidence=None,
            supersedes_assertion_id=a1.id,
            superseded_by_assertion_id=None,
            provenance_json={},
            created_by="system",
        )
        old, new = await repo.mark_assertion_superseded(
            case.id, old_assertion_id=a1.id, new_assertion_id=a2.id
        )
        assert old.review_status == "superseded"
        assert old.superseded_by_assertion_id == new.id
        assert new.supersedes_assertion_id == old.id

        m1 = await repo.create_event_mention(case_id=case.id, event_id=e1.id, anchor_text="m1")
        m2 = await repo.create_event_mention(case_id=case.id, event_id=e2.id, anchor_text="m2")
        d1 = await repo.add_event_identity_decision(
            case_id=case.id,
            left_event_mention_id=m1.id,
            right_event_mention_id=m2.id,
            left_event_id=e1.id,
            right_event_id=e2.id,
            decision="not_same",
            reason="different anchors",
            decided_by="system",
            decided_at=_now(),
            provenance_json={},
        )
        d2 = await repo.add_event_identity_decision(
            case_id=case.id,
            left_event_mention_id=m1.id,
            right_event_mention_id=m2.id,
            left_event_id=e1.id,
            right_event_id=e2.id,
            decision="needs_review",
            reason="new evidence",
            decided_by="reviewer",
            decided_at=_now(),
            provenance_json={},
        )
        await session.commit()

    async with session_factory() as session:
        repo = CkbRepository(session)
        decisions = await repo.list_event_identity_decisions(case.id)
        assert [d.id for d in decisions] == [d1.id, d2.id]  # append-only: both kept
        assertions = await repo.list_assertions(case.id)
        old_row = next(a for a in assertions if a.id == a1.id)
        assert old_row.review_status == "superseded"
        assert old_row.superseded_by_assertion_id == a2.id
