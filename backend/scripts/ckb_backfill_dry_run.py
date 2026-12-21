"""Dry-run harness for CKB legacy backfill on synthetic fixture (no production writes).

Loads a synthetic legacy case fixture into a temporary SQLite DB, runs the existing
CKB build pipeline, and reports counts/hashes. The temp DB is discarded on exit.

Scope: P0-A/P0-B/P0-C projection via existing build pipeline only. No publish.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.models import ckb as _ckb_models  # noqa: F401, E402
from app.models.ckb import (  # noqa: E402
    CkbAssertion,
    CkbAssertionEvidenceLink,
    CkbBuildRun,
    CkbCanonicalText,
    CkbDocumentVersion,
    CkbEvent,
    CkbEventMention,
    CkbLegacyMapping,
    CkbQuestion,
    CkbSourceSpan,
)
from app.models.entities import (  # noqa: E402
    Base,
    Case,
    CaseDocument,
    CaseEvent,
    CaseEvidenceSpan,
    CaseFact,
    DocumentManifest,
    DocumentPage,
)
from app.services.ckb.build_pipeline import run_ckb_build  # noqa: E402
from app.services.ckb.canonical_text import sha256_text  # noqa: E402


def _load_fixture(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("fixture must be a JSON object")
    if "case" not in data or "documents" not in data:
        raise ValueError("fixture must contain 'case' and 'documents'")
    return data


async def load_fixture_case(session: AsyncSession, fixture: dict[str, Any]) -> Case:
    case_data = fixture["case"]
    case = Case(
        case_number=str(case_data.get("case_number", "FIXTURE-1")),
        court_name=str(case_data.get("court_name", "Fixture Court")),
        case_type=str(case_data.get("case_type", "civil")),
        category=str(case_data.get("category", "fixture")),
    )
    session.add(case)
    await session.flush()

    for doc_data in fixture.get("documents", []):
        filename = str(doc_data.get("filename", "document.txt"))
        pages = [str(p) for p in doc_data.get("pages", [])]
        full_text = "\n".join(pages)
        doc = CaseDocument(
            case_id=case.id,
            filename=filename,
            document_type=str(doc_data.get("document_type", "OTHER")),
            mime_type=str(doc_data.get("mime_type", "text/plain")),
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
            storage_path=f"fixture://{filename}",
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
            page = DocumentPage(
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
            session.add(page)
            page_rows.append(page)
        await session.flush()

        for span_data in doc_data.get("spans", []):
            page_no = int(span_data.get("page_number", 1))
            page_row = next((p for p in page_rows if p.page_number == page_no), None)
            quote = str(span_data.get("quote", ""))
            char_start = span_data.get("char_start")
            char_end = span_data.get("char_end")
            session.add(
                CaseEvidenceSpan(
                    case_id=case.id,
                    document_id=doc.id,
                    manifest_id=manifest.id,
                    page_id=page_row.id if page_row else None,
                    span_id=None,
                    chunk_id=None,
                    source_ref=filename,
                    page_number=page_no,
                    page_label=str(page_no),
                    char_start=int(char_start) if char_start is not None else None,
                    char_end=int(char_end) if char_end is not None else None,
                    quote=quote,
                    text_hash=sha256_text(quote) if quote else None,
                    extraction_method=str(span_data.get("extraction_method", "fixture")),
                    confidence=(
                        float(span_data["confidence"])
                        if span_data.get("confidence") is not None
                        else None
                    ),
                    status=str(span_data.get("status", "active")),
                    metadata_json={},
                )
            )
        await session.flush()

        for fact_data in doc_data.get("facts", []):
            session.add(
                CaseFact(
                    case_id=case.id,
                    fact_type=str(fact_data.get("fact_type", "fact")),
                    normalized_value=fact_data.get("normalized_value", {}),
                    party_role=fact_data.get("party_role"),
                    event_date=None,
                    status=str(fact_data.get("status", "active")),
                    confidence=(
                        float(fact_data["confidence"])
                        if fact_data.get("confidence") is not None
                        else None
                    ),
                    source=str(fact_data.get("source", "fixture")),
                    evidence_span_ids=fact_data.get("evidence_span_ids", []),
                    legacy_source={"source": "fixture"},
                    metadata_json={},
                )
            )
        await session.flush()

        for event_data in doc_data.get("events", []):
            session.add(
                CaseEvent(
                    case_id=case.id,
                    event_type=str(event_data.get("event_type", "event")),
                    title=str(event_data.get("title", "")),
                    normalized_summary=str(event_data.get("title", "")),
                    status=str(event_data.get("status", "active")),
                    confidence=(
                        float(event_data["confidence"])
                        if event_data.get("confidence") is not None
                        else None
                    ),
                    primary_date=None,
                    primary_date_from=None,
                    primary_date_to=None,
                    primary_amount_minor_units=None,
                    primary_currency=None,
                    location_text=None,
                    participant_ids=[],
                    identity_key=str(event_data.get("identity_key", "")) or None,
                    identity_version=str(event_data.get("identity_version", "v1")),
                    merge_group_id=None,
                    merged_into_event_id=None,
                    attributes_json={},
                    review_required=False,
                    review_reason="",
                )
            )
        await session.flush()

    await session.commit()
    return case


async def _count(session: AsyncSession, stmt: Any) -> int:
    return int((await session.execute(stmt)).scalar_one())


async def collect_ckb_report(session: AsyncSession, *, case_id: Any) -> dict[str, Any]:
    versions = list(
        (
            await session.execute(
                select(CkbDocumentVersion)
                .where(CkbDocumentVersion.case_id == case_id)
                .order_by(CkbDocumentVersion.created_at, CkbDocumentVersion.id)
            )
        )
        .scalars()
        .all()
    )
    spans = list(
        (
            await session.execute(
                select(CkbSourceSpan)
                .where(CkbSourceSpan.case_id == case_id)
                .order_by(CkbSourceSpan.created_at, CkbSourceSpan.id)
            )
        )
        .scalars()
        .all()
    )
    mappings = list(
        (
            await session.execute(
                select(CkbLegacyMapping)
                .where(CkbLegacyMapping.case_id == case_id)
                .order_by(CkbLegacyMapping.legacy_table, CkbLegacyMapping.legacy_id)
            )
        )
        .scalars()
        .all()
    )
    build_runs = list(
        (
            await session.execute(
                select(CkbBuildRun)
                .where(CkbBuildRun.case_id == case_id)
                .order_by(CkbBuildRun.created_at)
            )
        )
        .scalars()
        .all()
    )

    span_status_counts = {
        "verified": 0,
        "unverified": 0,
        "ambiguous": 0,
        "invalid": 0,
        "stale": 0,
    }
    for span in spans:
        status = str(span.validation_status)
        span_status_counts[status] = span_status_counts.get(status, 0) + 1

    version_hashes = [
        {
            "version_id": str(v.id),
            "document_id": str(v.document_id),
            "source_text_hash": v.source_text_hash,
            "canonical_text_hash": v.canonical_text_hash,
            "canonical_text_version": v.canonical_text_version,
            "status": v.status,
        }
        for v in versions
    ]

    return {
        "case_id": str(case_id),
        "counts": {
            "documents": await _count(
                session,
                select(func.count())
                .select_from(CaseDocument)
                .where(CaseDocument.case_id == case_id),
            ),
            "versions": len(versions),
            "canonical_texts": await _count(
                session,
                select(func.count())
                .select_from(CkbCanonicalText)
                .where(CkbCanonicalText.case_id == case_id),
            ),
            "spans_total": len(spans),
            "spans_verified": span_status_counts.get("verified", 0),
            "spans_unverified": span_status_counts.get("unverified", 0),
            "spans_ambiguous": span_status_counts.get("ambiguous", 0),
            "spans_invalid": span_status_counts.get("invalid", 0),
            "spans_stale": span_status_counts.get("stale", 0),
            "assertions": await _count(
                session,
                select(func.count())
                .select_from(CkbAssertion)
                .where(CkbAssertion.case_id == case_id),
            ),
            "assertion_links": await _count(
                session,
                select(func.count())
                .select_from(CkbAssertionEvidenceLink)
                .where(CkbAssertionEvidenceLink.case_id == case_id),
            ),
            "events": await _count(
                session,
                select(func.count()).select_from(CkbEvent).where(CkbEvent.case_id == case_id),
            ),
            "event_mentions": await _count(
                session,
                select(func.count())
                .select_from(CkbEventMention)
                .where(CkbEventMention.case_id == case_id),
            ),
            "questions": await _count(
                session,
                select(func.count()).select_from(CkbQuestion).where(CkbQuestion.case_id == case_id),
            ),
            "legacy_mappings": len(mappings),
            "build_runs": len(build_runs),
        },
        "span_status_counts": span_status_counts,
        "version_hashes": version_hashes,
        "build_runs": [
            {
                "id": str(r.id),
                "status": r.status,
                "mode": r.mode,
                "idempotency_key": r.idempotency_key,
                "input_snapshot_hash": r.input_snapshot_hash,
                "counters": r.counters_json,
            }
            for r in build_runs
        ],
    }


async def run_dry_run(*, fixture_path: Path) -> dict[str, Any]:
    fixture = _load_fixture(fixture_path)
    with tempfile.TemporaryDirectory(prefix="ckb_backfill_dry_run_") as tmp:
        db_path = Path(tmp) / "dry_run.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

            async with factory() as session:
                case = await load_fixture_case(session, fixture)
                case_id = case.id

            async with factory() as session:
                first = await run_ckb_build(session, case_id=case_id, idempotency_key="dry-run-v1")
                await session.commit()
                first_report_data = await collect_ckb_report(session, case_id=case_id)

            async with factory() as session:
                second = await run_ckb_build(session, case_id=case_id, idempotency_key="dry-run-v1")
                await session.commit()
                second_report_data = await collect_ckb_report(session, case_id=case_id)

            async with factory() as session:
                isolation_case = Case(
                    case_number="ISOLATION-CONTROL",
                    court_name="Fixture Court",
                    case_type="civil",
                    category="fixture",
                )
                session.add(isolation_case)
                await session.commit()
                isolation_case_id = isolation_case.id
                isolation_report = await collect_ckb_report(session, case_id=isolation_case_id)

            return {
                "fixture": str(fixture_path),
                "db_path": str(db_path),
                "temp_db_discarded": True,
                "no_production_writes": True,
                "dry_run_mode": "temp_sqlite_only_no_publish",
                "first_run": {
                    "build_run_id": str(first.build_run_id),
                    "reused_existing_build": first.reused_existing_build,
                    "input_snapshot_hash": first.input_snapshot_hash,
                    "counters": first.counters.as_dict(),
                    "warnings": list(first.warnings),
                    "report": first_report_data,
                },
                "second_run": {
                    "build_run_id": str(second.build_run_id),
                    "reused_existing_build": second.reused_existing_build,
                    "input_snapshot_hash": second.input_snapshot_hash,
                    "counters": second.counters.as_dict(),
                    "warnings": list(second.warnings),
                    "report": second_report_data,
                },
                "idempotency": {
                    "same_build_run_id": str(first.build_run_id) == str(second.build_run_id),
                    "same_input_snapshot_hash": (
                        first.input_snapshot_hash == second.input_snapshot_hash
                    ),
                    "same_counts": first_report_data["counts"] == second_report_data["counts"],
                    "second_reused_existing_build": second.reused_existing_build,
                },
                "case_isolation": {
                    "control_case_id": str(isolation_case_id),
                    "control_case_counts": isolation_report["counts"],
                    "control_case_has_no_ckb_rows": (
                        isolation_report["counts"]["versions"] == 0
                        and isolation_report["counts"]["spans_total"] == 0
                        and isolation_report["counts"]["assertions"] == 0
                        and isolation_report["counts"]["events"] == 0
                        and isolation_report["counts"]["legacy_mappings"] == 0
                        and isolation_report["counts"]["build_runs"] == 0
                    ),
                },
            }
        finally:
            await engine.dispose()


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="Path to synthetic fixture JSON",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write JSON report",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv or sys.argv[1:])
    result = asyncio.run(run_dry_run(fixture_path=args.fixture))
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    print(payload)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
