"""Dual-write/trace helpers for Case Evidence model (Stage 1.2, additive).

Builds traceable CaseEvidenceSpan/CaseFact/CaseAmountItem records from existing
EvidencePack and extraction CaseRegistry without changing legacy behavior.
All writes are behind feature flags and are best-effort for compatibility.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.case_evidence import (
    CaseAmountItemRepository,
    CaseEvidenceSpanRepository,
    CaseFactRepository,
)
from app.models.entities import (
    CaseAmountItem as CaseAmountItemModel,
)
from app.models.entities import (
    DocumentManifest,
)
from app.models.entities import (
    DocumentSpan as DbDocumentSpan,
)

logger = logging.getLogger(__name__)


def _trace_enabled(settings: Any | None = None) -> bool:
    # Stage 1.2 traceability/dual-write is part of case evidence foundation.
    try:
        cfg = settings or get_settings()
        return bool(
            getattr(cfg, "case_ingest_enabled", False)
            or getattr(cfg, "legal_verification_enabled", False)
        )
    except Exception:
        return False


def _to_minor_units(value: Any) -> int | None:
    if value is None:
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    # integer rubles in current extraction -> convert to kopeks
    minor = (dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    try:
        return int(minor)
    except Exception:
        return None


def _safe_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except Exception:
            return None
    return None


def _doc_span_rows_from_pack(case_id: uuid.UUID, pack: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    # Явные source_ref и legacy-ссылки; сопоставление с документами делает caller.
    for item in getattr(pack, "items", []) or []:
        text = (getattr(item, "text", "") or "").strip()
        if not text:
            continue
        src_doc = getattr(item, "source_document", "") or ""
        page = getattr(item, "page", None)
        chunk_anchor = getattr(item, "chunk_anchor", "") or ""
        amounts = list(getattr(item, "amounts", []) or [])
        quote = text[:2000]
        h = hashlib.sha256(
            f"{src_doc}|{page}|{chunk_anchor}|{quote}".encode("utf-8", errors="ignore")
        ).hexdigest()
        rows.append(
            {
                "case_id": case_id,
                "document_id": None,
                "manifest_id": None,
                "page_id": None,
                "span_id": None,
                "source_ref": src_doc,
                "page_number": page if isinstance(page, int) else None,
                "page_label": str(page) if page is not None else "",
                "char_start": None,
                "char_end": None,
                "quote": quote,
                "text_hash": h,
                "extraction_method": "evidence_pack.sentence",
                "confidence": None,
                "status": "extracted",
                "metadata_json": {
                    "source": "evidence_pack",
                    "category": getattr(item, "category", ""),
                    "document_type": getattr(item, "source_type", ""),
                    "chunk_anchor": chunk_anchor,
                    "amounts": amounts,
                    "order": getattr(item, "order", 0),
                    "citation": getattr(item, "citation", ""),
                },
            }
        )
    return rows


def _amount_items_from_pack(
    case_id: uuid.UUID, pack: Any, evidence_span_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in list(getattr(pack, "amounts", []) or []):
        minor = _to_minor_units(raw)
        if minor is None:
            continue
        items.append(
            {
                "case_id": case_id,
                "value_minor_units": minor,
                "currency": "RUB",
                "amount_type": "claim_component_candidate",
                "source_role": "evidence_pack",
                "claimant_id": None,
                "period_from": None,
                "period_to": None,
                "included_in_total_id": None,
                "status": "extracted",
                "evidence_span_ids": list(evidence_span_ids or []),
                "legal_basis": {},
                "metadata_json": {"source": "evidence_pack", "raw": str(raw)},
            }
        )
    return items


def _fact_rows_from_registry(
    case_id: uuid.UUID, registry: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    facts: list[dict[str, Any]] = []
    amounts: list[dict[str, Any]] = []

    for fact in getattr(registry, "facts", []) or []:
        src = getattr(fact, "source", None)
        legacy_source: dict[str, Any] = {}
        if src is not None:
            try:
                legacy_source = (
                    src.model_dump(mode="json") if hasattr(src, "model_dump") else dict(src)
                )
            except Exception:
                legacy_source = {"repr": str(src)}
        facts.append(
            {
                "case_id": case_id,
                "fact_type": str(getattr(fact, "fact_type", "") or "fact"),
                "normalized_value": {
                    "value": getattr(fact, "value", ""),
                    "fact_id": getattr(fact, "fact_id", ""),
                    "party": getattr(fact, "party", "other"),
                },
                "party_role": getattr(fact, "party", None),
                "event_date": None,
                "status": getattr(getattr(fact, "status", None), "value", None)
                or str(getattr(fact, "status", "extracted")),
                "confidence": getattr(fact, "confidence", None),
                "source": "fact_registry",
                "evidence_span_ids": [],
                "legacy_source": legacy_source,
                "metadata_json": {"source": "fact_registry"},
            }
        )

    for amt in getattr(registry, "amounts", []) or []:
        raw_val = getattr(amt, "value", None)
        minor = _to_minor_units(raw_val)
        if minor is None:
            continue
        src = getattr(amt, "source", None)
        legacy_source = {}
        if src is not None:
            try:
                legacy_source = (
                    src.model_dump(mode="json") if hasattr(src, "model_dump") else dict(src)
                )
            except Exception:
                legacy_source = {"repr": str(src)}
        amounts.append(
            {
                "case_id": case_id,
                "value_minor_units": minor,
                "currency": "RUB",
                "amount_type": str(getattr(amt, "kind", "other") or "other"),
                "source_role": "fact_registry",
                "claimant_id": None,
                "period_from": None,
                "period_to": None,
                "included_in_total_id": None,
                "status": "extracted",
                "evidence_span_ids": [],
                "legal_basis": {},
                "metadata_json": {"source": "fact_registry", "legacy_source": legacy_source},
            }
        )

    for dt in getattr(registry, "dates", []) or []:
        src = getattr(dt, "source", None)
        legacy_source = {}
        if src is not None:
            try:
                legacy_source = (
                    src.model_dump(mode="json") if hasattr(src, "model_dump") else dict(src)
                )
            except Exception:
                legacy_source = {"repr": str(src)}
        facts.append(
            {
                "case_id": case_id,
                "fact_type": f"date:{getattr(dt, 'kind', 'event')}",
                "normalized_value": {
                    "kind": getattr(dt, "kind", ""),
                    "value": str(getattr(dt, "value", "")),
                    "raw": getattr(dt, "raw", ""),
                },
                "party_role": None,
                "event_date": _safe_date(getattr(dt, "value", None)),
                "status": "extracted",
                "confidence": None,
                "source": "fact_registry",
                "evidence_span_ids": [],
                "legacy_source": legacy_source,
                "metadata_json": {"source": "fact_registry"},
            }
        )

    return facts, amounts


async def _build_ingestion_link_index(
    session: AsyncSession, case_id: uuid.UUID
) -> dict[uuid.UUID, dict[str, Any]]:
    """Best-effort index: case_document_id -> {manifest_id, spans:[DbDocumentSpan,...]}."""
    manifests = list(
        (await session.execute(select(DocumentManifest).where(DocumentManifest.case_id == case_id)))
        .scalars()
        .all()
    )
    by_doc: dict[uuid.UUID, list[DocumentManifest]] = {}
    for m in manifests:
        if m.case_document_id:
            by_doc.setdefault(m.case_document_id, []).append(m)
    index: dict[uuid.UUID, dict[str, Any]] = {}
    for doc_id, ms in by_doc.items():
        # prefer completed/latest
        ms_sorted = sorted(ms, key=lambda x: (x.status != "completed", x.created_at), reverse=False)
        chosen = ms_sorted[-1] if ms_sorted else None
        if not chosen:
            continue
        spans = list(
            (
                await session.execute(
                    select(DbDocumentSpan).where(DbDocumentSpan.manifest_id == chosen.id)
                )
            )
            .scalars()
            .all()
        )
        index[doc_id] = {"manifest_id": chosen.id, "spans": spans}
    return index


def _match_ingestion_span(
    row: dict[str, Any], spans: list[DbDocumentSpan]
) -> DbDocumentSpan | None:
    if not spans:
        return None
    quote = (row.get("quote") or "").strip()
    qhash = row.get("text_hash") or ""
    page = row.get("page_number")
    # 1) exact text_hash
    for s in spans:
        if qhash and s.text_hash and s.text_hash == qhash:
            return s
    # 2) chunk_anchor index hint in metadata
    meta = row.get("metadata_json") or {}
    try:
        order = int(meta.get("order") or 0)
    except Exception:
        order = 0
    # 3) page + containment/overlap
    candidates = [s for s in spans if page is None or s.page_number == page] or spans
    qn = " ".join(quote.split())
    if qn:
        for s in candidates:
            st = " ".join((s.quote or "").split())
            if not st:
                continue
            if qn == st or qn in st or st in qn:
                return s
    # 4) fallback by order -> chunk_index proximity (1-based order in pack)
    if order > 0:
        for s in candidates:
            if s.chunk_index is not None and abs(int(s.chunk_index) - (order - 1)) <= 1:
                return s
        for s in spans:
            if s.chunk_index is not None and abs(int(s.chunk_index) - (order - 1)) <= 1:
                return s
    return candidates[0] if candidates else None


async def dual_write_evidence_pack(
    session: AsyncSession,
    case_id: uuid.UUID,
    pack: Any,
    *,
    document_ids_by_filename: dict[str, uuid.UUID] | None = None,
    settings: Any | None = None,
) -> dict[str, int]:
    """Persist traceable evidence spans/amount candidates from EvidencePack (best-effort)."""
    if not _trace_enabled(settings):
        return {"enabled": 0}
    spans_repo = CaseEvidenceSpanRepository(session)
    amounts_repo = CaseAmountItemRepository(session)
    span_rows = _doc_span_rows_from_pack(case_id, pack)
    by_name = document_ids_by_filename or {}

    # Link to ingestion artifacts when available (manifest/page/span).
    link_index = await _build_ingestion_link_index(session, case_id)
    linked = 0
    for row in span_rows:
        ref = str(row.get("source_ref") or "")
        doc_id = by_name.get(ref)
        if doc_id:
            row["document_id"] = doc_id
            info = link_index.get(doc_id)
            if info:
                row["manifest_id"] = info.get("manifest_id")
                matched = _match_ingestion_span(row, info.get("spans") or [])
                if matched is not None:
                    linked += 1
                    row["span_id"] = matched.id
                    row["page_id"] = matched.page_id
                    row["page_number"] = (
                        matched.page_number
                        if matched.page_number is not None
                        else row.get("page_number")
                    )
                    row["page_label"] = matched.page_label or row.get("page_label") or ""
                    if matched.char_start is not None:
                        row["char_start"] = matched.char_start
                    if matched.char_end is not None:
                        row["char_end"] = matched.char_end
                    row["extraction_method"] = (
                        matched.metadata_json.get(
                            "text_source", row.get("extraction_method") or "evidence_pack.sentence"
                        )
                        if isinstance(matched.metadata_json, dict)
                        else row.get("extraction_method")
                    )
                    row.setdefault("metadata_json", {})
                    row["metadata_json"]["linked_document_span_id"] = str(matched.id)
                    row["metadata_json"]["linked_chunk_index"] = matched.chunk_index

    await spans_repo.delete_for_case_source(case_id, "evidence_pack")
    await spans_repo.add_many(span_rows)
    # amounts from pack are candidates (not reconciled totals)
    amount_rows = _amount_items_from_pack(case_id, pack)
    await amounts_repo.replace_for_case_source(case_id, "evidence_pack", amount_rows)
    reconcile = await reconcile_case_amounts(session, case_id, settings=settings)
    return {
        "enabled": 1,
        "spans": len(span_rows),
        "amount_items": len(amount_rows),
        "linked_spans": linked,
        **reconcile,
    }


async def dual_write_fact_registry(
    session: AsyncSession,
    case_id: uuid.UUID,
    registry: Any,
    *,
    settings: Any | None = None,
) -> dict[str, int]:
    """Persist traceable facts/amount items from extraction CaseRegistry (best-effort)."""
    if not _trace_enabled(settings):
        return {"enabled": 0}
    facts_repo = CaseFactRepository(session)
    amounts_repo = CaseAmountItemRepository(session)
    fact_rows, amount_rows = _fact_rows_from_registry(case_id, registry)
    facts_n = await facts_repo.replace_for_case_source(case_id, "fact_registry", fact_rows)
    amounts_n = await amounts_repo.replace_for_case_source(case_id, "fact_registry", amount_rows)
    reconcile = await reconcile_case_amounts(session, case_id, settings=settings)
    try:
        links_created = await resolve_fact_evidence_links(
            session, case_id, settings=settings
        )
    except Exception as exc:  # noqa: BLE001
        # Линковка provenance не должна ломать сохранение фактов.
        logger.warning("Fact evidence linking skipped: %s", type(exc).__name__)
        links_created = 0
    return {
        "enabled": 1,
        "facts": facts_n,
        "amount_items": amounts_n,
        "links_created": links_created,
        **reconcile,
    }


async def resolve_fact_evidence_links(
    session: AsyncSession,
    case_id: uuid.UUID,
    *,
    settings: Any | None = None,
) -> int:
    """Связать fact_registry факты с существующими CaseEvidenceSpan.

    Только exact/normalized совпадение цитаты и только при единственном
    кандидате. Фантомные spans не создаются, normalized не подтверждается
    как exact. Ошибки вызывающего слоя не должны ломать dual-write.
    """
    cfg = settings or get_settings()
    if not bool(getattr(cfg, "case_fact_evidence_linking_enabled", False)):
        return 0

    from app.models.entities import CaseEvidenceSpan, CaseFact, CaseFactEvidenceLink
    from app.services.evidence_links import link_fact_to_evidence
    from app.verification.source_span_resolver import resolve_span

    spans = list(
        (
            await session.execute(
                select(CaseEvidenceSpan).where(CaseEvidenceSpan.case_id == case_id)
            )
        )
        .scalars()
        .all()
    )
    facts = list(
        (
            await session.execute(
                select(CaseFact).where(
                    CaseFact.case_id == case_id,
                    CaseFact.source == "fact_registry",
                )
            )
        )
        .scalars()
        .all()
    )
    fact_ids = [fact.id for fact in facts]
    if fact_ids:
        await session.execute(
            delete(CaseFactEvidenceLink).where(
                CaseFactEvidenceLink.case_id == case_id,
                ~CaseFactEvidenceLink.fact_id.in_(fact_ids),
            )
        )
    else:
        await session.execute(
            delete(CaseFactEvidenceLink).where(
                CaseFactEvidenceLink.case_id == case_id
            )
        )

    linked = 0
    for fact in facts:
        legacy = fact.legacy_source or {}
        quote = str(
            legacy.get("quote") or legacy.get("excerpt") or legacy.get("text") or ""
        ).strip()
        if not quote:
            continue
        matches: list[tuple[CaseEvidenceSpan, str]] = []
        for span in spans:
            if not span.quote:
                continue
            resolution = resolve_span(span.quote, quote)
            if not resolution.found:
                continue
            if resolution.method == "exact":
                matches.append((span, "exact"))
            elif resolution.method == "normalized":
                matches.append((span, "normalized"))
        if len(matches) != 1:
            continue
        span, match_status = matches[0]
        metadata = span.metadata_json or {}
        link_status = "exact" if match_status == "exact" else "unverified"
        await link_fact_to_evidence(
            session,
            case_id=case_id,
            fact_id=fact.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status=link_status,
            confidence=1.0 if match_status == "exact" else 0.9,
            metadata_json={
                "source": "fact_registry",
                "resolver_method": match_status,
                "source_version": metadata.get("source_version"),
            },
        )
        current = [str(item) for item in (fact.evidence_span_ids or [])]
        if str(span.id) not in current:
            current.append(str(span.id))
            fact.evidence_span_ids = current
        linked += 1
    return linked


def _is_total_type(amount_type: str) -> bool:
    t = (amount_type or "").lower()
    return any(k in t for k in ("total", "итог", "всего", "sum_total", "grand_total"))


def _is_component_type(amount_type: str) -> bool:
    t = (amount_type or "").lower()
    if _is_total_type(t):
        return False
    return any(
        k in t
        for k in (
            "debt",
            "principal",
            "interest",
            "penalty",
            "fee",
            "cost",
            "неуст",
            "процент",
            "долг",
            "пени",
            "пошлин",
            "component",
            "part",
        )
    )


async def reconcile_case_amounts(
    session: AsyncSession, case_id: uuid.UUID, *, settings: Any | None = None
) -> dict[str, int]:
    """Detect amount conflicts/duplicates and apply conservative component-total reconciliation."""
    if not _trace_enabled(settings):
        return {"reconciled": 0}
    facts_repo = CaseFactRepository(session)
    rows = list(
        (
            await session.execute(
                select(CaseAmountItemModel).where(CaseAmountItemModel.case_id == case_id)
            )
        )
        .scalars()
        .all()
    )
    facts_out: list[dict[str, Any]] = []

    # 1) Same-key different values -> conflicted
    groups: dict[tuple[Any, ...], list[CaseAmountItemModel]] = {}
    for r in rows:
        key = (
            r.amount_type,
            r.source_role,
            r.currency,
            r.claimant_id or "",
            str(r.period_from or ""),
            str(r.period_to or ""),
        )
        groups.setdefault(key, []).append(r)
    for key, items in groups.items():
        values = sorted({int(i.value_minor_units) for i in items})
        if len(values) > 1:
            for i in items:
                meta = dict(i.metadata_json or {})
                meta["reconciliation_conflict"] = "same_key_different_values"
                i.metadata_json = meta
                i.status = "conflicted"
            facts_out.append(
                {
                    "fact_type": "amount_conflict",
                    "normalized_value": {
                        "kind": "same_key_different_values",
                        "key": {
                            "amount_type": key[0],
                            "source_role": key[1],
                            "currency": key[2],
                            "claimant_id": key[3],
                            "period_from": key[4],
                            "period_to": key[5],
                        },
                        "values_minor_units": values,
                        "item_ids": [str(i.id) for i in items],
                    },
                    "status": "conflicted",
                    "confidence": 1.0,
                }
            )
        elif len(items) > 1:
            facts_out.append(
                {
                    "fact_type": "amount_duplicate",
                    "normalized_value": {
                        "kind": "duplicate_same_value",
                        "key": {
                            "amount_type": key[0],
                            "source_role": key[1],
                            "currency": key[2],
                            "claimant_id": key[3],
                            "period_from": key[4],
                            "period_to": key[5],
                        },
                        "value_minor_units": int(items[0].value_minor_units),
                        "item_ids": [str(i.id) for i in items],
                    },
                    "status": "needs_review",
                    "confidence": 0.8,
                }
            )

    # 2) Component-total reconciliation per context (source_role/currency/claimant)
    by_ctx: dict[tuple[Any, ...], list[CaseAmountItemModel]] = {}
    for r in rows:
        ctx = (r.source_role, r.currency, r.claimant_id or "")
        by_ctx.setdefault(ctx, []).append(r)
    linked_components = 0
    total_mismatches = 0
    for ctx, items in by_ctx.items():
        totals = [i for i in items if _is_total_type(i.amount_type)]
        components = [
            item
            for item in items
            if _is_component_type(item.amount_type)
            and item.included_in_total_id is None
        ]
        # Общие типы тоже считаются компонентами, если есть итог.
        if not components:
            components = [
                i
                for i in items
                if (not _is_total_type(i.amount_type))
                and i.included_in_total_id is None
                and i not in totals
            ]
        for total in totals:
            # try exact match: sum of a subset of unlinked components == total
            remaining = [
                c for c in components if c.included_in_total_id is None and c.id != total.id
            ]
            s = sum(int(c.value_minor_units) for c in remaining)
            if remaining and s == int(total.value_minor_units):
                for c in remaining:
                    c.included_in_total_id = total.id
                    meta = dict(c.metadata_json or {})
                    meta["reconciled_to_total_id"] = str(total.id)
                    c.metadata_json = meta
                tmeta = dict(total.metadata_json or {})
                tmeta["component_item_ids"] = [str(c.id) for c in remaining]
                tmeta["component_sum_minor_units"] = s
                total.metadata_json = tmeta
                linked_components += len(remaining)
                facts_out.append(
                    {
                        "fact_type": "amount_reconciliation",
                        "normalized_value": {
                            "kind": "components_linked_to_total",
                            "context": {
                                "source_role": ctx[0],
                                "currency": ctx[1],
                                "claimant_id": ctx[2],
                            },
                            "total_item_id": str(total.id),
                            "total_minor_units": int(total.value_minor_units),
                            "component_item_ids": [str(c.id) for c in remaining],
                        },
                        "status": "verified",
                        "confidence": 0.9,
                    }
                )
            elif remaining and s != 0 and s != int(total.value_minor_units):
                # explicit mismatch/conflict signal
                total_mismatches += 1
                tmeta = dict(total.metadata_json or {})
                tmeta["reconciliation_mismatch"] = {
                    "component_sum_minor_units": s,
                    "component_item_ids": [str(c.id) for c in remaining],
                }
                total.metadata_json = tmeta
                facts_out.append(
                    {
                        "fact_type": "amount_conflict",
                        "normalized_value": {
                            "kind": "components_total_mismatch",
                            "context": {
                                "source_role": ctx[0],
                                "currency": ctx[1],
                                "claimant_id": ctx[2],
                            },
                            "total_item_id": str(total.id),
                            "total_minor_units": int(total.value_minor_units),
                            "component_sum_minor_units": s,
                            "component_item_ids": [str(c.id) for c in remaining],
                        },
                        "status": "conflicted",
                        "confidence": 0.9,
                    }
                )

    # mark items with explicit conflict metadata
    for r in rows:
        meta = dict(r.metadata_json or {})
        if (
            meta.get("reconciliation_conflict") or meta.get("reconciliation_mismatch")
        ) and r.status != "conflicted":
            r.status = "conflicted"

    fact_rows = [
        {
            "case_id": case_id,
            "fact_type": c["fact_type"],
            "normalized_value": c["normalized_value"],
            "party_role": None,
            "event_date": None,
            "status": c.get("status", "needs_review"),
            "confidence": c.get("confidence"),
            "source": "amount_reconciliation",
            "evidence_span_ids": [],
            "legacy_source": {},
            "metadata_json": {"source": "amount_reconciliation"},
        }
        for c in facts_out
    ]
    n = await facts_repo.replace_for_case_source(case_id, "amount_reconciliation", fact_rows)
    await session.flush()
    return {
        "reconciled": 1,
        "amount_reconciliation_facts": n,
        "amount_components_linked": linked_components,
        "amount_total_mismatches": total_mismatches,
    }


async def dual_write_ingestion_spans(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    manifest_id: uuid.UUID,
    document_id: uuid.UUID | None,
    spans: list[dict[str, Any]],
    settings: Any | None = None,
) -> int:
    """Сохранить ingestion spans как CaseEvidenceSpan со стабильными ссылками."""
    if not _trace_enabled(settings):
        return 0
    repo = CaseEvidenceSpanRepository(session)
    rows: list[dict[str, Any]] = []
    for s in spans:
        quote = (s.get("quote") or "").strip()
        if not quote:
            continue
        rows.append(
            {
                "case_id": case_id,
                "document_id": document_id,
                "manifest_id": manifest_id,
                "page_id": s.get("page_id"),
                "span_id": s.get("id") or s.get("span_id"),
                "source_ref": str(
                    (s.get("metadata") or {}).get("filename")
                    or (s.get("metadata_json") or {}).get("filename")
                    or ""
                ),
                "page_number": s.get("page_number"),
                "page_label": s.get("page_label") or "",
                "char_start": s.get("char_start"),
                "char_end": s.get("char_end"),
                "quote": quote[:2000],
                "text_hash": s.get("text_hash")
                or hashlib.sha256(quote.encode("utf-8", errors="ignore")).hexdigest(),
                "extraction_method": "ingestion.span",
                "confidence": None,
                "status": "extracted",
                "metadata_json": {
                    "source": "ingestion_span",
                    "chunk_index": s.get("chunk_index"),
                    "extractor_version": s.get("extractor_version"),
                    "manifest_id": str(manifest_id),
                },
            }
        )
    # replace by source marker using delete+add
    await repo.delete_for_case_source(case_id, "ingestion_span")
    return await repo.add_many(rows)
