from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import ckb as ckb_models  # noqa: F401
from app.models.ckb import (
    CkbAssertion,
    CkbEventMention,
    CkbLegacyMapping,
    CkbQuestion,
    CkbSourceSpan,
)
from app.models.entities import (
    Base,
    Case,
    CaseDocument,
    CaseEvent,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
    DocumentManifest,
    DocumentPage,
)
from app.models.entities import (
    CaseEventMention as LegacyEventMention,
)
from app.services.ckb.build_pipeline import run_ckb_build
from app.services.ckb.canonical_text import build_canonical_text, sha256_text
from app.services.ckb.source_verifier import SourceSpanVerificationInput, verify_source_span


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> Any:
    db_path = tmp_path / "ckb_pipeline_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case(session: AsyncSession, *, suffix: str) -> Case:
    case = Case(case_number=f"A-{suffix}", court_name="Court", case_type="civil", category="test")
    session.add(case)
    await session.flush()
    return case


async def _make_document_with_pages(
    session: AsyncSession,
    *,
    case: Case,
    filename: str,
    pages: list[str],
) -> tuple[CaseDocument, DocumentManifest, list[DocumentPage]]:
    full_text = "\n".join(pages)
    doc = CaseDocument(
        case_id=case.id,
        filename=filename,
        document_type="OTHER",
        mime_type="text/plain",
        page_count=len(pages),
        text=full_text,
        metadata_json={},
        sha256=sha256_text(full_text),
    )
    session.add(doc)
    await session.flush()
    manifest = DocumentManifest(
        case_id=case.id,
        case_document_id=doc.id,
        original_filename=filename,
        stored_filename=filename,
        storage_path=f"/tmp/{filename}",
        media_type="text/plain",
        source_hash=doc.sha256,
        file_size=len(full_text.encode("utf-8")),
        status="completed",
        document_version=1,
    )
    session.add(manifest)
    await session.flush()
    page_rows: list[DocumentPage] = []
    for idx, text in enumerate(pages, start=1):
        row = DocumentPage(
            case_id=case.id,
            manifest_id=manifest.id,
            case_document_id=doc.id,
            page_number=idx,
            page_label=str(idx),
            text=text,
            text_hash=sha256_text(text),
            extraction_method="native",
            needs_review=False,
            metadata_json={},
        )
        session.add(row)
        page_rows.append(row)
    await session.flush()
    return doc, manifest, page_rows


def test_canonical_builder_page_map_and_hash_are_deterministic() -> None:
    pages = [
        {"id": "p2", "page_no": 2, "text": "Second page"},
        {"id": "p1", "page_no": 1, "text": "First page"},
    ]
    first = build_canonical_text(pages)
    second = build_canonical_text(list(reversed(pages)))

    assert first.canonical_text == second.canonical_text
    assert first.canonical_text_hash == second.canonical_text_hash
    assert first.page_map == second.page_map
    assert first.page_count == 2
    # page 1 comes first
    assert first.page_map[0]["page_no"] == 1
    assert first.page_map[1]["page_no"] == 2
    assert first.canonical_text.startswith("First page")
    assert "[[CKB_PAGE_BREAK:2]]" in first.canonical_text
    # offsets point to actual slices
    p1 = first.page_map[0]
    p2 = first.page_map[1]
    assert first.canonical_text[p1["page_start_offset"] : p1["page_end_offset"]] == "First page"
    assert first.canonical_text[p2["page_start_offset"] : p2["page_end_offset"]] == "Second page"


def test_source_verifier_mismatch_out_of_bounds_and_fuzzy() -> None:
    canonical = "Hello world\nSecond line"
    exact_quote = "world"
    start = canonical.index(exact_quote)
    end = start + len(exact_quote)

    ok = verify_source_span(
        SourceSpanVerificationInput(
            canonical_text=canonical,
            char_start=start,
            char_end=end,
            quote_exact=exact_quote,
            quote_sha256=sha256_text(exact_quote),
        )
    )
    assert ok.status == "verified"
    assert ok.anchor_confidence == 1.0

    mismatch = verify_source_span(
        SourceSpanVerificationInput(
            canonical_text=canonical,
            char_start=start,
            char_end=end,
            quote_exact="WORLD!",
            quote_sha256=sha256_text("WORLD!"),
        )
    )
    assert mismatch.status in {"ambiguous", "unverified"}

    out_of_bounds = verify_source_span(
        SourceSpanVerificationInput(
            canonical_text=canonical,
            char_start=0,
            char_end=999,
            quote_exact=canonical,
            quote_sha256=sha256_text(canonical),
        )
    )
    assert out_of_bounds.status == "invalid"

    fuzzy = verify_source_span(
        SourceSpanVerificationInput(
            canonical_text="Hello   world",
            char_start=0,
            char_end=len("Hello   world"),
            quote_exact="Hello world",
            quote_sha256=sha256_text("Hello world"),
        )
    )
    assert fuzzy.status == "ambiguous"


@pytest.mark.asyncio
async def test_build_pipeline_is_idempotent_and_case_isolated(session_factory: Any) -> None:
    async with session_factory() as session:
        case_a = await _make_case(session, suffix="A")
        case_b = await _make_case(session, suffix="B")
        doc_a, manifest_a, pages_a = await _make_document_with_pages(
            session, case=case_a, filename="a.txt", pages=["Page one text", "Page two text"]
        )
        doc_b, manifest_b, pages_b = await _make_document_with_pages(
            session, case=case_b, filename="b.txt", pages=["Other case page"]
        )

        # Legacy evidence span with valid page-local offsets into page 1.
        quote = "one"
        char_start = pages_a[0].text.index(quote)
        char_end = char_start + len(quote)
        span_a = CaseEvidenceSpan(
            case_id=case_a.id,
            document_id=doc_a.id,
            manifest_id=manifest_a.id,
            page_id=pages_a[0].id,
            span_id=None,
            chunk_id=None,
            source_ref="a.txt",
            page_number=1,
            page_label="1",
            char_start=char_start,
            char_end=char_end,
            quote=quote,
            text_hash=sha256_text(quote),
            extraction_method="native",
            confidence=1.0,
            status="active",
            metadata_json={},
        )
        session.add(span_a)
        await session.flush()

        fact = CaseFact(
            case_id=case_a.id,
            fact_type="payment",
            normalized_value={"value": "100 USD"},
            party_role="plaintiff",
            event_date=None,
            status="active",
            confidence=0.9,
            source="test",
            evidence_span_ids=[str(span_a.id)],
            legacy_source={"source": "unit"},
            metadata_json={},
        )
        session.add(fact)
        await session.flush()
        session.add(
            CaseFactEvidenceLink(
                case_id=case_a.id,
                fact_id=fact.id,
                evidence_span_id=span_a.id,
                link_role="supports",
                quote_match_status="verified",
                confidence=0.9,
                metadata_json={},
            )
        )

        event = CaseEvent(
            case_id=case_a.id,
            event_type="payment",
            title="Payment made",
            normalized_summary="Payment made",
            status="active",
            confidence=0.8,
            primary_date=None,
            primary_date_from=None,
            primary_date_to=None,
            primary_amount_minor_units=None,
            primary_currency=None,
            location_text=None,
            participant_ids=[],
            identity_key="evt-1",
            identity_version="v1",
            merge_group_id=None,
            merged_into_event_id=None,
            attributes_json={},
            review_required=False,
            review_reason="",
        )
        session.add(event)
        await session.flush()
        session.add(
            LegacyEventMention(
                case_id=case_a.id,
                event_id=event.id,
                event_type="payment",
                mention_text="paid 100 USD",
                quote_text=quote,
                document_id=doc_a.id,
                evidence_span_id=span_a.id,
                source_ref="a.txt",
                page_number=1,
                char_start=char_start,
                char_end=char_end,
                document_date=None,
                factual_action_date=None,
                received_date=None,
                event_date_from=None,
                event_date_to=None,
                amount_minor_units=None,
                currency=None,
                actor_text=None,
                counterparty_text=None,
                location_text=None,
                confidence=0.8,
                extraction_method="test",
                extraction_model=None,
                status="active",
                normalization_json={},
                raw_payload={},
            )
        )
        await session.commit()

        case_a_id = case_a.id
        case_b_id = case_b.id
        fact_id = fact.id
        event_id = event.id

    async with session_factory() as session:
        first = await run_ckb_build(session, case_id=case_a_id, idempotency_key="build-a")
        await session.commit()
        first_build_id = first.build_run_id
        first_counters = first.counters.as_dict()

    async with session_factory() as session:
        second = await run_ckb_build(session, case_id=case_a_id, idempotency_key="build-a")
        await session.commit()
        assert second.reused_existing_build is True
        assert second.build_run_id == first_build_id

        assertions = list(
            (await session.execute(select(CkbAssertion).where(CkbAssertion.case_id == case_a_id)))
            .scalars()
            .all()
        )
        mentions = list(
            (
                await session.execute(
                    select(CkbEventMention).where(CkbEventMention.case_id == case_a_id)
                )
            )
            .scalars()
            .all()
        )
        mappings = list(
            (
                await session.execute(
                    select(CkbLegacyMapping).where(CkbLegacyMapping.case_id == case_a_id)
                )
            )
            .scalars()
            .all()
        )
        spans = list(
            (await session.execute(select(CkbSourceSpan).where(CkbSourceSpan.case_id == case_a_id)))
            .scalars()
            .all()
        )
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_a_id)))
            .scalars()
            .all()
        )

        assert len(assertions) == 1
        assert len(mentions) == 1
        assert len(spans) >= 1
        # no duplicate mapping rows for same target
        keys = {
            (m.legacy_table, m.legacy_id, m.ckb_table, str(m.ckb_id), m.mapping_type)
            for m in mappings
        }
        assert len(keys) == len(mappings)

        # case isolation: case B has no CKB rows
        assert (
            list(
                (
                    await session.execute(
                        select(CkbAssertion).where(CkbAssertion.case_id == case_b_id)
                    )
                )
                .scalars()
                .all()
            )
            == []
        )
        assert (
            list(
                (
                    await session.execute(
                        select(CkbSourceSpan).where(CkbSourceSpan.case_id == case_b_id)
                    )
                )
                .scalars()
                .all()
            )
            == []
        )

        # projection preserved provenance and no auto-truth
        assertion = assertions[0]
        assert assertion.truth_status == "UNDETERMINED"
        assert assertion.review_status == "pending"
        assert assertion.provenance_json["legacy_fact_id"] == str(fact_id)
        assert assertion.provenance_json["projection"] == "case_fact_to_ckb_assertion_v1"

        # question blocking dependency: open blocking questions exist when unresolved items present
        # (in this fixture mention has source span and fact has verified span, but there may be other questions)
        for q in questions:
            if q.status == "open":
                assert q.blocking_reason is not None

        # sanity: event mention projected
        mention = mentions[0]
        assert mention.anchor_text == "one"
        assert mention.event_id is not None
        assert first_counters["documents_seen"] == 1
        assert event_id is not None
