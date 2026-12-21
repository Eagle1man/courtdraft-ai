"""Карточки ручной проверки и применение действий ревьюера.

Человек не редактирует JSON вручную: каждое действие фиксируется как
ReviewEvent в append-only хранилище, чтобы решение можно было восстановить.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.fav.schema import EventLink, LinkStatus, ReviewAction, ReviewEvent, TargetKind
from app.fav.store import FavStore

# Порядок важности: чем раньше статус, тем сильнее он требует внимания человека.
_STATUS_PRIORITY: dict[LinkStatus, int] = {
    LinkStatus.LINK_CONFLICT: 0,
    LinkStatus.LINK_REQUIRES_REVIEW: 1,
    LinkStatus.LINK_UNRESOLVED: 2,
    LinkStatus.LINK_PROPOSED: 3,
    LinkStatus.LINK_SEPARATE: 4,
    LinkStatus.LINK_CONFIRMED: 5,
}


class ReviewCard(BaseModel):
    """Карточка кластера для ручной проверки."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cluster_id: str
    case_id: str
    mentions: list[str]
    status: LinkStatus
    score: float | None
    reason: str = ""


def _status_rank(status: LinkStatus) -> int:
    return _STATUS_PRIORITY.get(status, len(_STATUS_PRIORITY))


def build_cards(links: list[EventLink]) -> list[ReviewCard]:
    """Собрать по одной карточке на event_id из списка связей."""
    if not links:
        return []

    grouped: dict[str, list[EventLink]] = {}
    order: list[str] = []
    for link in links:
        if link.event_id not in grouped:
            grouped[link.event_id] = []
            order.append(link.event_id)
        grouped[link.event_id].append(link)

    cards: list[ReviewCard] = []
    for event_id in order:
        event_links = grouped[event_id]
        # Самый «требующий внимания» статус по заданному приоритету.
        representative = min(event_links, key=lambda item: _status_rank(item.status))
        winning_status = representative.status
        winning_scores = [
            item.score
            for item in event_links
            if item.status == winning_status and item.score is not None
        ]
        score = max(winning_scores) if winning_scores else None
        mentions = list(dict.fromkeys(item.mention_id for item in event_links))
        reason = representative.rationale
        cards.append(
            ReviewCard(
                cluster_id=event_id,
                case_id=representative.case_id,
                mentions=mentions,
                status=winning_status,
                score=score,
                reason=reason,
            )
        )
    return cards


def apply_review(
    card: ReviewCard,
    action: ReviewAction,
    *,
    actor: str,
    reason: str,
    store: FavStore,
    now: datetime,
) -> ReviewEvent:
    """Зафиксировать действие ревьюера как ReviewEvent в хранилище."""
    review_id = f"{card.cluster_id}:{action}:{len(store.reviews())}"
    event = ReviewEvent(
        review_id=review_id,
        case_id=card.case_id,
        target_kind=TargetKind.CLUSTER,
        target_id=card.cluster_id,
        action=action,
        actor=actor,
        reason=reason,
        payload={
            "cluster_id": card.cluster_id,
            "mentions": ",".join(card.mentions),
        },
        created_at=now,
    )
    store.append_review(event)
    return event


def blind_mask(cards: list[ReviewCard]) -> list[ReviewCard]:
    """Скрыть статус и score, чтобы не подсказывать ревьюеру гипотезу модели."""
    return [
        card.model_copy(update={"status": LinkStatus.LINK_UNRESOLVED, "score": None})
        for card in cards
    ]
