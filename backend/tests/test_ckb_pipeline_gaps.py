from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import ckb as ckb_models  # noqa: F401
from app.models.ckb import CkbQuestion
from app.models.entities import (
    Base,
    Case,
    CaseDocument,
    CaseEvidenceSpan,
    CaseFact,
    DocumentManifest,
    DocumentPage,
)
from app.services.ckb.build_pipeline import run_ckb_build
from app.services.ckb.canonical_text import sha256_text


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> Any:
    db_path = tmp_path / "ckb_pipeline_gaps_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unverified_or_missing_anchor_creates_blocking_question(session_factory: Any) -> None:
    async with session_factory() as session:
        case = Case(case_number="G-1", court_name="Court", case_type="civil", category="test")
        session.add(case)
        await session.flush()
        doc = CaseDocument(
            case_id=case.id,
            filename="g.txt",
            document_type="OTHER",
            mime_type="text/plain",
            page_count=1,
            text="Hello world",
            metadata_json={},
            sha256=sha256_text("Hello world"),
        )
        session.add(doc)
        await session.flush()
        manifest = DocumentManifest(
            case_id=case.id,
            case_document_id=doc.id,
            original_filename="g.txt",
            stored_filename="g.txt",
            storage_path="/tmp/g.txt",
            media_type="text/plain",
            source_hash=doc.sha256,
            file_size=11,
            status="completed",
            document_version=1,
        )
        session.add(manifest)
        await session.flush()
        page = DocumentPage(
            case_id=case.id,
            manifest_id=manifest.id,
            case_document_id=doc.id,
            page_number=1,
            page_label="1",
            text="Hello world",
            text_hash=sha256_text("Hello world"),
            extraction_method="native",
            needs_review=False,
            metadata_json={},
        )
        session.add(page)
        await session.flush()

        # Broken anchor: offsets do not match quote/hash -> must not be verified, must create blocking question.
        bad_span = CaseEvidenceSpan(
            case_id=case.id,
            document_id=doc.id,
            manifest_id=manifest.id,
            page_id=page.id,
            span_id=None,
            chunk_id=None,
            source_ref="g.txt",
            page_number=1,
            page_label="1",
            char_start=0,
            char_end=5,
            quote="WRONG",
            text_hash=sha256_text("WRONG"),
            extraction_method="native",
            confidence=1.0,
            status="active",
            metadata_json={},
        )
        session.add(bad_span)
        await session.flush()

        # Fact with no evidence links -> missing evidence blocking question.
        session.add(
            CaseFact(
                case_id=case.id,
                fact_type="claim",
                normalized_value={"value": "something"},
                party_role="plaintiff",
                event_date=None,
                status="active",
                confidence=0.5,
                source="test",
                evidence_span_ids=[],
                legacy_source={},
                metadata_json={},
            )
        )
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        await run_ckb_build(session, case_id=case_id, idempotency_key="build-gaps")
        await session.commit()

    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
        assert questions
        blocking = [q for q in questions if q.blocking_reason]
        assert blocking
        assert any(
            "source" in (q.question_type or "") or "missing_evidence" in q.question_type
            for q in blocking
        )
        assert all(q.status == "open" for q in blocking)


def test_ckb_pipeline_modules_have_no_production_draft_rag_imports() -> None:
    root = Path(__file__).resolve().parents[1] / "app" / "services" / "ckb"
    forbidden = [
        "app.services.draft_service",
        "app.agents",
        "app.rag",
        "app.orchestrator",
        "app.api",
        "app.evaluation",
        "openai",
        "httpx",
        "ollama",
    ]
    for name in [
        "canonical_text.py",
        "source_verifier.py",
        "build_pipeline.py",
        "gap_resolver.py",
        "consolidator.py",
    ]:
        text = (root / name).read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{name} contains forbidden import/token: {token}"
