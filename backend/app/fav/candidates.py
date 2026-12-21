"""Отбор кандидатных пар «упоминание — событие» для вероятностной линковки.

Детерминированная линковка покрывает только точные совпадения. Здесь мы
собираем пары, которые «похожи, но не точно»: одинаковый тип, близкая сумма
и/или дата. Это не решение о склейке — только гипотеза. Каждая пара
превращается в EventLink со статусом LINK_PROPOSED и может влиять на вывод
только после подтверждения человеком.

Отбор намеренно блочный: без фильтра по типу и окнам по сумме/дате число пар
растёт как произведение размеров, а большинство из них бессмысленно.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.fav.approval import PolicyApproval
from app.fav.eir import propose_link
from app.fav.schema import DateKind, EventLink, FactMention, UniqueEvent


class CandidatePair(BaseModel):
    """Кандидатная пара для вероятностной проверки."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mention_id: str
    event_id: str
    score: float = Field(ge=0.0, le=1.0)
    reason: str


def _event_date_value(dates: Sequence[object]) -> date | None:
    """Дата события из набора дат; если не размечена как EVENT_DATE, берём None.

    Используем EVENT_DATE, потому что именно она описывает факт, а не дату
    документа или заседания: иначе пара сравнивалась бы по служебным датам.
    """
    for item in dates:
        kind = getattr(item, "kind", None)
        value = getattr(item, "value", None)
        if kind is DateKind.EVENT_DATE and isinstance(value, date):
            return value
    return None


def _amount_sim(left: float | None, right: float | None) -> float:
    if left is None or right is None:
        return 1.0
    denom = max(abs(left), abs(right), 1.0)
    return 1.0 - min(1.0, abs(left - right) / denom)


def _date_sim(
    left: date | None, right: date | None, date_window_days: int
) -> tuple[float, int | None]:
    if left is None or right is None:
        return 1.0, None
    delta_days = abs((left - right).days)
    window = max(date_window_days, 1)
    return 1.0 - min(1.0, delta_days / window), delta_days


def _participants_jaccard(left: Sequence[str], right: Sequence[str]) -> float:
    left_set = {item.strip().lower() for item in left if item.strip()}
    right_set = {item.strip().lower() for item in right if item.strip()}
    union = left_set | right_set
    if not union:
        return 0.0
    return len(left_set & right_set) / len(union)


def _amounts_within_tolerance(
    left: float | None, right: float | None, amount_tolerance: float
) -> bool:
    if left is None or right is None:
        return True
    denom = max(abs(left), abs(right), 1.0)
    return abs(left - right) / denom <= amount_tolerance


def _dates_within_window(
    left: date | None, right: date | None, date_window_days: int
) -> bool:
    if left is None or right is None:
        return True
    return abs((left - right).days) <= date_window_days


def candidate_pairs(
    mentions: Sequence[FactMention],
    events: Sequence[UniqueEvent],
    *,
    max_pairs: int = 200,
    amount_tolerance: float = 0.01,
    date_window_days: int = 7,
) -> list[CandidatePair]:
    """Построить отсортированный список кандидатных пар.

    Пара допускается только при одинаковом типе. Сумма и дата фильтруют пару,
    когда оба значения известны; неизвестное значение не блокирует, потому что
    отсутствие данных — не противоречие.
    """
    if not mentions or not events or max_pairs <= 0:
        return []

    pairs: list[CandidatePair] = []
    for mention in mentions:
        mention_date = _event_date_value(mention.dates)
        for event in events:
            if mention.fact_type != event.event_type:
                continue
            if not _amounts_within_tolerance(
                mention.amount, event.amount, amount_tolerance
            ):
                continue
            event_date = _event_date_value(event.dates)
            if not _dates_within_window(mention_date, event_date, date_window_days):
                continue

            amount_sim = _amount_sim(mention.amount, event.amount)
            date_sim, delta_days = _date_sim(mention_date, event_date, date_window_days)
            participants_sim = _participants_jaccard(
                mention.participants, event.participants
            )
            score = 0.5 * amount_sim + 0.3 * date_sim + 0.2 * participants_sim
            score = min(1.0, max(0.0, score))

            reason_parts = [f"type={mention.fact_type}"]
            if mention.amount is not None and event.amount is not None:
                reason_parts.append(f"amount_sim={amount_sim:.3f}")
            else:
                reason_parts.append("amount=unknown")
            if delta_days is not None:
                reason_parts.append(f"date_delta_days={delta_days}")
            else:
                reason_parts.append("date=unknown")
            reason_parts.append(f"participants_jaccard={participants_sim:.3f}")

            pairs.append(
                CandidatePair(
                    mention_id=mention.mention_id,
                    event_id=event.event_id,
                    score=score,
                    reason="; ".join(reason_parts),
                )
            )

    pairs.sort(key=lambda item: (-item.score, item.mention_id, item.event_id))
    return pairs[:max_pairs]


def propose_links(
    pairs: Sequence[CandidatePair],
    mentions: Sequence[FactMention],
    events: Sequence[UniqueEvent],
    *,
    now: datetime,
    approval: PolicyApproval | None,
) -> list[EventLink]:
    """Превратить кандидатные пары в вероятностные гипотезы.

    Для каждой пары вызывается ``propose_link`` из EIR: он проверяет наличие
    утверждённой политики и создаёт LINK_PROPOSED, который не влияет на вывод.
    Пары, ссылающиеся на неизвестные mention/event, пропускаются, чтобы один
    устаревший кандидат не ломал весь батч.
    """
    mentions_by_id = {mention.mention_id: mention for mention in mentions}
    events_by_id = {event.event_id: event for event in events}

    links: list[EventLink] = []
    for pair in pairs:
        mention = mentions_by_id.get(pair.mention_id)
        event = events_by_id.get(pair.event_id)
        if mention is None or event is None:
            continue
        links.append(
            propose_link(
                mention,
                event,
                score=pair.score,
                now=now,
                approval=approval,
            )
        )
    return links
