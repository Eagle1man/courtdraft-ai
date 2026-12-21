from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - registers tables in Base.metadata
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb.publisher import CkbPublishError, CkbWikiPublisher, _safe_case_root
from app.services.ckb.wiki_materializer import (
    CkbWikiSnapshot,
    _escape_inline,
    assert_safe_rendered_text,
    manifest_to_bytes,
    render_wiki,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "ckb_sanitization"


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path):
    db_path = tmp_path / "ckb_sanitization_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case(session: AsyncSession, *, suffix: str = "") -> Case:
    case = Case(case_number=f"S-{suffix}", court_name="Court", case_type="civil", category="test")
    session.add(case)
    await session.flush()
    return case


async def _make_doc(session: AsyncSession, case: Case, *, suffix: str = "") -> CaseDocument:
    doc = CaseDocument(
        case_id=case.id,
        filename=f"doc{suffix}.txt",
        document_type="OTHER",
        mime_type="text/plain",
        page_count=1,
        text="hello",
        metadata_json={},
        sha256=("e" * 63) + (suffix or "0"),
    )
    session.add(doc)
    await session.flush()
    return doc


def _now() -> datetime:
    return datetime.now(UTC)


def _build_malicious_snapshot_payload() -> dict[str, str]:
    """Payload values used both by DB-seeded snapshot and golden fixture."""
    return {
        "event_title": "Event <script>alert(1)</script> <img src=x onerror=alert(2)>",
        "subject": "Claimant <b>ООО</b> `DROP TABLE` [click](javascript:alert(1))",
        "object": "amount https://evil.example/a?x=1 ) <iframe src=//evil> |table|",
        "entity_name": "ООО <object data=x> Ромашка\u200b\u202eBIDI",
        "question_text": "Need <embed src=x> file:///etc/passwd data:text/html,<h1>x</h1>",
        "quote": "A" * 5000,
        "blocking_reason": "see [x](file:///C:/secret.txt) and javascript:alert(9)",
    }


async def _seed_snapshot(
    session: AsyncSession,
    *,
    case: Case,
    doc: CaseDocument,
    payload: dict[str, str] | None = None,
) -> CkbWikiSnapshot:
    repo = CkbRepository(session)
    p = payload or _build_malicious_snapshot_payload()
    build = await repo.create_build_run(
        case_id=case.id,
        run_id=uuid.uuid4(),
        status="validated",
        mode="build_only",
        started_at=_now(),
        finished_at=_now(),
        input_snapshot_hash="input-hash-sanitization-1",
        document_manifest_ids=[],
        document_version_ids=[],
        source_hashes_json={},
        component_versions_json={"builder": "test-builder-v1"},
        renderer_version="test-renderer-v1",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key=f"build-{case.id}",
    )
    version = await repo.create_wiki_version(
        case_id=case.id,
        wiki_build_id=build.id,
        publication_status="staged",
        is_current=False,
        previous_version_id=None,
        published_at=None,
        snapshot_path="",
        current_pointer="CURRENT",
        manifest_sha256="",
        content_checksum_json={},
        page_index_json=[],
        input_snapshot_hash="input-hash-sanitization-1",
        builder_version="test-builder-v1",
        compat_notes=None,
    )
    doc_version = await repo.create_document_version(
        case_id=case.id,
        document_id=doc.id,
        source_text_hash="a" * 64,
        canonical_text_hash="b" * 64,
        canonical_text_version="canon-v1",
        parser_version="parser-v1",
        ocr_version=None,
        normalization_version="norm-v1",
        page_map_json=[{"page_no": 1, "page_start_offset": 0, "page_end_offset": 5}],
        page_count=1,
        char_count=5,
        ingested_at=_now(),
        build_input_fingerprint="fp-sanitization",
        status="verified",
    )
    span = await repo.create_source_span(
        case_id=case.id,
        document_id=doc.id,
        document_version_id=doc_version.id,
        canonical_text_version="canon-v1",
        page_no=1,
        paragraph_no=1,
        char_start=0,
        char_end=5000,
        quote_exact=p["quote"],
        quote_normalized=p["quote"],
        quote_sha256=hashlib.sha256(p["quote"].encode("utf-8")).hexdigest(),
        bbox_json=None,
        locator_hash="loc-sanitization-1",
        anchor_confidence=1.0,
        validation_status="verified",
        validator="test",
        validated_at=_now(),
        source_kind="document_page",
    )
    event = await repo.create_event(
        case_id=case.id,
        title=p["event_title"],
        event_type="hearing",
        time_label="2026-01-01",
        time_precision="day",
        status="active",
        confidence=0.9,
        review_status="pending",
        lifecycle_status="active",
        provenance_json={},
    )
    assertion = await repo.create_assertion(
        case_id=case.id,
        subject=p["subject"],
        subject_entity_id=None,
        predicate="states",
        object=p["object"],
        object_entity_id=None,
        assertion_type="DOCUMENT_STATEMENT",
        modality="asserted",
        polarity="positive",
        source_evidence_ids=[str(span.id)],
        event_id=event.id,
        time_scope_json=None,
        valid_time=None,
        recorded_at=_now(),
        verification_status="verified",
        truth_status="UNDETERMINED",
        review_status="pending",
        confidence=0.5,
        supersedes_assertion_id=None,
        superseded_by_assertion_id=None,
        provenance_json={},
        created_by="system",
    )
    await repo.add_assertion_evidence_link(
        case_id=case.id,
        assertion_id=assertion.id,
        source_span_id=span.id,
        link_role="supports",
    )
    entity = await repo.create_entity(
        case_id=case.id,
        entity_type="org",
        canonical_name=p["entity_name"],
        normalized_name="ooo romashka",
        attributes_json={},
        status="active",
        provenance_json={},
    )
    contradiction = await repo.create_contradiction(
        case_id=case.id,
        contradiction_type="amount",
        severity="high",
        status="resolved",
        left_assertion_id=assertion.id,
        right_assertion_id=None,
        left_event_id=event.id,
        right_event_id=None,
        context_alignment_json={},
        detection_method="rule",
        detected_by="system",
        resolution_status="resolved",
        resolution_note="resolved for test snapshot",
        provenance_json={},
    )
    question = await repo.create_question(
        case_id=case.id,
        build_id=build.id,
        question_type="missing_evidence",
        status="closed",
        priority="high",
        question_text=p["question_text"],
        related_assertion_ids=[str(assertion.id)],
        related_event_ids=[str(event.id)],
        related_source_span_ids=[str(span.id)],
        blocking_reason=p["blocking_reason"],
        recommended_action="review",
        resolved_at=_now(),
    )
    await session.flush()
    return CkbWikiSnapshot(
        case_id=str(case.id),
        build=build,
        wiki_version=version,
        source_spans=[span],
        assertions=[assertion],
        events=[event],
        entities=[entity],
        contradictions=[contradiction],
        questions=[question],
    )


def test_escape_inline_neutralizes_markdown_html_and_controls() -> None:
    raw = (
        "# Title\r\n"
        "col1|col2\n"
        "[x](javascript:alert(1)) `code` <b>bold</b> & "
        "zero\u200bwidth bidi\u202eRTL "
        "C0:\x00\x07"
    )
    escaped = _escape_inline(raw, limit=1000)

    assert "<b>" not in escaped
    assert "&lt;b&gt;" in escaped
    assert "javascript:" not in escaped.lower()
    assert "link-disabled" in escaped or "url-disabled" in escaped
    assert "\\|" in escaped
    assert "'" in escaped  # backticks replaced
    assert "`" not in escaped
    # Brackets from the consumed markdown link are removed; standalone brackets are escaped.
    assert _escape_inline("[standalone]", limit=100) == "\\[standalone\\]"
    assert "\n" not in escaped
    assert "\r" not in escaped
    assert "\x00" not in escaped
    assert "\x07" not in escaped
    # Zero-width/bidi should not survive into rendered publish text (spec 3.3).
    assert "\u200b" not in escaped
    assert "\u202e" not in escaped


@pytest.mark.parametrize(
    "payload",
    [
        "<script>alert(1)</script>",
        "<iframe src='https://evil.example'></iframe>",
        "<object data='x'></object>",
        "<embed src='x'/>",
        "<img src=x onerror=alert(1)>",
        '<a href="javascript:alert(1)">x</a>',
        "<svg onload=alert(1)>",
    ],
)
def test_assert_safe_rendered_text_rejects_raw_html_js_vectors(payload: str) -> None:
    with pytest.raises(ValueError):
        assert_safe_rendered_text(payload)


@pytest.mark.parametrize(
    "payload",
    [
        "see [x](javascript:alert(1))",
        "see [x](data:text/html,<h1>x</h1>)",
        "see [x](file:///etc/passwd)",
    ],
)
def test_assert_safe_rendered_text_rejects_active_markdown_links(payload: str) -> None:
    with pytest.raises(ValueError):
        assert_safe_rendered_text(payload)


def test_escape_inline_neutralizes_dangerous_uri_schemes() -> None:
    text = "a https://ok.example b javascript:alert(1) c data:text/html,x d file:///C:/x e ftp://x"
    escaped = _escape_inline(text, limit=1000)
    lowered = escaped.lower()
    assert "https://ok.example" not in lowered
    assert "javascript:" not in lowered
    assert "data:text/html" not in lowered
    assert "file:///" not in lowered
    assert "ftp://x" not in lowered
    assert "url-disabled" in escaped


@pytest.mark.asyncio
async def test_render_is_deterministic_and_has_no_active_content(session_factory) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="det")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await session.commit()

    rendered1 = render_wiki(snapshot)
    rendered2 = render_wiki(snapshot)

    bytes1 = {p.path: p.content.encode("utf-8") for p in rendered1.pages}
    bytes2 = {p.path: p.content.encode("utf-8") for p in rendered2.pages}
    assert bytes1 == bytes2
    assert rendered1.manifest_sha256 == rendered2.manifest_sha256
    assert manifest_to_bytes(rendered1.manifest) == manifest_to_bytes(rendered2.manifest)

    all_text = "\n".join(p.content for p in rendered1.pages)
    lowered = all_text.lower()
    for forbidden in (
        "<script",
        "<iframe",
        "<object",
        "<embed",
        "javascript:",
        "data:text/html",
        "file:///",
        "onerror=",
        "onload=",
    ):
        assert forbidden not in lowered
    assert "](javascript:" not in lowered
    assert "](data:" not in lowered
    assert "](file:" not in lowered
    # Raw HTML must not pass through.
    assert "<b>" not in all_text
    assert "<img" not in lowered

    for page in rendered1.pages:
        assert_safe_rendered_text(page.content)


@pytest.mark.asyncio
async def test_no_raw_long_quotes_but_source_ids_and_hashes_present(session_factory) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="quote")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await session.commit()

    rendered = render_wiki(snapshot)
    all_text = "\n".join(p.content for p in rendered.pages)

    long_quote = "A" * 200
    assert long_quote not in all_text

    span = snapshot.source_spans[0]
    assert str(span.id) in all_text
    assert str(span.document_id) in all_text
    assert str(span.document_version_id) in all_text
    assert span.quote_sha256 in all_text
    assert "loc-sanitization-1" in all_text

    sources_page = next(p for p in rendered.pages if p.path == "sources.md")
    assert "quote_sha256" in sources_page.content
    assert "source_span_id" in sources_page.content


@pytest.mark.parametrize(
    "case_id",
    [
        "../escape",
        "..\\escape",
        "/abs/path",
        "C:\\abs\\path",
        "C:/abs/path",
        "\\\\server\\share",
        "a/../../b",
        "a\\..\\..\\b",
        " ",
        "..",
    ],
)
def test_publisher_rejects_path_traversal_and_absolute_case_id(tmp_path: Path, case_id: str) -> None:
    publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
    with pytest.raises(CkbPublishError):
        publisher.case_root(case_id)
    with pytest.raises(CkbPublishError):
        _safe_case_root(tmp_path / "storage", case_id)


def test_publisher_rejects_current_pointer_outside_case_root(tmp_path: Path) -> None:
    publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
    case_id = "case-safe"
    root = publisher.case_root(case_id)
    root.mkdir(parents=True, exist_ok=True)
    current = publisher.current_pointer_path(case_id)
    # Absolute path / traversal in CURRENT must be rejected on read.
    current.write_text("C:/evil/manifest.json\n", encoding="utf-8")
    with pytest.raises(CkbPublishError):
        publisher.read_published_manifest(case_id=case_id)

    current.write_text("../escape/manifest.json\n", encoding="utf-8")
    with pytest.raises(CkbPublishError):
        publisher.read_published_manifest(case_id=case_id)


def _snapshot_from_fixture(payload: dict[str, object]) -> CkbWikiSnapshot:
    """Build a deterministic in-memory snapshot from fixture (no DB)."""
    from app.models.ckb import (
        CkbAssertion,
        CkbBuildRun,
        CkbContradiction,
        CkbEntity,
        CkbEvent,
        CkbQuestion,
        CkbSourceSpan,
        CkbWikiVersion,
    )

    case_id = uuid.UUID(str(payload["case_id"]))
    doc_id = uuid.UUID(str(payload["doc_id"]))
    build_id = uuid.UUID(str(payload["build_id"]))
    wiki_version_id = uuid.UUID(str(payload["wiki_version_id"]))
    doc_version_id = uuid.UUID(str(payload["doc_version_id"]))
    span_id = uuid.UUID(str(payload["span_id"]))
    event_id = uuid.UUID(str(payload["event_id"]))
    assertion_id = uuid.UUID(str(payload["assertion_id"]))
    entity_id = uuid.UUID(str(payload["entity_id"]))
    contradiction_id = uuid.UUID(str(payload["contradiction_id"]))
    question_id = uuid.UUID(str(payload["question_id"]))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    quote = str(payload["quote"])

    build = CkbBuildRun(
        id=build_id,
        case_id=case_id,
        run_id=uuid.UUID("00000000-0000-0000-0000-000000000099"),
        status="validated",
        mode="build_only",
        started_at=now,
        finished_at=now,
        input_snapshot_hash="input-hash-sanitization-1",
        document_manifest_ids=[],
        document_version_ids=[],
        source_hashes_json={},
        component_versions_json={"builder": "test-builder-v1"},
        renderer_version="test-renderer-v1",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key="k",
    )
    wiki_version = CkbWikiVersion(
        id=wiki_version_id,
        case_id=case_id,
        wiki_build_id=build_id,
        publication_status="staged",
        is_current=False,
        previous_version_id=None,
        published_at=None,
        snapshot_path="",
        current_pointer="CURRENT",
        manifest_sha256="",
        content_checksum_json={},
        page_index_json=[],
        input_snapshot_hash="input-hash-sanitization-1",
        builder_version="test-builder-v1",
        compat_notes=None,
    )
    span = CkbSourceSpan(
        id=span_id,
        case_id=case_id,
        document_id=doc_id,
        document_version_id=doc_version_id,
        canonical_text_version="canon-v1",
        page_no=1,
        paragraph_no=1,
        char_start=0,
        char_end=len(quote),
        quote_exact=quote,
        quote_normalized=quote,
        quote_sha256=hashlib.sha256(quote.encode("utf-8")).hexdigest(),
        bbox_json=None,
        locator_hash="loc-sanitization-1",
        anchor_confidence=1.0,
        validation_status="verified",
        validator="test",
        validated_at=now,
        source_kind="document_page",
    )
    event = CkbEvent(
        id=event_id,
        case_id=case_id,
        title=str(payload["event_title"]),
        event_type="hearing",
        time_label="2026-01-01",
        time_precision="day",
        status="active",
        confidence=0.9,
        review_status="pending",
        lifecycle_status="active",
        provenance_json={},
    )
    assertion = CkbAssertion(
        id=assertion_id,
        case_id=case_id,
        subject=str(payload["subject"]),
        subject_entity_id=None,
        predicate="states",
        object=str(payload["object"]),
        object_entity_id=None,
        assertion_type="DOCUMENT_STATEMENT",
        modality="asserted",
        polarity="positive",
        source_evidence_ids=[str(span_id)],
        event_id=event_id,
        time_scope_json=None,
        valid_time=None,
        recorded_at=now,
        verification_status="verified",
        truth_status="UNDETERMINED",
        review_status="pending",
        confidence=0.5,
        supersedes_assertion_id=None,
        superseded_by_assertion_id=None,
        provenance_json={},
        created_by="system",
    )
    entity = CkbEntity(
        id=entity_id,
        case_id=case_id,
        entity_type="org",
        canonical_name=str(payload["entity_name"]),
        normalized_name="ooo romashka",
        attributes_json={},
        status="active",
        provenance_json={},
    )
    contradiction = CkbContradiction(
        id=contradiction_id,
        case_id=case_id,
        contradiction_type="amount",
        severity="high",
        status="resolved",
        left_assertion_id=assertion_id,
        right_assertion_id=None,
        left_event_id=event_id,
        right_event_id=None,
        context_alignment_json={},
        detection_method="rule",
        detected_by="system",
        resolution_status="resolved",
        resolution_note="resolved for test snapshot",
        provenance_json={},
    )
    question = CkbQuestion(
        id=question_id,
        case_id=case_id,
        build_id=build_id,
        question_type="missing_evidence",
        status="closed",
        priority="high",
        question_text=str(payload["question_text"]),
        related_assertion_ids=[str(assertion_id)],
        related_event_ids=[str(event_id)],
        related_source_span_ids=[str(span_id)],
        blocking_reason=str(payload["blocking_reason"]),
        recommended_action="review",
        resolved_at=now,
    )
    return CkbWikiSnapshot(
        case_id=str(case_id),
        build=build,
        wiki_version=wiki_version,
        source_spans=[span],
        assertions=[assertion],
        events=[event],
        entities=[entity],
        contradictions=[contradiction],
        questions=[question],
    )


def test_golden_snapshot_expected_hashes() -> None:
    expected_path = FIXTURE_DIR / "expected_hashes.json"
    payload_path = FIXTURE_DIR / "snapshot_input.json"
    assert expected_path.exists()
    assert payload_path.exists()

    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    snapshot = _snapshot_from_fixture(payload)

    rendered = render_wiki(snapshot)
    actual_page_hashes = {p.path: p.sha256 for p in rendered.pages}
    actual_page_bytes = {
        p.path: hashlib.sha256(p.content.encode("utf-8")).hexdigest() for p in rendered.pages
    }

    # Golden hash contract: stored hashes must match deterministic render output.
    assert actual_page_hashes == expected["page_sha256"]
    assert actual_page_bytes == expected["page_sha256"]
    assert rendered.manifest_sha256 == expected["manifest_sha256"]

    # Safety invariants also hold for golden input.
    all_text = "\n".join(p.content for p in rendered.pages)
    assert "<script" not in all_text.lower()
    assert "javascript:" not in all_text.lower()
    for page in rendered.pages:
        assert_safe_rendered_text(page.content)


