"""Traceable case evidence/amount ledger context for verification and draft pipeline.

Stage 4, additive. Builds a lightweight, provenance-aware summary from persisted
case_evidence_spans, case_facts, and case_amount_items (including
reconciliation/conflicts). Used to
bind legal/support checks to evidence and to enforce fail-closed behavior when
ledger/conflicts/provenance are insufficient.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.case_evidence import (
    CaseAmountItemRepository,
    CaseEvidenceSpanRepository,
    CaseFactRepository,
)
from app.models.entities import Case, CaseEvent, CaseEventMention

_DATE_DMY_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_RU_RE = re.compile(
    r"\b(\d{1,2})\s+"
    r"(январ[яь]|феврал[яь]|марта?|апрел[яь]|ма[яй]|июн[яь]|июл[яь]|августа?"
    r"|сентябр[яь]|октябр[яь]|ноябр[яь]|декабр[яь])"
    r"\s+(\d{4})(?:\s*(?:г\.|года|год))?",
    re.I,
)
_RU_MONTHS: dict[str, int] = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "ма": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}

_MATERIAL_EVENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "payment",
        (
            "оплат",
            "уплат",
            "платеж",
            "платёж",
            "перечисл",
            "поступил",
            "получен",
            "возврат",
            "квитанц",
            "чек",
            "чека",
        ),
    ),
    (
        "debt",
        (
            "займ",
            "заём",
            "расписк",
            "долг",
            "денежн",
            "сумм",
            "передал",
            "получил",
        ),
    ),
    (
        "contract",
        ("договор", "соглашен", "соглашён", "заключен", "заключён"),
    ),
)

# Общий маркер материального события, когда тип не уточняется, но дата привязана к
# денежному/договорному действию в тексте.
_GENERIC_MATERIAL_KEYWORDS: tuple[str, ...] = (
    "оплат",
    "уплат",
    "платеж",
    "платёж",
    "перечисл",
    "поступил",
    "возврат",
    "займ",
    "заём",
    "расписк",
    "долг",
    "договор",
    "передал денеж",
    "получил денеж",
)


def _money_from_minor(minor: int | None, currency: str = "RUB") -> dict[str, Any] | None:
    if minor is None:
        return None
    try:
        value = int(minor) / 100.0
    except Exception:
        return None
    return {"value": value, "minor_units": int(minor), "currency": currency}


def _all_explicit_dates(text: str) -> list[date]:
    """Все валидные календарные даты текста (числовые и «12 января 2025 года»)."""
    if not text:
        return []
    found: list[date] = []
    for match in _DATE_DMY_RE.finditer(text):
        try:
            found.append(date(int(match.group(3)), int(match.group(2)), int(match.group(1))))
        except ValueError:
            continue
    for match in _DATE_RU_RE.finditer(text):
        word = match.group(2).lower()
        month = next(
            (number for stem, number in _RU_MONTHS.items() if word.startswith(stem)),
            None,
        )
        if month is None:
            continue
        try:
            found.append(date(int(match.group(3)), month, int(match.group(1))))
        except ValueError:
            continue
    for match in _DATE_ISO_RE.finditer(text):
        try:
            found.append(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            continue
    unique: list[date] = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return unique


def _parse_explicit_date(text: str) -> date | None:
    """Извлечь явную дату из текста. Только валидные календарные даты."""
    dates = _all_explicit_dates(text)
    return dates[0] if dates else None


def _extract_material_event_date_from_text(text: str) -> tuple[date, str] | None:
    """Вернуть (дата, fact_type) только при явной дате и привязке к событию.

    Не угадывает: дата берётся только из текста, тип — только по ключевым словам
    материального события в том же фрагменте. Если в одном фрагменте несколько
    разных валидных дат, дата не выбирается (нужна проверка специалистом).
    """
    if not text:
        return None
    dates = _all_explicit_dates(text)
    if len(dates) != 1:
        return None
    parsed = dates[0]
    lowered = text.lower()
    if not any(k in lowered for k in _GENERIC_MATERIAL_KEYWORDS):
        return None
    for fact_type, keywords in _MATERIAL_EVENT_KEYWORDS:
        if any(k in lowered for k in keywords):
            return parsed, fact_type
    return parsed, "material_event"


_NORM_AS_OF_MATERIAL_FACT_TYPES = frozenset(
    {
        "material_event",
        "obligation",
        "violation",
        "breach",
        "payment",
        "non_payment",
        "due_date",
        "damage",
        "contract",
        "delivery",
        "service",
        "harm",
        "invoice",
        "transfer",
        "event",
        "debt",
    }
)


def _has_usable_material_event_date(fact_refs: list[dict[str, Any]]) -> bool:
    """Есть ли среди фактов хоть одна валидная материальная дата события.

    Проверка намеренно согласована с norm_as_of: учитываем только типы фактов,
    которые resolver признаёт материальными кандидатами. Факты вида ``date:*``
    сюда не попадают (resolver их не использует), поэтому fallback может
    дополнить trace context датой из текста документа.
    """
    for ref in fact_refs:
        event_date = ref.get("event_date")
        if not isinstance(event_date, str) or not event_date.strip():
            continue
        if _parse_explicit_date(event_date) is None:
            try:
                date.fromisoformat(event_date[:10])
            except ValueError:
                continue
        fact_type = str(ref.get("fact_type") or "").strip().lower()
        if fact_type in _NORM_AS_OF_MATERIAL_FACT_TYPES:
            return True
        # Явно подтверждённый факт с датой — как у norm_as_of.
        status = str(ref.get("status") or "").strip().lower()
        source_kind = str(ref.get("source_kind") or "").strip().lower()
        confirmed = ref.get("confirmed") is True or str(ref.get("confirmed", "")).lower() in {
            "1",
            "true",
            "yes",
            "confirmed",
        }
        explicit = ref.get("explicit") is True
        if status not in {"rejected", "conflict", "invalid"} and (
            explicit
            or (confirmed and status == "confirmed")
            or (
                source_kind in {"explicit", "user_confirmed", "confirmed_field", "manual"}
                and (confirmed or status == "confirmed")
            )
        ):
            return True
    return False


def _synthetic_material_facts_from_spans(
    span_refs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Детерминированно извлечь факты с event_date из цитат доказательственных спанов.

    Используется только как fallback, когда в БД нет материальных фактов с датой.
    Дата и привязка берутся только из текста спана; при неоднозначности (разные даты)
    ничего не возвращаем.
    """
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str | None]] = set()
    for span in span_refs:
        full_quote = str(span.get("_full_quote") or span.get("quote") or "").strip()
        if not full_quote:
            continue
        extracted = _extract_material_event_date_from_text(full_quote)
        if extracted is None:
            continue
        event_date, fact_type = extracted
        date_iso = event_date.isoformat()
        dedupe_key = (date_iso, fact_type, str(span.get("document_id") or ""))
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        evidence_span_id = span.get("evidence_span_id")
        preview = full_quote[:240]
        candidates.append(
            {
                "fact_id": (
                    f"trace:span_date:{date_iso}:{fact_type}:{(str(evidence_span_id or ''))[:8]}"
                ),
                "fact_type": fact_type,
                "status": "extracted",
                "source": "trace_context_deterministic",
                "normalized_value": {
                    "value": preview,
                    "event_date": date_iso,
                    "derived_from": "evidence_span_quote",
                },
                "evidence_span_ids": [evidence_span_id] if evidence_span_id else [],
                "event_date": date_iso,
                "metadata": {
                    "deterministic": True,
                    "source": "trace_context_deterministic",
                    "document_id": span.get("document_id"),
                    "page_number": span.get("page_number"),
                    "span_id": span.get("span_id"),
                    "quote": preview,
                },
            }
        )

    if not candidates:
        return []

    unique_dates = {str(item["event_date"]) for item in candidates}
    if len(unique_dates) != 1:
        # Несколько разных дат материальных событий без подтверждённого выбора —
        # не подставляем, чтобы не выдумывать/не выбрать неверную.
        return []
    return candidates


async def load_case_trace_context(
    session: AsyncSession,
    case_id: uuid.UUID,
    *,
    span_limit: int = 500,
    fact_limit: int = 500,
    amount_limit: int = 500,
    mention_limit: int = 500,
) -> dict[str, Any]:
    spans = await CaseEvidenceSpanRepository(session).list_for_case(case_id, limit=span_limit)
    facts = await CaseFactRepository(session).list_for_case(case_id, limit=fact_limit)
    amounts = await CaseAmountItemRepository(session).list_for_case(case_id, limit=amount_limit)

    mention_rows: list[CaseEventMention] = []
    event_count = 0
    try:
        mention_rows = list(
            (
                await session.execute(
                    select(CaseEventMention)
                    .where(CaseEventMention.case_id == case_id)
                    .order_by(CaseEventMention.created_at.asc())
                    .limit(mention_limit)
                )
            )
            .scalars()
            .all()
        )
    except Exception:
        mention_rows = []
    try:
        event_rows = list(
            (
                await session.execute(
                    select(CaseEvent.id).where(CaseEvent.case_id == case_id).limit(mention_limit)
                )
            )
            .scalars()
            .all()
        )
        event_count = len(event_rows)
    except Exception:
        event_count = 0

    span_refs = []
    span_texts_for_date_fallback: list[dict[str, Any]] = []
    for s in spans:
        quote = s.quote or ""
        meta = s.metadata_json or {}
        span_ref = {
            "evidence_span_id": str(s.id),
            "span_id": str(s.span_id) if s.span_id else None,
            "manifest_id": str(s.manifest_id) if s.manifest_id else None,
            "document_id": str(s.document_id) if s.document_id else None,
            "page_number": s.page_number,
            "page_label": s.page_label,
            "char_start": s.char_start,
            "char_end": s.char_end,
            "chunk_id": str(s.chunk_id) if s.chunk_id else None,
            "text_hash": (
                hashlib.sha256(quote.encode("utf-8", "ignore")).hexdigest()
                if quote
                else None
            ),
            "quote": quote[:240],
            "status": s.status,
            "source": meta.get("source"),
            "source_document": meta.get("source_document"),
        }
        span_refs.append(span_ref)
        if quote.strip():
            span_texts_for_date_fallback.append(
                {
                    **span_ref,
                    "quote": quote[:2000],
                    "_full_quote": quote,
                }
            )

    fact_refs = []
    amount_fact_conflicts = []
    for f in facts:
        ref = {
            "fact_id": str(f.id),
            "fact_type": f.fact_type,
            "status": f.status,
            "source": f.source,
            "normalized_value": f.normalized_value,
            "evidence_span_ids": [str(x) for x in (f.evidence_span_ids or [])],
            # event_date нужен norm_as_of для выбора редакции материальной нормы.
            "event_date": f.event_date.isoformat() if f.event_date else None,
        }
        fact_refs.append(ref)
        if f.source == "amount_reconciliation" or f.fact_type in {
            "amount_conflict",
            "amount_duplicate",
            "amount_reconciliation",
        }:
            amount_fact_conflicts.append(ref)

    event_mentions = []
    for m in mention_rows:
        event_mentions.append(
            {
                "mention_id": str(m.id),
                "event_id": str(m.event_id) if m.event_id else None,
                "event_type": m.event_type,
                "mention_text": (m.mention_text or "")[:240],
                "quote_text": (m.quote_text or "")[:240],
                "document_id": str(m.document_id) if m.document_id else None,
                "evidence_span_id": str(m.evidence_span_id) if m.evidence_span_id else None,
                "source_ref": m.source_ref,
                "document_date": m.document_date.isoformat() if m.document_date else None,
                "factual_action_date": (
                    m.factual_action_date.isoformat() if m.factual_action_date else None
                ),
                "received_date": m.received_date.isoformat() if m.received_date else None,
                "event_date_from": m.event_date_from.isoformat() if m.event_date_from else None,
                "event_date_to": m.event_date_to.isoformat() if m.event_date_to else None,
                "status": m.status,
                "confidence": m.confidence,
            }
        )

    # Fallback: если в БД нет материальных фактов с датой события, пытаемся
    # детерминированно извлечь дату из цитат evidence-спанов. Только явная дата
    # + явная привязка к материальному событию; при неоднозначности не подставляем.
    synthetic_fact_refs: list[dict[str, Any]] = []
    if not _has_usable_material_event_date(fact_refs):
        synthetic_fact_refs = _synthetic_material_facts_from_spans(span_texts_for_date_fallback)
        if synthetic_fact_refs:
            fact_refs.extend(synthetic_fact_refs)

    amount_refs = []
    conflicts = []
    ledger_by_type: dict[str, list[dict[str, Any]]] = {}
    for a in amounts:
        meta = a.metadata_json or {}
        item = {
            "amount_item_id": str(a.id),
            "amount_type": a.amount_type,
            "value_minor_units": int(a.value_minor_units),
            "money": _money_from_minor(int(a.value_minor_units), a.currency or "RUB"),
            "currency": a.currency,
            "source_role": a.source_role,
            "claimant_id": str(a.claimant_id) if a.claimant_id else None,
            "status": a.status,
            "included_in_total_id": str(a.included_in_total_id) if a.included_in_total_id else None,
            "evidence_span_ids": [str(x) for x in (a.evidence_span_ids or [])],
            "has_trace": bool(a.evidence_span_ids),
            "conflict": bool(
                meta.get("reconciliation_conflict")
                or meta.get("reconciliation_mismatch")
                or a.status == "conflicted"
            ),
            "metadata": {
                k: v
                for k, v in meta.items()
                if k in {
                    "reconciliation_conflict",
                    "reconciliation_mismatch",
                    "component_item_ids",
                    "component_sum_minor_units",
                    "source",
                }
            },
        }
        amount_refs.append(item)
        ledger_by_type.setdefault(a.amount_type or "unknown", []).append(item)
        if item["conflict"]:
            conflicts.append(item)

    known_values = sorted({int(a.value_minor_units) for a in amounts})
    has_untraced_amounts = any(not it["evidence_span_ids"] for it in amount_refs)
    has_amount_conflicts = bool(conflicts or amount_fact_conflicts)

    # Процессуальная дата: явное поле дела (дата подачи/возбуждения). Без неё
    # процессуальные нормы (ГПК) не могут подтвердить редакцию на дату.
    procedural_dates: dict[str, str] = {}
    try:
        filing_date = (
            await session.execute(select(Case.filing_date).where(Case.id == case_id))
        ).scalar_one_or_none()
        if isinstance(filing_date, date):
            procedural_dates["filing_date"] = filing_date.isoformat()
    except Exception:
        procedural_dates = {}

    return {
        "enabled": True,
        "evidence_spans": span_refs,
        "facts": fact_refs,
        "procedural_dates": procedural_dates,
        "event_mentions": event_mentions,
        "amount_ledger": {
            "items": amount_refs,
            "by_type": ledger_by_type,
            "known_minor_units": known_values,
            "totals": [
                it
                for it in amount_refs
                if "total" in str(it.get("amount_type") or "").lower()
            ],
        },
        "amount_conflicts": {
            "items": conflicts,
            "facts": amount_fact_conflicts,
            "has_conflicts": has_amount_conflicts,
        },
        "provenance": {
            "case_id": str(case_id),
            "spans_count": len(span_refs),
            "facts_count": len(fact_refs),
            "event_mentions_count": len(event_mentions),
            "case_events_count": event_count,
            "synthetic_date_facts_count": len(synthetic_fact_refs),
            "amount_items_count": len(amount_refs),
            "has_untraced_amounts": has_untraced_amounts,
            "traceable": bool(span_refs or fact_refs or amount_refs or event_mentions),
        },
    }
