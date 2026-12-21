from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbNotFoundError, CkbRepository
from app.models import ckb as ckb_models  # noqa: F401
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb.evidencepack_adapter import (
    SOURCE_CKB_SHADOW,
    CkbShadowCaseScopeError,
    CkbShadowDataError,
    EvidencePackShadowAdapter,
    ShadowEvidencePack,
)
from app.services.ckb.query_port import RepositoryCkbQueryPort


class StubCkbQueryPort:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls: list[dict[str, Any]] = []

    def query_records(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append({"case_id": case_id, "question": question, "version": version})
        return dict(self.payload)


class StubSourceSpanPort:
    def __init__(self, spans: list[dict[str, Any]]) -> None:
        self.spans = spans
        self.calls: list[dict[str, Any]] = []

    def list_source_spans(
        self,
        *,
        case_id: str,
        source_span_ids: Sequence[str] | None = None,
    ) -> Sequence[Mapping[str, Any]]:
        self.calls.append(
            {
                "case_id": case_id,
                "source_span_ids": list(source_span_ids) if source_span_ids is not None else None,
            }
        )
        rows: list[dict[str, Any]] = [dict(span) for span in self.spans]
        if source_span_ids is None:
            return rows
        wanted = set(source_span_ids)
        return [row for row in rows if str(row.get("source_span_id")) in wanted]


def _sample_payload(*, case_id: str = "case-1") -> dict[str, Any]:
    return {
        "case_id": case_id,
        "wiki_version_id": "wiki-v1",
        "build_id": "build-1",
        "publication_status": "published",
        "is_current": True,
        "case_number": "A-01",
        "court_name": "Court",
        "category": "civil",
        "participants": ["Ivanov"],
        "amounts": ["1000"],
        "dates": ["2026-01-01"],
        "documents": {"claim.pdf": "text"},
        "source_spans": [
            {
                "case_id": case_id,
                "source_span_id": "span-1",
                "document_id": "doc-1",
                "document_filename": "claim.pdf",
                "page_no": 2,
                "char_start": 10,
                "char_end": 20,
                "validation_status": "verified",
                "anchor_confidence": 1.0,
                "quote_sha256": "h1",
                "source_type": "DOCUMENT_TEXT",
            }
        ],
        "assertions": [
            {
                "case_id": case_id,
                "assertion_id": "assert-1",
                "assertion_type": "DOCUMENT_STATEMENT",
                "review_status": "pending",
                "verification_status": "verified",
                "truth_status": "UNDETERMINED",
                "source_evidence_ids": ["span-1"],
                "text": "Plaintiff paid 1000.",
                "amounts": ["1000"],
            }
        ],
        "events": [],
        "questions": [],
        "contradictions": [],
    }


def test_candidate_pack_has_compatible_shape_and_ckb_metadata() -> None:
    port = StubCkbQueryPort(_sample_payload())
    adapter = EvidencePackShadowAdapter(query_port=port)

    pack = adapter.build_candidate_pack(case_id="case-1", question="what happened", version="wiki-v1")

    assert isinstance(pack, ShadowEvidencePack)
    assert pack.source == SOURCE_CKB_SHADOW
    assert pack.case_id == "case-1"
    assert pack.case_number == "A-01"
    assert pack.court_name == "Court"
    assert pack.category == "civil"
    assert pack.wiki_version_id == "wiki-v1"
    assert pack.participants == ["Ivanov"]
    assert pack.amounts == ["1000"]
    assert pack.dates == ["2026-01-01"]
    assert pack.documents == {"claim.pdf": "text"}
    assert pack.categories_present() == ["evidence"]

    item = pack.items[0]
    assert item.category == "evidence"
    assert item.text == "Plaintiff paid 1000."
    assert item.source_document == "claim.pdf"
    assert item.source_type == "DOCUMENT_TEXT"
    assert item.page == 2
    assert item.chunk_anchor == "doc-1"
    assert item.record_id == "assert-1"
    assert item.record_type == "assertion"
    assert item.source_span_ids == ["span-1"]
    assert item.verification_status == "verified"
    assert item.review_status == "pending"
    assert item.case_id == "case-1"
    assert item.provenance["source"] == SOURCE_CKB_SHADOW
    assert item.citation == "claim.pdf, p. 2, record=assert-1"

    payload = pack.to_dict()
    assert payload["source"] == SOURCE_CKB_SHADOW
    assert payload["case_id"] == "case-1"
    assert payload["items"][0]["source_span_ids"] == ["span-1"]
    assert payload["items"][0]["verification_status"] == "verified"
    assert payload["provenance"]["question"] == "what happened"
    assert port.calls == [{"case_id": "case-1", "question": "what happened", "version": "wiki-v1"}]


def test_candidate_context_preserves_source_refs() -> None:
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(_sample_payload()))

    context = adapter.build_candidate_context(case_id="case-1")

    assert context["case_id"] == "case-1"
    assert context["source"] == SOURCE_CKB_SHADOW
    assert context["items"][0]["fact_id"] == "assert-1"
    assert context["items"][0]["evidence_id"] == "span-1"
    assert context["items"][0]["document_id"] == "doc-1"
    assert context["items"][0]["source_span_ids"] == ["span-1"]
    assert context["items"][0]["verification_status"] == "verified"
    assert context["items"][0]["review_status"] == "pending"


def test_case_scope_fail_closed_on_missing_case_id() -> None:
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(_sample_payload()))
    with pytest.raises(CkbShadowCaseScopeError):
        adapter.build_candidate_pack(case_id="")


def test_case_scope_fail_closed_on_payload_case_mismatch() -> None:
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(_sample_payload(case_id="case-other")))
    with pytest.raises(CkbShadowCaseScopeError):
        adapter.build_candidate_pack(case_id="case-1")


def test_case_scope_fail_closed_on_cross_case_span() -> None:
    payload = _sample_payload()
    payload["source_spans"][0]["case_id"] = "case-other"
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(payload))
    with pytest.raises(CkbShadowCaseScopeError):
        adapter.build_candidate_pack(case_id="case-1")


def test_case_scope_fail_closed_on_cross_case_assertion() -> None:
    payload = _sample_payload()
    payload["assertions"][0]["case_id"] = "case-other"
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(payload))
    with pytest.raises(CkbShadowCaseScopeError):
        adapter.build_candidate_pack(case_id="case-1")


def test_fail_closed_on_missing_source_span_reference() -> None:
    payload = _sample_payload()
    payload["assertions"][0]["source_evidence_ids"] = ["span-missing"]
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(payload))
    with pytest.raises(CkbShadowDataError, match="missing source span"):
        adapter.build_candidate_pack(case_id="case-1")


def test_fail_closed_on_unverified_span() -> None:
    payload = _sample_payload()
    payload["source_spans"][0]["validation_status"] = "unverified"
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(payload))
    with pytest.raises(CkbShadowDataError, match="non-verified"):
        adapter.build_candidate_pack(case_id="case-1")


def test_fail_closed_when_assertion_has_no_span_refs() -> None:
    payload = _sample_payload()
    payload["assertions"][0]["source_evidence_ids"] = []
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(payload))
    with pytest.raises(CkbShadowDataError, match="no source span references"):
        adapter.build_candidate_pack(case_id="case-1")


def test_uses_source_span_port_when_payload_has_no_spans() -> None:
    payload = _sample_payload()
    payload.pop("source_spans")
    span_port = StubSourceSpanPort(
        [
            {
                "case_id": "case-1",
                "source_span_id": "span-1",
                "document_id": "doc-1",
                "document_filename": "claim.pdf",
                "page_no": 2,
                "validation_status": "verified",
                "quote_sha256": "h1",
            }
        ]
    )
    adapter = EvidencePackShadowAdapter(
        query_port=StubCkbQueryPort(payload),
        source_span_port=span_port,
    )

    pack = adapter.build_candidate_pack(case_id="case-1")

    assert pack.items[0].source_span_ids == ["span-1"]
    assert span_port.calls == [{"case_id": "case-1", "source_span_ids": None}]


def test_comparison_trace_has_rag_placeholder_and_no_claims() -> None:
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(_sample_payload()))

    trace = adapter.build_comparison_trace(case_id="case-1", question="q1")

    payload = trace.to_dict()
    assert payload["case_id"] == "case-1"
    assert payload["candidate_pack"]["source"] == SOURCE_CKB_SHADOW
    assert payload["rag_reference"]["source"] == "rag_baseline_placeholder"
    assert payload["rag_reference"]["status"] == "not_executed"
    assert payload["comparison"]["claims"] == "no_product_claims"
    assert payload["comparison"]["production_used"] is False


def test_no_production_draft_imports_in_adapter_module() -> None:
    module_path = Path(__file__).resolve().parents[1] / "app" / "services" / "ckb" / "evidencepack_adapter.py"
    source = module_path.read_text(encoding="utf-8")
    forbidden = [
        "app.services.draft_service",
        "app.agents.draft_agent",
        "app.agents.pipeline",
        "app.orchestrator",
        "app.rag",
        "build_evidence_pack",
        "DraftService",
    ]
    for token in forbidden:
        assert token not in source, token


def test_adapter_does_not_write_payload_objects() -> None:
    payload = _sample_payload()
    original = json.loads(json.dumps(payload))
    adapter = EvidencePackShadowAdapter(query_port=StubCkbQueryPort(payload))

    adapter.build_candidate_pack(case_id="case-1")

    assert payload == original


def _load_script_main() -> Any:
    import importlib.util
    import sys

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "ckb_shadow_eval.py"
    spec = importlib.util.spec_from_file_location("ckb_shadow_eval_script", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.main


def test_script_main_outputs_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(_sample_payload()), encoding="utf-8")

    main = _load_script_main()

    code = main(["--input-json", str(input_path), "--case-id", "case-1", "--question", "q"])

    assert code == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["status"] == "ok"
    assert data["trace"]["candidate_pack"]["source"] == SOURCE_CKB_SHADOW
    assert data["trace"]["rag_reference"]["status"] == "not_executed"


def test_script_main_fails_closed_on_case_mismatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(_sample_payload(case_id="case-2")), encoding="utf-8")

    main = _load_script_main()

    code = main(["--input-json", str(input_path), "--case-id", "case-1"])

    assert code == 2
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["status"] == "error"
    assert data["error"]["type"] == "CkbShadowCaseScopeError"


# --- DB-backed port (SQLite) ---


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    db_path = tmp_path / "ckb_adapter_test.db"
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
    case = Case(
        case_number=f"A-{suffix or '1'}",
        court_name="Court",
        case_type="civil",
        category="test",
    )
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
        sha256=("a" * 63) + (suffix[:1] or "0"),
    )
    session.add(doc)
    await session.flush()
    return case, doc


def _now() -> datetime:
    return datetime.now(UTC)


async def _seed_published_snapshot(
    session: AsyncSession,
    *,
    case: Case,
    doc: CaseDocument,
    span_status: str = "verified",
    assertion_text: str = "Plaintiff paid 1000.",
) -> dict[str, str]:
    repo = CkbRepository(session)
    version = await repo.create_document_version(
        case_id=case.id,
        document_id=doc.id,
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
    await repo.upsert_canonical_text(
        case_id=case.id,
        document_version_id=version.id,
        canonical_text_version="canon-v1",
        normalization_version="norm-v1",
        canonical_text="hello",
        canonical_text_hash="2" * 64,
        page_map_json=[{"page_no": 1, "page_start_offset": 0, "page_end_offset": 5}],
    )
    span = await repo.create_source_span(
        case_id=case.id,
        document_id=doc.id,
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
        validation_status=span_status,
        validator="test",
        validated_at=_now(),
        source_kind="document_page",
    )
    build = await repo.create_build_run(
        case_id=case.id,
        run_id=uuid.uuid4(),
        status="published",
        mode="build_only",
        started_at=_now(),
        finished_at=_now(),
        input_snapshot_hash="in-1",
        document_manifest_ids=[str(doc.id)],
        document_version_ids=[str(version.id)],
        source_hashes_json={},
        component_versions_json={"schema": "v1"},
        renderer_version="r1",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key=f"build-{case.id}",
    )
    wiki_version = await repo.create_wiki_version(
        case_id=case.id,
        wiki_build_id=build.id,
        publication_status="staged",
        is_current=False,
        previous_version_id=None,
        published_at=None,
        snapshot_path=f"snap/{build.id}",
        current_pointer="CURRENT",
        manifest_sha256="m" * 64,
        content_checksum_json={},
        page_index_json=[],
        input_snapshot_hash="in-1",
        builder_version="b1",
        compat_notes=None,
    )
    await repo.publish_wiki_version_candidate(
        case.id, wiki_version.id, publish_idempotency_key=f"pub-{case.id}"
    )
    await repo.create_assertion(
        case_id=case.id,
        subject="Plaintiff",
        subject_entity_id=None,
        predicate="paid",
        object="1000",
        object_entity_id=None,
        assertion_type="DOCUMENT_STATEMENT",
        modality="asserted",
        polarity="positive",
        source_evidence_ids=[str(span.id)],
        event_id=None,
        time_scope_json=None,
        valid_time=None,
        recorded_at=_now(),
        verification_status="verified",
        truth_status="UNDETERMINED",
        review_status="pending",
        confidence=0.9,
        supersedes_assertion_id=None,
        superseded_by_assertion_id=None,
        provenance_json={"seed": "test", "text": assertion_text},
        created_by="test",
    )
    await session.commit()
    return {
        "case_id": str(case.id),
        "wiki_version_id": str(wiki_version.id),
        "build_id": str(build.id),
        "span_id": str(span.id),
    }


@pytest.mark.asyncio
async def test_db_port_published_snapshot_builds_candidate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="a")
        seeded = await _seed_published_snapshot(session, case=case, doc=doc)

    async with session_factory() as session:
        adapter = EvidencePackShadowAdapter(
            query_port=RepositoryCkbQueryPort(session=session)
        )
        pack = await adapter.abuild_candidate_pack(case_id=seeded["case_id"])

    assert pack.source == SOURCE_CKB_SHADOW
    assert pack.case_id == seeded["case_id"]
    assert pack.wiki_version_id == seeded["wiki_version_id"]
    assert len(pack.items) == 1
    item = pack.items[0]
    assert item.case_id == seeded["case_id"]
    assert item.source_span_ids == [seeded["span_id"]]
    assert item.verification_status == "verified"
    assert item.review_status == "pending"
    assert item.text  # has text from subject/predicate/object
    assert item.provenance["source"] == SOURCE_CKB_SHADOW
    assert item.provenance["case_id"] == seeded["case_id"]


@pytest.mark.asyncio
async def test_db_port_rejects_non_verified_span(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="b")
        seeded = await _seed_published_snapshot(
            session, case=case, doc=doc, span_status="unverified"
        )

    async with session_factory() as session:
        adapter = EvidencePackShadowAdapter(
            query_port=RepositoryCkbQueryPort(session=session)
        )
        with pytest.raises(CkbShadowDataError, match="non-verified"):
            await adapter.abuild_candidate_pack(case_id=seeded["case_id"])


@pytest.mark.asyncio
async def test_db_port_rejects_cross_case_access(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        case_a, doc_a = await _make_case_and_document(session, suffix="c")
        case_b, _doc_b = await _make_case_and_document(session, suffix="d")
        await _seed_published_snapshot(session, case=case_a, doc=doc_a)

    async with session_factory() as session:
        adapter = EvidencePackShadowAdapter(
            query_port=RepositoryCkbQueryPort(session=session)
        )
        # case_b has no published snapshot; must fail closed (no cross-case leakage)
        with pytest.raises(CkbNotFoundError):
            await adapter.abuild_candidate_pack(case_id=str(case_b.id))


@pytest.mark.asyncio
async def test_db_port_is_read_only_no_writes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="e")
        seeded = await _seed_published_snapshot(session, case=case, doc=doc)

    async def _counts(sess: AsyncSession) -> dict[str, int]:
        out: dict[str, int] = {}
        for name, model in {
            "assertions": ckb_models.CkbAssertion,
            "spans": ckb_models.CkbSourceSpan,
            "events": ckb_models.CkbEvent,
            "questions": ckb_models.CkbQuestion,
            "contradictions": ckb_models.CkbContradiction,
            "wiki_versions": ckb_models.CkbWikiVersion,
        }.items():
            out[name] = int((await sess.execute(select(func.count()).select_from(model))).scalar_one())
        return out

    async with session_factory() as session:
        before = await _counts(session)

    async with session_factory() as session:
        adapter = EvidencePackShadowAdapter(
            query_port=RepositoryCkbQueryPort(session=session)
        )
        await adapter.abuild_candidate_pack(case_id=seeded["case_id"])
        # no commit

    async with session_factory() as session:
        after = await _counts(session)

    assert after == before
