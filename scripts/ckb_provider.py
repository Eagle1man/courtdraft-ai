"""CKB benchmark provider adapter.

Maps published/current CKB projection (DB/port) to benchmark candidates.
Read-only; no production/storage mutation.

Supported inputs:
- projection JSON: {"<case_id>": {"case_id": ..., "source_spans": [...]}, ...}
- fixture-results JSON (case_id::question_id -> {candidates:[...]}) via from_fixture_results
- DB (sqlite/postgres URL or sqlite path) via async fetch + sync wrapper

Candidate fields: source_span_id, quote, status, case_id, document_id, source, score.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


class CkbProviderError(ValueError):
    """Fail-closed CKB provider error."""


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip()


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return default


def _normalize_case_id(value: Any, *, field: str = "case_id") -> str:
    text = _clean_text(value)
    if not text:
        raise CkbProviderError(f"{field} is required")
    return text


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def projection_candidate_from_span(
    span: Mapping[str, Any],
    *,
    expected_case_id: str,
    question_id: str = "",
    source: str = "ckb",
    default_score: float | None = None,
) -> dict[str, Any]:
    """Map a CKB source-span record to a benchmark candidate dict.

    Fail-closed on cross-case or missing required fields.
    """
    if not isinstance(span, Mapping):
        raise CkbProviderError("source span must be an object")

    span_case = _clean_text(span.get("case_id")) or expected_case_id
    if span_case != expected_case_id:
        raise CkbProviderError(
            f"cross-case span: expected case_id={expected_case_id}, got {span_case}"
        )

    source_span_id = _clean_text(span.get("source_span_id") or span.get("id"))
    if not source_span_id:
        raise CkbProviderError("source span missing source_span_id")

    document_id = _clean_text(span.get("document_id"))
    if not document_id:
        raise CkbProviderError(f"source span {source_span_id} missing document_id")

    quote = (
        _clean_text(span.get("quote"))
        or _clean_text(span.get("quote_exact"))
        or _clean_text(span.get("quote_normalized"))
        or _clean_text(span.get("text"))
    )
    if not quote:
        raise CkbProviderError(f"source span {source_span_id} missing quote")

    status = _clean_text(span.get("validation_status") or span.get("status")).lower() or "unknown"
    version_id = _clean_text(span.get("document_version_id") or span.get("version_id"))

    if default_score is None:
        score = _as_float(span.get("score"), default=_as_float(span.get("anchor_confidence"), 0.0))
    else:
        score = float(default_score)

    metadata = {
        "status": status,
        "validation_status": status,
        "anchor_confidence": span.get("anchor_confidence"),
        "quote_sha256": _clean_text(span.get("quote_sha256")) or None,
        "page_no": span.get("page_no"),
        "char_start": span.get("char_start"),
        "char_end": span.get("char_end"),
    }
    # Keep metadata compact and JSON-safe.
    metadata = {k: v for k, v in metadata.items() if v is not None}

    return {
        "case_id": expected_case_id,
        "question_id": question_id,
        "document_id": document_id,
        "source_span_id": source_span_id,
        "quote": quote,
        "score": score,
        "source": source,
        "version_id": version_id,
        "metadata": metadata,
    }


def candidates_from_projection(
    projection: Mapping[str, Any],
    *,
    expected_case_id: str,
    question_id: str = "",
    source: str = "ckb",
    allowed_statuses: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Extract benchmark candidates from a CKB projection dict.

    Accepts projection shapes:
    - {"case_id":..., "source_spans":[...]}
    - {"case_id":..., "candidates":[...]} (already candidate-like)
    """
    if not isinstance(projection, Mapping):
        raise CkbProviderError("projection must be an object")
    proj_case = _clean_text(projection.get("case_id")) or expected_case_id
    if proj_case != expected_case_id:
        raise CkbProviderError(
            f"cross-case projection: expected case_id={expected_case_id}, got {proj_case}"
        )

    raw_spans = projection.get("source_spans")
    raw_candidates = projection.get("candidates")
    items: list[Mapping[str, Any]] = []
    mode = "spans"
    if isinstance(raw_spans, list):
        items = [x for x in raw_spans if isinstance(x, Mapping)]
        if len(items) != len(raw_spans):
            raise CkbProviderError("projection.source_spans must contain objects")
    elif isinstance(raw_candidates, list):
        items = [x for x in raw_candidates if isinstance(x, Mapping)]
        if len(items) != len(raw_candidates):
            raise CkbProviderError("projection.candidates must contain objects")
        mode = "candidates"
    elif raw_spans is None and raw_candidates is None:
        items = []
    else:
        raise CkbProviderError("projection must contain source_spans or candidates list")

    out: list[dict[str, Any]] = []
    for item in items:
        # In candidate mode, respect explicit question_id only if present/matching.
        item_qid = _clean_text(item.get("question_id"))
        if mode == "candidates" and question_id and item_qid and item_qid != question_id:
            continue
        cand = projection_candidate_from_span(
            item,
            expected_case_id=expected_case_id,
            question_id=question_id or item_qid,
            source=_clean_text(item.get("source")) or source,
            default_score=_as_float(item["score"], 0.0) if "score" in item else None,
        )
        status = _clean_text((cand.get("metadata") or {}).get("status")).lower()
        if allowed_statuses is not None and status not in allowed_statuses:
            continue
        out.append(cand)

    out.sort(
        key=lambda c: (
            -float(c.get("score", 0.0)),
            str(c.get("document_id", "")),
            str(c.get("source_span_id", "")),
            str(c.get("quote", "")),
        )
    )
    return out


@dataclass
class CkbProjectionProvider:
    """Benchmark provider backed by CKB projections keyed by case_id."""

    projections_by_case_id: dict[str, dict[str, Any]]
    name: str = "ckb_projection"
    source: str = "ckb"
    allowed_statuses: set[str] | None = None

    def retrieve(self, case: dict[str, Any]) -> Any:
        # Lazy import to avoid hard dependency when only mapping helpers are used.
        benchmark_error, evidence_candidate, provider_result = _bench_types()

        case_id = _normalize_case_id(case.get("case_id"))
        question_id = _clean_text(case.get("question_id"))
        projection = self.projections_by_case_id.get(case_id)
        if projection is None:
            raise benchmark_error(f"missing CKB projection for case_id={case_id} ({self.name})")
        try:
            candidates_raw = candidates_from_projection(
                projection,
                expected_case_id=case_id,
                question_id=question_id,
                source=self.source,
                allowed_statuses=self.allowed_statuses,
            )
        except CkbProviderError as exc:
            raise benchmark_error(str(exc)) from exc

        candidates: list[Any] = []
        for raw in candidates_raw:
            try:
                candidates.append(evidence_candidate(**raw))
            except TypeError as exc:
                raise benchmark_error(f"malformed CKB candidate: {exc}") from exc
        return provider_result(
            case_id=case_id,
            question_id=question_id,
            candidates=candidates,
            latency_ms=None,
            provider_name=self.name,
            raw={
                "source": self.source,
                "projection_case_id": case_id,
                "candidate_count": len(candidates),
                "statuses_filter": sorted(self.allowed_statuses) if self.allowed_statuses else None,
            },
        )


def load_projection_payload(path: Path) -> dict[str, Any]:
    data = _load_json(path)
    if not isinstance(data, dict):
        raise CkbProviderError("projection payload must be a JSON object")
    return data


def normalize_projection_payload(payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Normalize payload into {case_id: projection}.

    Accepted shapes:
    - {case_id: {case_id, source_spans:[...]}, ...}
    - {case_id: {case_id, candidates:[...]}, ...} (single-case projection map)
    - {case_key: {case_id, question_id, candidates:[...]}, ...} fixture-results shape
      -> grouped by case_id with candidates merged (question_id preserved per candidate).
    """
    # Detect fixture-results shape (keys contain ::)
    if payload and all("::" in str(k) for k in payload):
        by_case: dict[str, dict[str, Any]] = {}
        for key, value in payload.items():
            if not isinstance(value, Mapping):
                raise CkbProviderError(f"fixture result {key} must be object")
            case_id = _clean_text(value.get("case_id")) or str(key).split("::", 1)[0]
            case_id = _normalize_case_id(case_id)
            entry = by_case.setdefault(case_id, {"case_id": case_id, "candidates": []})
            candidates = value.get("candidates")
            if not isinstance(candidates, list):
                raise CkbProviderError(f"fixture result {key} candidates must be a list")
            for cand in candidates:
                if not isinstance(cand, Mapping):
                    raise CkbProviderError(f"fixture result {key} candidate must be object")
                merged = dict(cand)
                merged.setdefault("case_id", case_id)
                merged.setdefault("question_id", str(key).split("::", 1)[1])
                entry["candidates"].append(merged)
        return by_case

    projections: dict[str, dict[str, Any]] = {}
    for key, value in payload.items():
        if not isinstance(value, Mapping):
            raise CkbProviderError(f"projection for {key} must be object")
        case_id = _clean_text(value.get("case_id")) or str(key)
        case_id = _normalize_case_id(case_id)
        if str(key) != case_id and "::" not in str(key):
            # allow alias but keep canonical case_id
            pass
        proj = dict(value)
        proj["case_id"] = case_id
        projections[case_id] = proj
    return projections


def build_projection_provider_from_payload(
    payload: Mapping[str, Any],
    *,
    name: str = "ckb_projection",
    source: str = "ckb",
    allowed_statuses: set[str] | None = None,
) -> CkbProjectionProvider:
    projections = normalize_projection_payload(payload)
    return CkbProjectionProvider(
        projections_by_case_id=projections,
        name=name,
        source=source,
        allowed_statuses=allowed_statuses,
    )


# --------------------------- DB mode (read-only) ---------------------------

def _default_sqlite_url() -> str:
    # backend/app/db/session.py default: storage/courtdraft.db
    db_path = BACKEND_ROOT / "storage" / "courtdraft.db"
    return f"sqlite+aiosqlite:///{db_path.as_posix()}"


def _normalize_db_url(db: str | None) -> str:
    if not db:
        return _default_sqlite_url()
    raw = str(db).strip()
    if not raw:
        return _default_sqlite_url()
    if "://" in raw:
        return raw
    # Treat as sqlite path.
    path = Path(raw)
    if not path.is_absolute():
        # Resolve relative to repo root for convenience.
        path = (REPO_ROOT / path).resolve()
    return f"sqlite+aiosqlite:///{path.as_posix()}"


def _bench_types() -> tuple[Any, Any, Any]:
    """Import benchmark types lazily (works when loaded as script/module/spec)."""
    try:
        from ckb_benchmark import BenchmarkError, EvidenceCandidate, ProviderResult

        return BenchmarkError, EvidenceCandidate, ProviderResult
    except ModuleNotFoundError:
        pass
    try:
        from scripts.ckb_benchmark import (  # type: ignore
            BenchmarkError,
            EvidenceCandidate,
            ProviderResult,
        )

        return BenchmarkError, EvidenceCandidate, ProviderResult
    except ModuleNotFoundError:
        pass
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    from ckb_benchmark import BenchmarkError, EvidenceCandidate, ProviderResult

    return BenchmarkError, EvidenceCandidate, ProviderResult


async def fetch_projection_for_case(
    *,
    case_id: str,
    db_url: str,
    include_unverified: bool = True,
) -> dict[str, Any]:
    """Read published/current CKB projection for one case from DB (read-only)."""
    import uuid

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )

    from app.models.ckb import CkbSourceSpan
    from app.services.ckb.query_service import CkbQueryService

    engine = create_async_engine(db_url, future=True)
    factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    try:
        async with factory() as session:
            # Validate published/current snapshot exists (fail-closed scope/publish checks).
            query = CkbQueryService(storage_root=BACKEND_ROOT / "storage")
            snapshot = await query.get_published_snapshot(session, case_id=case_id)
            case_uuid = uuid.UUID(snapshot.case_id)

            stmt = (
                select(CkbSourceSpan)
                .where(CkbSourceSpan.case_id == case_uuid)
                .order_by(
                    CkbSourceSpan.document_id,
                    CkbSourceSpan.page_no,
                    CkbSourceSpan.char_start,
                    CkbSourceSpan.created_at,
                )
            )
            rows = list((await session.execute(stmt)).scalars().all())
            spans: list[dict[str, Any]] = []
            for row in rows:
                status = str(row.validation_status or "").lower()
                if not include_unverified and status != "verified":
                    continue
                spans.append(
                    {
                        "case_id": str(row.case_id),
                        "source_span_id": str(row.id),
                        "document_id": str(row.document_id),
                        "document_version_id": str(row.document_version_id),
                        "version_id": str(row.document_version_id),
                        "page_no": row.page_no,
                        "char_start": row.char_start,
                        "char_end": row.char_end,
                        "validation_status": status,
                        "status": status,
                        "anchor_confidence": float(row.anchor_confidence or 0.0),
                        "quote": row.quote_exact,
                        "quote_exact": row.quote_exact,
                        "quote_sha256": row.quote_sha256,
                    }
                )
            return {
                "case_id": snapshot.case_id,
                "wiki_version_id": snapshot.wiki_version_id,
                "build_id": snapshot.build_id,
                "publication_status": snapshot.publication_status,
                "is_current": snapshot.is_current,
                "source_spans": spans,
            }
    finally:
        await engine.dispose()


async def fetch_db_projections(
    *,
    case_ids: list[str],
    db_url: str,
    include_unverified: bool = True,
) -> dict[str, dict[str, Any]]:
    projections: dict[str, dict[str, Any]] = {}
    for case_id in case_ids:
        projections[str(case_id)] = await fetch_projection_for_case(
            case_id=str(case_id),
            db_url=db_url,
            include_unverified=include_unverified,
        )
    return projections


def fetch_db_projections_sync(
    *,
    case_ids: list[str],
    db: str | None = None,
    include_unverified: bool = True,
) -> dict[str, dict[str, Any]]:
    db_url = _normalize_db_url(db)
    return asyncio.run(
        fetch_db_projections(
            case_ids=case_ids,
            db_url=db_url,
            include_unverified=include_unverified,
        )
    )


def build_db_provider(
    *,
    case_ids: list[str],
    db: str | None = None,
    name: str = "ckb_db_projection",
    source: str = "ckb",
    include_unverified: bool = True,
    allowed_statuses: set[str] | None = None,
) -> CkbProjectionProvider:
    projections = fetch_db_projections_sync(
        case_ids=case_ids,
        db=db,
        include_unverified=include_unverified,
    )
    return CkbProjectionProvider(
        projections_by_case_id=projections,
        name=name,
        source=source,
        allowed_statuses=allowed_statuses,
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export/map CKB projection for benchmark provider")
    p.add_argument("--case-id", action="append", default=[], help="Case ID (repeatable)")
    p.add_argument("--db", default="", help="SQLite path or SQLAlchemy DB URL")
    p.add_argument("--out", default="", help="Output JSON path (projection map by case_id)")
    p.add_argument(
        "--include-unverified",
        action="store_true",
        help="Include non-verified spans (default: include all statuses)",
    )
    p.add_argument(
        "--verified-only",
        action="store_true",
        help="Only include verified spans",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    case_ids = [str(x) for x in (args.case_id or []) if str(x).strip()]
    if not case_ids:
        raise CkbProviderError("--case-id is required")
    include_unverified = True
    if args.verified_only:
        include_unverified = False
    elif args.include_unverified:
        include_unverified = True
    projections = fetch_db_projections_sync(
        case_ids=case_ids,
        db=args.db or None,
        include_unverified=include_unverified,
    )
    text = json.dumps(projections, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
