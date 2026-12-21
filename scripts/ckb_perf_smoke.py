#!/usr/bin/env python3
"""Synthetic CKB perf smoke (CPU-only, no real data, no network).

Measures canonical build + source verifier + build pipeline on a temporary
SQLite DB. This is a HYPOTHESIS/UNKNOWN smoke signal, not a production SLO.

Usage:
  python scripts/ckb_perf_smoke.py --self-test
  python scripts/ckb_perf_smoke.py --json-out - --md-out -
  python scripts/ckb_perf_smoke.py --scales small,medium,large
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import tempfile
import time
import tracemalloc
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Repo/bootstrap (no production changes; script-only path wiring)
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Minimal env for local-only import/config safety (no secrets, no network).
os.environ.setdefault("LICENSE_REQUIRED", "false")
os.environ.setdefault("LLM_PROVIDER", "mock")
os.environ.setdefault("EMBEDDING_PROVIDER", "mock")
os.environ.setdefault("OLLAMA_ENABLED", "false")

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.models import ckb as ckb_models  # noqa: E402,F401
from app.models.ckb import CkbSourceSpan  # noqa: E402
from app.models.entities import (  # noqa: E402
    Base,
    Case,
    CaseDocument,
    CaseEvent,
    CaseEventMention,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
    DocumentManifest,
    DocumentPage,
)
from app.services.ckb.build_pipeline import run_ckb_build  # noqa: E402
from app.services.ckb.canonical_text import build_canonical_text, sha256_text  # noqa: E402
from app.services.ckb.source_verifier import (  # noqa: E402
    SourceSpanVerificationInput,
    verify_source_span,
)

CLAIM_LEVEL = "HYPOTHESIS"
UNKNOWN = "UNKNOWN"
SMOKE_VERSION = "ckb_perf_smoke_v1"


@dataclass(frozen=True, slots=True)
class ScaleConfig:
    name: str
    docs: int
    pages_per_doc: int
    chars_per_page: int
    spans_per_page: int


SCALES: dict[str, ScaleConfig] = {
    "small": ScaleConfig("small", docs=2, pages_per_doc=2, chars_per_page=400, spans_per_page=2),
    "medium": ScaleConfig("medium", docs=6, pages_per_doc=5, chars_per_page=1200, spans_per_page=3),
    "large": ScaleConfig("large", docs=12, pages_per_doc=8, chars_per_page=1800, spans_per_page=3),
}


# ---------------------------------------------------------------------------
# Synthetic data generator (deterministic, no PII)
# ---------------------------------------------------------------------------

_WORDS = (
    "record",
    "payment",
    "notice",
    "date",
    "amount",
    "item",
    "section",
    "reference",
    "document",
    "page",
    "summary",
    "status",
    "entry",
    "value",
    "period",
    "total",
)


def _synthetic_text(*, doc_index: int, page_no: int, target_chars: int, seed: int) -> str:
    """Deterministic synthetic text. No names/addresses/IDs from real data."""
    # Stable pseudo-random-ish sequence from integer arithmetic only.
    parts: list[str] = []
    n = seed + doc_index * 10_000 + page_no * 101
    header = f"SYNTHETIC DOCUMENT {doc_index} PAGE {page_no} RECORD "
    parts.append(header)
    while len("".join(parts)) < target_chars:
        n = (n * 1103515245 + 12345) & 0x7FFFFFFF
        word = _WORDS[n % len(_WORDS)]
        num = (n // 7) % 10000
        parts.append(f"{word}-{num} ")
        if (n % 17) == 0:
            parts.append(". ")
    text = "".join(parts)
    if len(text) < target_chars:
        text = text + ("x" * (target_chars - len(text)))
    return text[:target_chars]


def generate_synthetic_case(*, scale: ScaleConfig, seed: int = 42) -> dict[str, Any]:
    """Generate deterministic synthetic case payload (no DB objects).

    The payload is pure data and can be inspected/tested without DB.
    """
    docs: list[dict[str, Any]] = []
    for doc_index in range(1, scale.docs + 1):
        pages: list[dict[str, str | int]] = []
        for page_no in range(1, scale.pages_per_doc + 1):
            pages.append(
                {
                    "page_no": page_no,
                    "text": _synthetic_text(
                        doc_index=doc_index,
                        page_no=page_no,
                        target_chars=scale.chars_per_page,
                        seed=seed,
                    ),
                }
            )
        docs.append(
            {"doc_index": doc_index, "filename": f"synthetic_doc_{doc_index}.txt", "pages": pages}
        )
    return {
        "schema": SMOKE_VERSION,
        "claim_level": CLAIM_LEVEL,
        "pii": "synthetic_no_pii",
        "seed": seed,
        "scale": asdict(scale),
        "documents": docs,
    }


# ---------------------------------------------------------------------------
# Measurement helpers (stdlib only)
# ---------------------------------------------------------------------------


def _rss_bytes_best_effort() -> int | None:
    """Best-effort process RSS. UNKNOWN/None when unavailable."""
    # Windows stdlib path.
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):  # noqa: N801 (ctypes API shape)
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(ProcessMemoryCounters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            )
            if ok:
                return int(counters.WorkingSetSize)
        except Exception:
            return None
        return None
    # POSIX resource (may not exist on Windows).
    try:
        import resource  # type: ignore

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux: KiB, macOS: bytes.
        if sys.platform == "darwin":
            return int(rss)
        return int(rss) * 1024
    except Exception:
        return None


def _db_size_bytes(db_path: Path) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            total += p.stat().st_size
    return total


@dataclass(slots=True)
class PhaseMeasure:
    wall_ms: float
    tracemalloc_peak_bytes: int
    rss_before_bytes: int | None
    rss_after_bytes: int | None
    rss_peak_observed_bytes: int | None


class _Measure:
    def __init__(self) -> None:
        self.wall_ms = 0.0
        self.tracemalloc_peak_bytes = 0
        self.rss_before: int | None = None
        self.rss_after: int | None = None
        self.rss_peak: int | None = None
        self._t0 = 0.0

    def __enter__(self) -> _Measure:
        self.rss_before = _rss_bytes_best_effort()
        tracemalloc.start()
        self._t0 = time.perf_counter()
        return self

    def sample_rss(self) -> None:
        current = _rss_bytes_best_effort()
        if current is None:
            return
        self.rss_peak = current if self.rss_peak is None else max(self.rss_peak, current)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.wall_ms = (time.perf_counter() - self._t0) * 1000.0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.tracemalloc_peak_bytes = int(peak)
        self.rss_after = _rss_bytes_best_effort()
        self.sample_rss()
        if self.rss_before is not None:
            self.rss_peak = (
                self.rss_before if self.rss_peak is None else max(self.rss_peak, self.rss_before)
            )
        if self.rss_after is not None:
            self.rss_peak = (
                self.rss_after if self.rss_peak is None else max(self.rss_peak, self.rss_after)
            )

    def result(self) -> PhaseMeasure:
        return PhaseMeasure(
            wall_ms=round(self.wall_ms, 3),
            tracemalloc_peak_bytes=self.tracemalloc_peak_bytes,
            rss_before_bytes=self.rss_before,
            rss_after_bytes=self.rss_after,
            rss_peak_observed_bytes=self.rss_peak,
        )


# ---------------------------------------------------------------------------
# Canonical + verifier smoke
# ---------------------------------------------------------------------------


def measure_canonical_and_verifier(payload: dict[str, Any]) -> dict[str, Any]:
    """Measure canonical build and verifier on synthetic payload (no DB)."""
    all_pages: list[dict[str, Any]] = []
    for doc in payload["documents"]:
        for page in doc["pages"]:
            all_pages.append(
                {
                    "id": f"d{doc['doc_index']}-p{page['page_no']}",
                    "page_no": int(page["page_no"]),
                    "text": str(page["text"]),
                }
            )

    with _Measure() as m:
        canonical = build_canonical_text(all_pages)
    canonical_measure = m.result()

    spans: list[dict[str, Any]] = []
    for page in canonical.page_map:
        page_text = canonical.canonical_text[page["page_start_offset"] : page["page_end_offset"]]
        if not page_text:
            continue
        candidates = [
            (0, min(40, len(page_text))),
            (
                max(0, len(page_text) // 2 - 20),
                min(len(page_text), max(0, len(page_text) // 2 - 20) + 40),
            ),
            (max(0, len(page_text) - 40), len(page_text)),
        ]
        seen: set[tuple[int, int]] = set()
        for local_start, local_end in candidates:
            if local_end <= local_start:
                continue
            key = (local_start, local_end)
            if key in seen:
                continue
            seen.add(key)
            start = page["page_start_offset"] + local_start
            end = page["page_start_offset"] + local_end
            quote = canonical.canonical_text[start:end]
            spans.append(
                {
                    "page_no": page["page_no"],
                    "char_start": start,
                    "char_end": end,
                    "quote_exact": quote,
                    "quote_sha256": sha256_text(quote),
                }
            )

    verified = 0
    unverified = 0
    by_status: dict[str, int] = {}
    with _Measure() as mv:
        for s in spans:
            res = verify_source_span(
                SourceSpanVerificationInput(
                    canonical_text=canonical.canonical_text,
                    char_start=s["char_start"],
                    char_end=s["char_end"],
                    quote_exact=s["quote_exact"],
                    quote_sha256=s["quote_sha256"],
                    expected_canonical_text_hash=canonical.canonical_text_hash,
                    actual_canonical_text_hash=canonical.canonical_text_hash,
                    expected_canonical_text_version=canonical.canonical_text_version,
                    actual_canonical_text_version=canonical.canonical_text_version,
                )
            )
            by_status[res.status] = by_status.get(res.status, 0) + 1
            if res.status == "verified":
                verified += 1
            else:
                unverified += 1
        mv.sample_rss()
    verifier_measure = mv.result()

    return {
        "claim_level": CLAIM_LEVEL,
        "canonical_build": {
            "wall_ms": canonical_measure.wall_ms,
            "tracemalloc_peak_bytes": canonical_measure.tracemalloc_peak_bytes,
            "rss_peak_observed_bytes": canonical_measure.rss_peak_observed_bytes,
            "rss_before_bytes": canonical_measure.rss_before_bytes,
            "rss_after_bytes": canonical_measure.rss_after_bytes,
            "pages": canonical.page_count,
            "chars": canonical.char_count,
            "canonical_text_hash": canonical.canonical_text_hash,
        },
        "verifier": {
            "wall_ms": verifier_measure.wall_ms,
            "tracemalloc_peak_bytes": verifier_measure.tracemalloc_peak_bytes,
            "rss_peak_observed_bytes": verifier_measure.rss_peak_observed_bytes,
            "rss_before_bytes": verifier_measure.rss_before_bytes,
            "rss_after_bytes": verifier_measure.rss_after_bytes,
            "spans_total": len(spans),
            "spans_verified": verified,
            "spans_unverified": unverified,
            "status_counts": by_status,
        },
    }


# ---------------------------------------------------------------------------
# Build pipeline smoke (temp SQLite DB)
# ---------------------------------------------------------------------------


async def _create_schema(engine: Any) -> async_sessionmaker[AsyncSession]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_case(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    scale = payload["scale"]
    case = Case(
        case_number=f"SYNTH-{scale['name']}-{payload['seed']}",
        court_name="Synthetic Court",
        case_type="civil",
        category="perf_smoke",
    )
    session.add(case)
    await session.flush()

    total_pages = 0
    total_chars = 0

    for doc_payload in payload["documents"]:
        pages = doc_payload["pages"]
        full_text = "\n".join(str(p["text"]) for p in pages)
        doc = CaseDocument(
            case_id=case.id,
            filename=str(doc_payload["filename"]),
            document_type="OTHER",
            mime_type="text/plain",
            page_count=len(pages),
            text=full_text,
            metadata_json={"synthetic": True},
            sha256=sha256_text(full_text),
        )
        session.add(doc)
        await session.flush()

        manifest = DocumentManifest(
            case_id=case.id,
            case_document_id=doc.id,
            original_filename=doc.filename,
            stored_filename=doc.filename,
            storage_path=f"synthetic://{doc.filename}",
            media_type="text/plain",
            source_hash=doc.sha256,
            file_size=len(full_text.encode("utf-8")),
            status="completed",
            document_version=1,
        )
        session.add(manifest)
        await session.flush()

        page_rows: list[DocumentPage] = []
        for page in pages:
            text = str(page["text"])
            row = DocumentPage(
                case_id=case.id,
                manifest_id=manifest.id,
                case_document_id=doc.id,
                page_number=int(page["page_no"]),
                page_label=str(page["page_no"]),
                text=text,
                text_hash=sha256_text(text),
                extraction_method="synthetic",
                needs_review=False,
                metadata_json={"synthetic": True},
            )
            session.add(row)
            page_rows.append(row)
            total_pages += 1
            total_chars += len(text)
        await session.flush()

        for page_row in page_rows:
            text = page_row.text or ""
            spans_per_page = int(scale["spans_per_page"])
            for i in range(spans_per_page):
                start = min(i * 30, max(0, len(text) - 20))
                end = min(start + 40, len(text))
                if end <= start:
                    start, end = 0, min(10, len(text))
                if end <= start:
                    continue
                quote = text[start:end]
                span = CaseEvidenceSpan(
                    case_id=case.id,
                    document_id=doc.id,
                    manifest_id=manifest.id,
                    page_id=page_row.id,
                    span_id=None,
                    chunk_id=None,
                    source_ref=doc.filename,
                    page_number=page_row.page_number,
                    page_label=page_row.page_label,
                    char_start=start,
                    char_end=end,
                    quote=quote,
                    text_hash=sha256_text(quote),
                    extraction_method="synthetic",
                    confidence=1.0,
                    status="active",
                    metadata_json={"synthetic": True},
                )
                session.add(span)
                await session.flush()

                if i == 0:
                    fact = CaseFact(
                        case_id=case.id,
                        fact_type="synthetic_record",
                        normalized_value={
                            "doc": doc_payload["doc_index"],
                            "page": page_row.page_number,
                        },
                        party_role="record",
                        event_date=None,
                        status="active",
                        confidence=0.9,
                        source="synthetic",
                        evidence_span_ids=[str(span.id)],
                        legacy_source={"source": "perf_smoke"},
                        metadata_json={"synthetic": True},
                    )
                    session.add(fact)
                    await session.flush()
                    session.add(
                        CaseFactEvidenceLink(
                            case_id=case.id,
                            fact_id=fact.id,
                            evidence_span_id=span.id,
                            link_role="supports",
                            quote_match_status="verified",
                            confidence=0.9,
                            metadata_json={"synthetic": True},
                        )
                    )
                    event = CaseEvent(
                        case_id=case.id,
                        event_type="synthetic_event",
                        title=f"Synthetic event d{doc_payload['doc_index']}p{page_row.page_number}",
                        normalized_summary="Synthetic event record",
                        status="active",
                        confidence=0.8,
                        primary_date=None,
                        primary_date_from=None,
                        primary_date_to=None,
                        primary_amount_minor_units=None,
                        primary_currency=None,
                        location_text=None,
                        participant_ids=[],
                        identity_key=f"evt-{doc_payload['doc_index']}-{page_row.page_number}",
                        identity_version="v1",
                        merge_group_id=None,
                        merged_into_event_id=None,
                        attributes_json={"synthetic": True},
                        review_required=False,
                        review_reason="",
                    )
                    session.add(event)
                    await session.flush()
                    session.add(
                        CaseEventMention(
                            case_id=case.id,
                            event_id=event.id,
                            event_type="synthetic_event",
                            mention_text=quote[:50],
                            quote_text=quote,
                            document_id=doc.id,
                            evidence_span_id=span.id,
                            source_ref=doc.filename,
                            page_number=page_row.page_number,
                            char_start=start,
                            char_end=end,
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
                            extraction_method="synthetic",
                            extraction_model=None,
                            status="active",
                            normalization_json={},
                            raw_payload={},
                        )
                    )

    await session.commit()
    return {
        "case_id": str(case.id),
        "docs": len(payload["documents"]),
        "pages": total_pages,
        "chars": total_chars,
    }


async def measure_build_pipeline(payload: dict[str, Any]) -> dict[str, Any]:
    """Run CKB build pipeline on temp SQLite DB and measure resources."""
    with tempfile.TemporaryDirectory(prefix="ckb_perf_smoke_") as td:
        db_path = Path(td) / "smoke.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
        factory = await _create_schema(engine)
        try:
            async with factory() as session:
                seeded = await _seed_case(session, payload)

            case_id = seeded["case_id"]
            # case_id is stored as string for JSON; pipeline expects UUID.
            import uuid as _uuid

            case_uuid = _uuid.UUID(case_id)
            with _Measure() as m:
                async with factory() as session:
                    result = await run_ckb_build(session, case_id=case_uuid)
                    await session.commit()
                    build_run_id = result.build_run_id
                    counters = result.counters.as_dict()
                    warnings = list(result.warnings)
            pipeline_measure = m.result()

            # Read back span status counts.
            async with factory() as session:
                total_spans = (
                    await session.execute(
                        select(func.count())
                        .select_from(CkbSourceSpan)
                        .where(CkbSourceSpan.case_id == case_uuid)
                    )
                ).scalar_one()
                verified_spans = (
                    await session.execute(
                        select(func.count())
                        .select_from(CkbSourceSpan)
                        .where(
                            CkbSourceSpan.case_id == case_uuid,
                            CkbSourceSpan.validation_status == "verified",
                        )
                    )
                ).scalar_one()
                unverified_spans = int(total_spans) - int(verified_spans)

            db_size = _db_size_bytes(db_path)
            return {
                "claim_level": CLAIM_LEVEL,
                "db": {
                    "engine": "sqlite+aiosqlite",
                    "temp_db": True,
                    "db_size_bytes": db_size,
                    "db_size_note": (
                        "includes main db + wal/shm when present; "
                        "HYPOTHESIS for production DB growth"
                    ),
                },
                "seeded": seeded,
                "build": {
                    "wall_ms": pipeline_measure.wall_ms,
                    "tracemalloc_peak_bytes": pipeline_measure.tracemalloc_peak_bytes,
                    "rss_peak_observed_bytes": pipeline_measure.rss_peak_observed_bytes,
                    "rss_before_bytes": pipeline_measure.rss_before_bytes,
                    "rss_after_bytes": pipeline_measure.rss_after_bytes,
                    "build_run_id": str(build_run_id),
                    "reused_existing_build": result.reused_existing_build,
                    "warnings": warnings,
                    "counters": counters,
                    "ckb_source_spans_total": int(total_spans),
                    "ckb_source_spans_verified": int(verified_spans),
                    "ckb_source_spans_unverified": int(unverified_spans),
                },
            }
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# Report / CLI
# ---------------------------------------------------------------------------


def _scale_from_name(name: str) -> ScaleConfig:
    if name not in SCALES:
        raise ValueError(f"unknown scale: {name}; known={sorted(SCALES)}")
    return SCALES[name]


def run_scale(scale_name: str, *, seed: int = 42) -> dict[str, Any]:
    scale = _scale_from_name(scale_name)
    payload = generate_synthetic_case(scale=scale, seed=seed)
    canonical_verifier = measure_canonical_and_verifier(payload)
    pipeline = asyncio.run(measure_build_pipeline(payload))
    return {
        "scale": asdict(scale),
        "claim_level": CLAIM_LEVEL,
        "synthetic": True,
        "pii": "none_synthetic_only",
        "input": {
            "docs": scale.docs,
            "pages": scale.docs * scale.pages_per_doc,
            "chars": scale.docs * scale.pages_per_doc * scale.chars_per_page,
            "spans_per_page": scale.spans_per_page,
        },
        "canonical_verifier": canonical_verifier,
        "build_pipeline": pipeline,
    }


def run_smoke(scales: list[str], *, seed: int = 42) -> dict[str, Any]:
    results = [run_scale(name, seed=seed) for name in scales]
    return {
        "schema": SMOKE_VERSION,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "claim_level": CLAIM_LEVEL,
        "status": "ok",
        "real_data_used": False,
        "network_used": False,
        "production_slo_claimed": False,
        "notes": [
            "HYPOTHESIS: synthetic smoke only; not representative of real legal documents.",
            (
                "UNKNOWN: production latency/SLO, RTX 3050 GPU behavior, "
                "large real-case memory, PostgreSQL/Qdrant behavior."
            ),
            "RSS is best-effort from stdlib OS APIs; may be None on some platforms.",
            "tracemalloc_peak_bytes measures Python allocations, not total process RSS.",
        ],
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
        },
        "scales": results,
    }


def _fmt_ms(value: Any) -> str:
    if value is None:
        return UNKNOWN
    return f"{float(value):.2f}"


def _fmt_bytes(value: Any) -> str:
    if value is None:
        return UNKNOWN
    n = int(value)
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KiB"
    return f"{n / (1024 * 1024):.2f} MiB"


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# CKB Perf Smoke (synthetic)")
    lines.append("")
    lines.append(f"- Status: **{report.get('status')}** ({report.get('claim_level')})")
    lines.append(f"- Generated (UTC): {report.get('generated_at_utc')}")
    lines.append("- Real data used: no (synthetic only)")
    lines.append("- Network used: no")
    lines.append("- Production SLO claimed: **NO** (HYPOTHESIS/UNKNOWN smoke)")
    lines.append("")
    lines.append("## Environment")
    env = report.get("environment", {})
    lines.append("")
    lines.append(f"- Python: {env.get('python')}")
    lines.append(f"- Platform: {env.get('platform')}")
    lines.append(f"- CPU count: {env.get('cpu_count')}")
    lines.append("")
    lines.append("## Results")
    lines.append("")
    lines.append(
        "| Scale | Docs | Pages | Chars | Canonical ms | Verifier ms | Build ms | "  # noqa: E501
        "Spans verified/unverified | DB size | Peak RSS (best-effort) | Py peak (tracemalloc) |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for item in report.get("scales", []):
        inp = item["input"]
        cv = item["canonical_verifier"]
        bp = item["build_pipeline"]
        canon = cv["canonical_build"]
        ver = cv["verifier"]
        build = bp["build"]
        spans = f"{build['ckb_source_spans_verified']}/{build['ckb_source_spans_unverified']}"
        rss_candidates = [
            canon.get("rss_peak_observed_bytes"),
            ver.get("rss_peak_observed_bytes"),
            build.get("rss_peak_observed_bytes"),
        ]
        rss_vals = [int(v) for v in rss_candidates if v is not None]
        rss_peak = max(rss_vals) if rss_vals else None
        py_peak = max(
            int(canon.get("tracemalloc_peak_bytes") or 0),
            int(ver.get("tracemalloc_peak_bytes") or 0),
            int(build.get("tracemalloc_peak_bytes") or 0),
        )
        row = (
            "| {scale} | {docs} | {pages} | {chars} | {canon_ms} | {ver_ms} | {build_ms} | "
            "{spans} | {db} | {rss} | {py} |"
        ).format(
            scale=item["scale"]["name"],
            docs=inp["docs"],
            pages=inp["pages"],
            chars=inp["chars"],
            canon_ms=_fmt_ms(canon["wall_ms"]),
            ver_ms=_fmt_ms(ver["wall_ms"]),
            build_ms=_fmt_ms(build["wall_ms"]),
            spans=spans,
            db=_fmt_bytes(bp["db"]["db_size_bytes"]),
            rss=_fmt_bytes(rss_peak),
            py=_fmt_bytes(py_peak),
        )
        lines.append(row)
    lines.append("")
    lines.append("## Notes / Limits")
    lines.append("")
    for note in report.get("notes", []):
        lines.append(f"- {note}")
    lines.append("- This smoke does not measure LLM latency/tokens, OCR, Qdrant, or network.")
    lines.append(
        "- Build pipeline measures the deterministic local projection path "
        "on synthetic legacy-shaped rows."
    )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Self-test (smoke tests requested by task; only this file allowed)
# ---------------------------------------------------------------------------


def self_test() -> dict[str, Any]:
    """Deterministic smoke tests. Exits non-zero on failure when used as CLI."""
    # 1) generator deterministic
    s = SCALES["small"]
    a = generate_synthetic_case(scale=s, seed=42)
    b = generate_synthetic_case(scale=s, seed=42)
    c = generate_synthetic_case(scale=s, seed=99)
    assert a == b, "generator must be deterministic for same seed/scale"
    assert a != c, "generator must change output for different seed"
    # no PII markers (basic sanity): no '@', no 'г.', no '+7'
    text_blob = json.dumps(a, ensure_ascii=False)
    for marker in ["@", "+7", "г.", "ул.", "паспорт"]:
        assert marker.lower() not in text_blob.lower(), f"unexpected PII-like marker: {marker}"

    # 2) run small case
    report = run_smoke(["small"], seed=42)
    assert report["status"] == "ok"
    assert report["real_data_used"] is False
    assert report["production_slo_claimed"] is False
    assert len(report["scales"]) == 1
    item = report["scales"][0]

    # 3) expected fields present
    for key in ["scale", "input", "canonical_verifier", "build_pipeline", "claim_level"]:
        assert key in item, key
    cv = item["canonical_verifier"]
    assert cv["canonical_build"]["pages"] == s.docs * s.pages_per_doc
    assert cv["canonical_build"]["chars"] > 0
    assert cv["verifier"]["spans_total"] > 0
    assert cv["verifier"]["spans_verified"] == cv["verifier"]["spans_total"]
    bp = item["build_pipeline"]["build"]
    for key in [
        "wall_ms",
        "counters",
        "ckb_source_spans_total",
        "ckb_source_spans_verified",
        "ckb_source_spans_unverified",
    ]:
        assert key in bp, key
    assert bp["ckb_source_spans_total"] > 0
    assert bp["ckb_source_spans_verified"] >= 0
    assert bp["counters"]["documents_seen"] == s.docs
    assert item["build_pipeline"]["db"]["db_size_bytes"] > 0

    md = render_markdown(report)
    assert "CKB Perf Smoke" in md
    assert "HYPOTHESIS/UNKNOWN" in md

    return {
        "status": "ok",
        "tests": ["generator_deterministic", "small_case_run", "expected_fields_present"],
        "claim_level": CLAIM_LEVEL,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--scales", default="small,medium,large", help="Comma-separated: small,medium,large"
    )
    p.add_argument(
        "--seed", type=int, default=42, help="Deterministic seed for synthetic generator"
    )
    p.add_argument("--json-out", default="", help="Path to write JSON report, or '-' for stdout")
    p.add_argument("--md-out", default="", help="Path to write Markdown report, or '-' for stdout")
    p.add_argument("--self-test", action="store_true", help="Run built-in smoke tests and exit")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    if args.self_test:
        result = self_test()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    scales = [s.strip() for s in str(args.scales).split(",") if s.strip()]
    for name in scales:
        _scale_from_name(name)  # fail closed

    report = run_smoke(scales, seed=int(args.seed))
    md = render_markdown(report)
    json_text = json.dumps(report, ensure_ascii=False, indent=2)

    if args.json_out == "-":
        print(json_text)
    elif args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json_text + "\n", encoding="utf-8")

    if args.md_out == "-":
        print(md)
    elif args.md_out:
        out = Path(args.md_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md + "\n", encoding="utf-8")

    if not args.json_out and not args.md_out:
        # Default: print markdown summary then JSON.
        print(md)
        print("\n---JSON---\n")
        print(json_text)

    return 0 if report.get("status") == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
