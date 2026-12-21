#!/usr/bin/env python3
"""Backfill idempotent evidence_span_ids -> evidence link tables.

Dry-run по умолчанию: ничего не записывает в БД.
В --apply пишет только link-строки (без изменения case_facts/case_amount_items).

Поддерживает:
- CaseFact.evidence_span_ids / legacy_source.quote -> case_fact_evidence_links
- CaseAmountItem.evidence_span_ids / legal_basis|metadata quote -> case_amount_evidence_links
  (только с --include-amounts)

PII-safe: в логах только IDs/счётчики/причины, без текстов документов.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Settings
from app.db.session import (
    build_database_url,
    create_engine_and_session,
    describe_url,
)
from app.models.entities import (
    CaseAmountEvidenceLink,
    CaseAmountItem,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
)
from app.services.evidence_links import (
    link_amount_to_evidence,
    link_fact_to_evidence,
)
from app.verification.source_span_resolver import resolve_span

logger = logging.getLogger("backfill_evidence_links")

BATCH_SIZE = 200
DEFAULT_LIMIT = 5000


@dataclass
class Counters:
    scanned_facts: int = 0
    facts_with_id_candidates: int = 0
    facts_with_fallback_quote: int = 0
    linked_new: int = 0
    skipped_existing: int = 0
    invalid_span_ids: int = 0
    missing_span_ids: int = 0
    ambiguous: int = 0
    unresolved: int = 0
    not_found: int = 0
    errors: int = 0
    batches: int = 0
    cases_touched: int = 0
    amounts_scanned: int = 0
    amounts_with_id_candidates: int = 0
    amounts_with_fallback_quote: int = 0
    amount_links_new: int = 0
    amount_skipped_existing: int = 0
    amount_invalid_span_ids: int = 0
    amount_missing_span_ids: int = 0
    amount_ambiguous: int = 0
    amount_unresolved: int = 0
    amount_not_found: int = 0
    amount_errors: int = 0
    amount_batches: int = 0
    amount_cases_touched: int = 0
    reasons: dict[str, int] = field(default_factory=dict)

    def bump_reason(self, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "scanned_facts": self.scanned_facts,
            "facts_with_id_candidates": self.facts_with_id_candidates,
            "facts_with_fallback_quote": self.facts_with_fallback_quote,
            "linked_new": self.linked_new,
            "skipped_existing": self.skipped_existing,
            "invalid_span_ids": self.invalid_span_ids,
            "missing_span_ids": self.missing_span_ids,
            "ambiguous": self.ambiguous,
            "unresolved": self.unresolved,
            "not_found": self.not_found,
            "errors": self.errors,
            "batches": self.batches,
            "cases_touched": self.cases_touched,
            "amounts_scanned": self.amounts_scanned,
            "amounts_with_id_candidates": self.amounts_with_id_candidates,
            "amounts_with_fallback_quote": self.amounts_with_fallback_quote,
            "amount_links_new": self.amount_links_new,
            "amount_skipped_existing": self.amount_skipped_existing,
            "amount_invalid_span_ids": self.amount_invalid_span_ids,
            "amount_missing_span_ids": self.amount_missing_span_ids,
            "amount_ambiguous": self.amount_ambiguous,
            "amount_unresolved": self.amount_unresolved,
            "amount_not_found": self.amount_not_found,
            "amount_errors": self.amount_errors,
            "amount_batches": self.amount_batches,
            "amount_cases_touched": self.amount_cases_touched,
            "reasons": dict(sorted(self.reasons.items())),
        }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill CaseFact/CaseAmount evidence_span_ids -> evidence link tables "
            "(dry-run by default)."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Не писать в БД (по умолчанию).",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Записать link-строки в БД.",
    )
    parser.add_argument(
        "--case-id",
        type=uuid.UUID,
        default=None,
        help="Ограничить одним case_id (UUID).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Максимум фактов для обработки (default: {DEFAULT_LIMIT}).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=BATCH_SIZE,
        help=f"Размер батча фактов (default: {BATCH_SIZE}).",
    )
    parser.add_argument(
        "--include-amounts",
        action="store_true",
        default=False,
        help="Также обрабатывать CaseAmountItem evidence_span_ids/legal_basis quote.",
    )
    return parser.parse_args(argv)


def _normalize_uuid_list(values: Any) -> tuple[list[uuid.UUID], int]:
    """Вернуть валидные UUID и число невалидных элементов."""
    if not isinstance(values, list):
        return [], (1 if values not in (None, "") else 0)
    result: list[uuid.UUID] = []
    invalid = 0
    seen: set[uuid.UUID] = set()
    for item in values:
        if item is None or item == "":
            continue
        try:
            parsed = item if isinstance(item, uuid.UUID) else uuid.UUID(str(item))
        except (ValueError, TypeError, AttributeError):
            invalid += 1
            continue
        if parsed in seen:
            continue
        seen.add(parsed)
        result.append(parsed)
    return result, invalid


def _extract_quote(legacy_source: Any) -> str | None:
    if not isinstance(legacy_source, dict):
        return None
    for key in ("quote", "text", "excerpt", "content"):
        value = legacy_source.get(key)
        if isinstance(value, str):
            stripped = value.strip()
            if stripped:
                return stripped
    return None


def _extract_page_number(legacy_source: Any) -> int | None:
    if not isinstance(legacy_source, dict):
        return None
    for key in ("page", "page_number"):
        value = legacy_source.get(key)
        if isinstance(value, int) and value > 0:
            return value
        if isinstance(value, str) and value.strip().isdigit():
            parsed = int(value.strip())
            if parsed > 0:
                return parsed
    return None


def _extract_source_hints(legacy_source: Any) -> dict[str, str]:
    hints: dict[str, str] = {}
    if not isinstance(legacy_source, dict):
        return hints
    for key in ("source_ref", "document_id", "manifest_id", "anchor", "filename"):
        value = legacy_source.get(key)
        if isinstance(value, str) and value.strip():
            hints[key] = value.strip()
        elif isinstance(value, uuid.UUID):
            hints[key] = str(value)
    return hints


def _extract_amount_source_dict(amount: CaseAmountItem) -> dict[str, Any] | None:
    """Выбрать dict-источник цитаты для amount (legal_basis приоритетнее metadata)."""
    for candidate in (amount.legal_basis, amount.metadata_json):
        if isinstance(candidate, dict) and _extract_quote(candidate):
            return candidate
    if isinstance(amount.legal_basis, dict):
        return amount.legal_basis
    if isinstance(amount.metadata_json, dict):
        return amount.metadata_json
    return None


async def _load_case_spans(
    session: AsyncSession, *, case_id: uuid.UUID
) -> list[CaseEvidenceSpan]:
    stmt = (
        select(CaseEvidenceSpan)
        .where(CaseEvidenceSpan.case_id == case_id)
        .order_by(CaseEvidenceSpan.created_at.asc(), CaseEvidenceSpan.id.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def _load_existing_fact_link_pairs(
    session: AsyncSession, *, case_id: uuid.UUID, fact_ids: list[uuid.UUID]
) -> set[tuple[uuid.UUID, uuid.UUID, str]]:
    if not fact_ids:
        return set()
    stmt = select(
        CaseFactEvidenceLink.fact_id,
        CaseFactEvidenceLink.evidence_span_id,
        CaseFactEvidenceLink.link_role,
    ).where(
        CaseFactEvidenceLink.case_id == case_id,
        CaseFactEvidenceLink.fact_id.in_(fact_ids),
    )
    rows = (await session.execute(stmt)).all()
    return {(fact_id, span_id, role) for fact_id, span_id, role in rows}


async def _load_existing_amount_link_pairs(
    session: AsyncSession, *, case_id: uuid.UUID, amount_ids: list[uuid.UUID]
) -> set[tuple[uuid.UUID, uuid.UUID, str]]:
    if not amount_ids:
        return set()
    stmt = select(
        CaseAmountEvidenceLink.amount_item_id,
        CaseAmountEvidenceLink.evidence_span_id,
        CaseAmountEvidenceLink.link_role,
    ).where(
        CaseAmountEvidenceLink.case_id == case_id,
        CaseAmountEvidenceLink.amount_item_id.in_(amount_ids),
    )
    rows = (await session.execute(stmt)).all()
    return {(amount_id, span_id, role) for amount_id, span_id, role in rows}


def _match_quote_candidates(
    *,
    quote: str,
    spans: list[CaseEvidenceSpan],
    page_number: int | None,
    source_hints: dict[str, str],
) -> tuple[list[CaseEvidenceSpan], str]:
    """Вернуть уникальные span-кандидаты и метод/причину.

    Консервативно: только exact/normalized через source_span_resolver.
    """
    candidates: list[CaseEvidenceSpan] = []
    methods: set[str] = set()

    # Ограничение по source hints, если они есть и дают непустое пересечение.
    narrowed = spans
    doc_hint = source_hints.get("document_id")
    manifest_hint = source_hints.get("manifest_id")
    if doc_hint:
        try:
            doc_uuid = uuid.UUID(doc_hint)
        except ValueError:
            doc_uuid = None
        if doc_uuid is not None:
            by_doc = [s for s in narrowed if s.document_id == doc_uuid]
            if by_doc:
                narrowed = by_doc
    if manifest_hint:
        try:
            manifest_uuid = uuid.UUID(manifest_hint)
        except ValueError:
            manifest_uuid = None
        if manifest_uuid is not None:
            by_manifest = [s for s in narrowed if s.manifest_id == manifest_uuid]
            if by_manifest:
                narrowed = by_manifest
    if page_number is not None:
        by_page = [s for s in narrowed if s.page_number == page_number]
        if by_page:
            narrowed = by_page

    for span in narrowed:
        haystack = span.quote or ""
        if not haystack.strip():
            continue
        resolution = resolve_span(haystack, quote, page_number=span.page_number)
        if not resolution.found or resolution.method not in {"exact", "normalized"}:
            continue
        # resolve_span возвращает found только для единственного кандидата внутри haystack.
        candidates.append(span)
        methods.add(resolution.method)

    if not candidates:
        return [], "not_found"
    # Дедуп по span.id на всякий случай.
    uniq: dict[uuid.UUID, CaseEvidenceSpan] = {span.id: span for span in candidates}
    candidates = list(uniq.values())
    if len(candidates) > 1:
        return candidates, "ambiguous"
    method = "exact" if methods == {"exact"} else "normalized"
    return candidates, method


async def _process_fact(
    *,
    session: AsyncSession,
    fact: CaseFact,
    spans_by_id: dict[uuid.UUID, CaseEvidenceSpan],
    case_spans: list[CaseEvidenceSpan],
    existing_pairs: set[tuple[uuid.UUID, uuid.UUID, str]],
    counters: Counters,
    apply: bool,
) -> None:
    counters.scanned_facts += 1
    span_ids, invalid = _normalize_uuid_list(fact.evidence_span_ids)
    if invalid:
        counters.invalid_span_ids += invalid
        counters.bump_reason("invalid_span_id")

    had_id_input = bool(span_ids) or invalid > 0
    linked_by_id = False
    for span_id in span_ids:
        span = spans_by_id.get(span_id)
        if span is None:
            counters.missing_span_ids += 1
            counters.bump_reason("missing_span_id")
            continue
        linked_by_id = True
        key = (fact.id, span.id, "supports")
        if key in existing_pairs:
            counters.skipped_existing += 1
            continue
        if apply:
            await link_fact_to_evidence(
                session,
                case_id=fact.case_id,
                fact_id=fact.id,
                evidence_span_id=span.id,
                link_role="supports",
                quote_match_status="id_match",
                confidence=1.0,
                metadata_json={"source": "backfill", "method": "evidence_span_id", "version": "v1"},
            )
        existing_pairs.add(key)
        counters.linked_new += 1
        counters.bump_reason("linked_id_match")

    if linked_by_id:
        counters.facts_with_id_candidates += 1
        return

    # Fallback только когда IDs пусты/не заданы. Если IDs были заданы, но не разрешились —
    # это unresolved по ID, без quote-fallback (не выдумываем связь).
    if had_id_input:
        counters.unresolved += 1
        counters.bump_reason("unresolved_span_ids")
        return

    quote = _extract_quote(fact.legacy_source)
    if not quote:
        counters.unresolved += 1
        counters.bump_reason("unresolved_no_quote")
        return

    counters.facts_with_fallback_quote += 1
    page_number = _extract_page_number(fact.legacy_source)
    source_hints = _extract_source_hints(fact.legacy_source)
    candidates, reason = _match_quote_candidates(
        quote=quote,
        spans=case_spans,
        page_number=page_number,
        source_hints=source_hints,
    )
    if reason == "ambiguous":
        counters.ambiguous += 1
        counters.bump_reason("ambiguous_quote_match")
        return
    if reason == "not_found" or not candidates:
        counters.not_found += 1
        counters.bump_reason("quote_not_found")
        return

    span = candidates[0]
    key = (fact.id, span.id, "supports")
    if key in existing_pairs:
        counters.skipped_existing += 1
        return

    if apply:
        await link_fact_to_evidence(
            session,
            case_id=fact.case_id,
            fact_id=fact.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status=reason,  # exact|normalized
            confidence=0.9 if reason == "exact" else 0.75,
            metadata_json={
                "source": "backfill",
                "method": "legacy_source_quote",
                "version": "v1",
                "quote_match": reason,
            },
        )
    existing_pairs.add(key)
    counters.linked_new += 1
    counters.bump_reason(f"linked_{reason}")


async def _process_amount(
    *,
    session: AsyncSession,
    amount: CaseAmountItem,
    spans_by_id: dict[uuid.UUID, CaseEvidenceSpan],
    case_spans: list[CaseEvidenceSpan],
    existing_pairs: set[tuple[uuid.UUID, uuid.UUID, str]],
    counters: Counters,
    apply: bool,
) -> None:
    counters.amounts_scanned += 1
    span_ids, invalid = _normalize_uuid_list(amount.evidence_span_ids)
    if invalid:
        counters.amount_invalid_span_ids += invalid
        counters.bump_reason("amount_invalid_span_id")

    had_id_input = bool(span_ids) or invalid > 0
    linked_by_id = False
    for span_id in span_ids:
        span = spans_by_id.get(span_id)
        if span is None:
            counters.amount_missing_span_ids += 1
            counters.bump_reason("amount_missing_span_id")
            continue
        linked_by_id = True
        key = (amount.id, span.id, "supports")
        if key in existing_pairs:
            counters.amount_skipped_existing += 1
            continue
        if apply:
            await link_amount_to_evidence(
                session,
                case_id=amount.case_id,
                amount_id=amount.id,
                evidence_span_id=span.id,
                link_role="supports",
                quote_match_status="id_match",
                confidence=1.0,
                metadata_json={
                    "source": "backfill",
                    "method": "evidence_span_id",
                    "version": "v1",
                },
            )
        existing_pairs.add(key)
        counters.amount_links_new += 1
        counters.bump_reason("amount_linked_id_match")

    if linked_by_id:
        counters.amounts_with_id_candidates += 1
        return

    if had_id_input:
        counters.amount_unresolved += 1
        counters.bump_reason("amount_unresolved_span_ids")
        return

    source_dict = _extract_amount_source_dict(amount)
    quote = _extract_quote(source_dict)
    if not quote:
        counters.amount_unresolved += 1
        counters.bump_reason("amount_unresolved_no_quote")
        return

    counters.amounts_with_fallback_quote += 1
    page_number = _extract_page_number(source_dict)
    source_hints = _extract_source_hints(source_dict)
    candidates, reason = _match_quote_candidates(
        quote=quote,
        spans=case_spans,
        page_number=page_number,
        source_hints=source_hints,
    )
    if reason == "ambiguous":
        counters.amount_ambiguous += 1
        counters.bump_reason("amount_ambiguous_quote_match")
        return
    if reason == "not_found" or not candidates:
        counters.amount_not_found += 1
        counters.bump_reason("amount_quote_not_found")
        return

    span = candidates[0]
    key = (amount.id, span.id, "supports")
    if key in existing_pairs:
        counters.amount_skipped_existing += 1
        return

    if apply:
        await link_amount_to_evidence(
            session,
            case_id=amount.case_id,
            amount_id=amount.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status=reason,  # exact|normalized
            confidence=0.9 if reason == "exact" else 0.75,
            metadata_json={
                "source": "backfill",
                "method": "legal_basis_or_metadata_quote",
                "version": "v1",
                "quote_match": reason,
            },
        )
    existing_pairs.add(key)
    counters.amount_links_new += 1
    counters.bump_reason(f"amount_linked_{reason}")


async def _process_batch(
    *,
    settings: Settings,
    facts: list[CaseFact],
    counters: Counters,
    apply: bool,
) -> None:
    if not facts:
        return
    counters.batches += 1
    case_ids = list(dict.fromkeys([f.case_id for f in facts]))
    counters.cases_touched += len(case_ids)

    manager = create_engine_and_session(settings)
    _, session_factory = await manager.__aenter__()
    try:
        async with session_factory() as session:
            # Загружаем spans по кейсам батча.
            spans_by_case: dict[uuid.UUID, list[CaseEvidenceSpan]] = {}
            span_index_by_case: dict[uuid.UUID, dict[uuid.UUID, CaseEvidenceSpan]] = {}
            for case_id in case_ids:
                spans = await _load_case_spans(session, case_id=case_id)
                spans_by_case[case_id] = spans
                span_index_by_case[case_id] = {s.id: s for s in spans}

            existing_pairs_by_case: dict[uuid.UUID, set[tuple[uuid.UUID, uuid.UUID, str]]] = {}
            for case_id in case_ids:
                case_fact_ids = [f.id for f in facts if f.case_id == case_id]
                existing_pairs_by_case[case_id] = await _load_existing_fact_link_pairs(
                    session, case_id=case_id, fact_ids=case_fact_ids
                )

            for fact in facts:
                try:
                    await _process_fact(
                        session=session,
                        fact=fact,
                        spans_by_id=span_index_by_case.get(fact.case_id, {}),
                        case_spans=spans_by_case.get(fact.case_id, []),
                        existing_pairs=existing_pairs_by_case.setdefault(fact.case_id, set()),
                        counters=counters,
                        apply=apply,
                    )
                except Exception:
                    counters.errors += 1
                    counters.bump_reason("error")
                    logger.exception(
                        "backfill error case_id=%s fact_id=%s",
                        fact.case_id,
                        fact.id,
                    )

            if apply:
                await session.commit()
            else:
                await session.rollback()
    finally:
        await manager.__aexit__(None, None, None)


async def _process_amount_batch(
    *,
    settings: Settings,
    amounts: list[CaseAmountItem],
    counters: Counters,
    apply: bool,
) -> None:
    if not amounts:
        return
    counters.amount_batches += 1
    case_ids = list(dict.fromkeys([a.case_id for a in amounts]))
    counters.amount_cases_touched += len(case_ids)

    manager = create_engine_and_session(settings)
    _, session_factory = await manager.__aenter__()
    try:
        async with session_factory() as session:
            spans_by_case: dict[uuid.UUID, list[CaseEvidenceSpan]] = {}
            span_index_by_case: dict[uuid.UUID, dict[uuid.UUID, CaseEvidenceSpan]] = {}
            for case_id in case_ids:
                spans = await _load_case_spans(session, case_id=case_id)
                spans_by_case[case_id] = spans
                span_index_by_case[case_id] = {s.id: s for s in spans}

            existing_pairs_by_case: dict[uuid.UUID, set[tuple[uuid.UUID, uuid.UUID, str]]] = {}
            for case_id in case_ids:
                case_amount_ids = [a.id for a in amounts if a.case_id == case_id]
                existing_pairs_by_case[case_id] = await _load_existing_amount_link_pairs(
                    session, case_id=case_id, amount_ids=case_amount_ids
                )

            for amount in amounts:
                try:
                    await _process_amount(
                        session=session,
                        amount=amount,
                        spans_by_id=span_index_by_case.get(amount.case_id, {}),
                        case_spans=spans_by_case.get(amount.case_id, []),
                        existing_pairs=existing_pairs_by_case.setdefault(amount.case_id, set()),
                        counters=counters,
                        apply=apply,
                    )
                except Exception:
                    counters.amount_errors += 1
                    counters.bump_reason("amount_error")
                    logger.exception(
                        "backfill amount error case_id=%s amount_id=%s",
                        amount.case_id,
                        amount.id,
                    )

            if apply:
                await session.commit()
            else:
                await session.rollback()
    finally:
        await manager.__aexit__(None, None, None)


async def _load_facts(
    *,
    settings: Settings,
    case_id: uuid.UUID | None,
    limit: int,
) -> list[CaseFact]:
    manager = create_engine_and_session(settings)
    _, session_factory = await manager.__aenter__()
    try:
        async with session_factory() as session:
            stmt = select(CaseFact).order_by(
                CaseFact.case_id.asc(),
                CaseFact.created_at.asc(),
                CaseFact.id.asc(),
            )
            if case_id is not None:
                stmt = stmt.where(CaseFact.case_id == case_id)
            if limit > 0:
                stmt = stmt.limit(limit)
            return list((await session.execute(stmt)).scalars().all())
    finally:
        await manager.__aexit__(None, None, None)


async def _load_amounts(
    *,
    settings: Settings,
    case_id: uuid.UUID | None,
    limit: int,
) -> list[CaseAmountItem]:
    manager = create_engine_and_session(settings)
    _, session_factory = await manager.__aenter__()
    try:
        async with session_factory() as session:
            stmt = select(CaseAmountItem).order_by(
                CaseAmountItem.case_id.asc(),
                CaseAmountItem.created_at.asc(),
                CaseAmountItem.id.asc(),
            )
            if case_id is not None:
                stmt = stmt.where(CaseAmountItem.case_id == case_id)
            if limit > 0:
                stmt = stmt.limit(limit)
            return list((await session.execute(stmt)).scalars().all())
    finally:
        await manager.__aexit__(None, None, None)


async def main_async(argv: list[str]) -> int:
    args = _parse_args(argv)
    apply = bool(args.apply)
    dry_run = not apply
    case_id: uuid.UUID | None = args.case_id
    limit = max(0, int(args.limit))
    batch_size = max(1, int(args.batch_size))
    include_amounts = bool(getattr(args, "include_amounts", False))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    settings = Settings()
    db_url = build_database_url(settings)
    logger.info(
        "start mode=%s case_id=%s limit=%s batch_size=%s include_amounts=%s db=%s",
        "apply" if apply else "dry-run",
        str(case_id) if case_id else None,
        limit,
        batch_size,
        include_amounts,
        describe_url(db_url),
    )

    if dry_run:
        logger.info("dry-run: no DB writes/commits will be performed")

    facts = await _load_facts(settings=settings, case_id=case_id, limit=limit)
    logger.info("facts_selected=%s", len(facts))

    counters = Counters()
    for i in range(0, len(facts), batch_size):
        batch = facts[i : i + batch_size]
        await _process_batch(settings=settings, facts=batch, counters=counters, apply=apply)
        logger.info(
            "progress mode=%s batches=%s scanned=%s linked_new=%s skipped_existing=%s "
            "ambiguous=%s unresolved=%s errors=%s",
            "apply" if apply else "dry-run",
            counters.batches,
            counters.scanned_facts,
            counters.linked_new,
            counters.skipped_existing,
            counters.ambiguous,
            counters.unresolved,
            counters.errors,
        )

    if include_amounts:
        amounts = await _load_amounts(settings=settings, case_id=case_id, limit=limit)
        logger.info("amounts_selected=%s", len(amounts))
        for i in range(0, len(amounts), batch_size):
            batch = amounts[i : i + batch_size]
            await _process_amount_batch(
                settings=settings, amounts=batch, counters=counters, apply=apply
            )
            logger.info(
                "amount_progress mode=%s batches=%s scanned=%s linked_new=%s skipped_existing=%s "
                "ambiguous=%s unresolved=%s errors=%s",
                "apply" if apply else "dry-run",
                counters.amount_batches,
                counters.amounts_scanned,
                counters.amount_links_new,
                counters.amount_skipped_existing,
                counters.amount_ambiguous,
                counters.amount_unresolved,
                counters.amount_errors,
            )

    logger.info("done mode=%s summary=%s", "apply" if apply else "dry-run", counters.as_dict())
    # Machine-readable final line (no PII).
    print(f"BACKFILL_SUMMARY {counters.as_dict()}")
    total_errors = counters.errors + counters.amount_errors
    return 0 if total_errors == 0 else 2


def main(argv: list[str]) -> int:
    return asyncio.run(main_async(argv))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
