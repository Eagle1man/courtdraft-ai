"""Сервис привязки evidence spans к фактам/суммам дела.

Не коммитит транзакцию: вызывающий управляет границей.
Не делает LLM/сеть. Только проверка принадлежности case_id и запись ссылок.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import (
    CaseAmountEvidenceLink,
    CaseAmountItem,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
)


@dataclass(frozen=True, slots=True)
class LinkInput:
    """Вход для атомарной замены ссылок факта."""

    evidence_span_id: uuid.UUID
    link_role: str = "supports"
    quote_match_status: str = "unverified"
    confidence: float | None = None
    metadata_json: dict[str, Any] | None = None


def _normalize_role(role: str) -> str:
    value = role.strip()
    if not value:
        raise ValueError("link_role must not be empty")
    return value


def _normalize_match_status(status: str) -> str:
    value = status.strip()
    if not value:
        raise ValueError("quote_match_status must not be empty")
    return value


async def _get_fact_in_case(
    session: AsyncSession, *, case_id: uuid.UUID, fact_id: uuid.UUID
) -> CaseFact:
    fact = await session.get(CaseFact, fact_id)
    if fact is None or fact.case_id != case_id:
        raise ValueError("fact does not belong to case")
    return fact


async def _get_amount_in_case(
    session: AsyncSession, *, case_id: uuid.UUID, amount_id: uuid.UUID
) -> CaseAmountItem:
    amount = await session.get(CaseAmountItem, amount_id)
    if amount is None or amount.case_id != case_id:
        raise ValueError("amount does not belong to case")
    return amount


async def _get_evidence_in_case(
    session: AsyncSession, *, case_id: uuid.UUID, evidence_span_id: uuid.UUID
) -> CaseEvidenceSpan:
    span = await session.get(CaseEvidenceSpan, evidence_span_id)
    if span is None or span.case_id != case_id:
        raise ValueError("evidence span does not belong to case")
    return span


async def link_fact_to_evidence(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    evidence_span_id: uuid.UUID,
    link_role: str = "supports",
    quote_match_status: str = "unverified",
    confidence: float | None = None,
    metadata_json: dict[str, Any] | None = None,
) -> CaseFactEvidenceLink:
    """Создать (или вернуть существующую) связь факт -> evidence span."""
    await _get_fact_in_case(session, case_id=case_id, fact_id=fact_id)
    await _get_evidence_in_case(session, case_id=case_id, evidence_span_id=evidence_span_id)
    role = _normalize_role(link_role)
    match_status = _normalize_match_status(quote_match_status)

    stmt = select(CaseFactEvidenceLink).where(
        CaseFactEvidenceLink.case_id == case_id,
        CaseFactEvidenceLink.fact_id == fact_id,
        CaseFactEvidenceLink.evidence_span_id == evidence_span_id,
        CaseFactEvidenceLink.link_role == role,
    )
    existing = (await session.execute(stmt)).scalars().first()
    if existing is not None:
        # Идемпотентность: не плодим дубликаты при повторной привязке.
        if existing.quote_match_status != match_status:
            existing.quote_match_status = match_status
        if confidence is not None:
            existing.confidence = confidence
        if metadata_json is not None:
            existing.metadata_json = metadata_json
        await session.flush()
        return existing

    row = CaseFactEvidenceLink(
        case_id=case_id,
        fact_id=fact_id,
        evidence_span_id=evidence_span_id,
        link_role=role,
        quote_match_status=match_status,
        confidence=confidence,
        metadata_json=metadata_json or {},
    )
    session.add(row)
    await session.flush()
    return row


async def link_amount_to_evidence(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    amount_id: uuid.UUID,
    evidence_span_id: uuid.UUID,
    link_role: str = "supports",
    quote_match_status: str = "unverified",
    confidence: float | None = None,
    metadata_json: dict[str, Any] | None = None,
) -> CaseAmountEvidenceLink:
    """Создать (или вернуть существующую) связь amount -> evidence span."""
    await _get_amount_in_case(session, case_id=case_id, amount_id=amount_id)
    await _get_evidence_in_case(session, case_id=case_id, evidence_span_id=evidence_span_id)
    role = _normalize_role(link_role)
    match_status = _normalize_match_status(quote_match_status)

    stmt = select(CaseAmountEvidenceLink).where(
        CaseAmountEvidenceLink.case_id == case_id,
        CaseAmountEvidenceLink.amount_item_id == amount_id,
        CaseAmountEvidenceLink.evidence_span_id == evidence_span_id,
        CaseAmountEvidenceLink.link_role == role,
    )
    existing = (await session.execute(stmt)).scalars().first()
    if existing is not None:
        if existing.quote_match_status != match_status:
            existing.quote_match_status = match_status
        if confidence is not None:
            existing.confidence = confidence
        if metadata_json is not None:
            existing.metadata_json = metadata_json
        await session.flush()
        return existing

    row = CaseAmountEvidenceLink(
        case_id=case_id,
        amount_item_id=amount_id,
        evidence_span_id=evidence_span_id,
        link_role=role,
        quote_match_status=match_status,
        confidence=confidence,
        metadata_json=metadata_json or {},
    )
    session.add(row)
    await session.flush()
    return row


async def replace_fact_links(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    links: list[LinkInput],
) -> list[CaseFactEvidenceLink]:
    """Атомарно заменить ссылки факта в рамках транзакции вызывающего."""
    await _get_fact_in_case(session, case_id=case_id, fact_id=fact_id)

    # Валидируем все evidence до удаления, чтобы не потерять ссылки при ошибке.
    normalized: list[tuple[uuid.UUID, str, str, float | None, dict[str, Any]]] = []
    seen: set[tuple[uuid.UUID, str]] = set()
    for item in links:
        await _get_evidence_in_case(
            session, case_id=case_id, evidence_span_id=item.evidence_span_id
        )
        role = _normalize_role(item.link_role)
        match_status = _normalize_match_status(item.quote_match_status)
        key = (item.evidence_span_id, role)
        if key in seen:
            # Дубликат во входе: оставляем первое вхождение, замена остается детерминированной.
            continue
        seen.add(key)
        normalized.append(
            (
                item.evidence_span_id,
                role,
                match_status,
                item.confidence,
                dict(item.metadata_json or {}),
            )
        )

    await session.execute(
        delete(CaseFactEvidenceLink).where(
            CaseFactEvidenceLink.case_id == case_id,
            CaseFactEvidenceLink.fact_id == fact_id,
        )
    )
    # delete() не синхронизирует identity map автоматически для pending-особенностей;
    # flush фиксирует удаление до вставок в этой же транзакции.
    await session.flush()

    rows: list[CaseFactEvidenceLink] = []
    for evidence_span_id, role, match_status, confidence, metadata_json in normalized:
        row = CaseFactEvidenceLink(
            case_id=case_id,
            fact_id=fact_id,
            evidence_span_id=evidence_span_id,
            link_role=role,
            quote_match_status=match_status,
            confidence=confidence,
            metadata_json=metadata_json,
        )
        session.add(row)
        rows.append(row)
    await session.flush()
    return rows


async def list_fact_links(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
) -> list[CaseFactEvidenceLink]:
    """Список ссылок факта (после проверки принадлежности факта делу)."""
    await _get_fact_in_case(session, case_id=case_id, fact_id=fact_id)
    stmt = (
        select(CaseFactEvidenceLink)
        .where(
            CaseFactEvidenceLink.case_id == case_id,
            CaseFactEvidenceLink.fact_id == fact_id,
        )
        .order_by(CaseFactEvidenceLink.created_at.asc(), CaseFactEvidenceLink.id.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def list_amount_links(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    amount_id: uuid.UUID,
) -> list[CaseAmountEvidenceLink]:
    """Список ссылок amount (после проверки принадлежности amount делу)."""
    await _get_amount_in_case(session, case_id=case_id, amount_id=amount_id)
    stmt = (
        select(CaseAmountEvidenceLink)
        .where(
            CaseAmountEvidenceLink.case_id == case_id,
            CaseAmountEvidenceLink.amount_item_id == amount_id,
        )
        .order_by(CaseAmountEvidenceLink.created_at.asc(), CaseAmountEvidenceLink.id.asc())
    )
    return list((await session.execute(stmt)).scalars().all())

