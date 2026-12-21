"""Тесты ручной проверки FAV: карточки, ревью-события, слепая маскировка."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.fav.review import ReviewCard, apply_review, blind_mask, build_cards
from app.fav.schema import DecisionMethod, EventLink, LinkStatus, ReviewAction
from app.fav.store import FavStore

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _link(
    *,
    link_id: str = "l-1",
    event_id: str = "e-1",
    mention_id: str = "m-1",
    status: LinkStatus = LinkStatus.LINK_PROPOSED,
    score: float | None = 0.8,
    case_id: str = "c-1",
) -> EventLink:
    return EventLink(
        link_id=link_id,
        case_id=case_id,
        case_family_id="fam-1",
        event_id=event_id,
        mention_id=mention_id,
        status=status,
        method=DecisionMethod.PROBABILISTIC,
        score=score,
        policy_version="EIR-COST-1.0",
        rationale="test",
        created_at=NOW,
    )


def _card() -> ReviewCard:
    return ReviewCard(
        cluster_id="e-1",
        case_id="c-1",
        mentions=["m-1", "m-2"],
        status=LinkStatus.LINK_PROPOSED,
        score=0.8,
        reason="test",
    )


def test_build_cards_groups_mentions_by_event_id() -> None:
    links = [
        _link(link_id="l-1", event_id="e-1", mention_id="m-1"),
        _link(link_id="l-2", event_id="e-1", mention_id="m-2"),
        _link(link_id="l-3", event_id="e-2", mention_id="m-3"),
    ]

    cards = build_cards(links)

    assert len(cards) == 2
    by_cluster = {card.cluster_id: card for card in cards}
    assert by_cluster["e-1"].mentions == ["m-1", "m-2"]
    assert by_cluster["e-2"].mentions == ["m-3"]


def test_build_cards_priority_conflict_over_proposed() -> None:
    links = [
        _link(link_id="l-1", event_id="e-1", mention_id="m-1", status=LinkStatus.LINK_PROPOSED, score=0.9),
        _link(
            link_id="l-2",
            event_id="e-1",
            mention_id="m-2",
            status=LinkStatus.LINK_CONFLICT,
            score=None,
        ),
    ]

    cards = build_cards(links)

    assert len(cards) == 1
    assert cards[0].status is LinkStatus.LINK_CONFLICT


def test_apply_review_creates_event_readable_from_store(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    card = _card()

    event = apply_review(
        card,
        ReviewAction.CONFIRM,
        actor="judge",
        reason="ok",
        store=store,
        now=NOW,
    )

    assert store.reviews() == [event]
    assert event.action is ReviewAction.CONFIRM
    assert event.actor == "judge"


def test_apply_review_id_is_deterministic_for_same_state(tmp_path: Path) -> None:
    card = _card()
    store_a = FavStore(tmp_path / "a")
    store_b = FavStore(tmp_path / "b")

    event_a = apply_review(
        card, ReviewAction.REJECT, actor="judge", reason="r", store=store_a, now=NOW
    )
    event_b = apply_review(
        card, ReviewAction.REJECT, actor="judge", reason="r", store=store_b, now=NOW
    )

    assert event_a.review_id == event_b.review_id == "e-1:REJECT:0"


def test_apply_review_payload_contains_cluster_id(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    card = _card()

    event = apply_review(
        card,
        ReviewAction.SPLIT,
        actor="judge",
        reason="split",
        store=store,
        now=NOW,
    )

    assert event.payload["cluster_id"] == "e-1"
    assert event.payload["mentions"] == "m-1,m-2"


def test_blind_mask_removes_status_and_score() -> None:
    cards = [
        ReviewCard(
            cluster_id="e-1",
            case_id="c-1",
            mentions=["m-1"],
            status=LinkStatus.LINK_CONFLICT,
            score=0.99,
            reason="r",
        )
    ]

    masked = blind_mask(cards)

    assert masked[0].status is LinkStatus.LINK_UNRESOLVED
    assert masked[0].score is None
    # Остальные поля не теряются.
    assert masked[0].cluster_id == "e-1"
    assert masked[0].mentions == ["m-1"]
    assert masked[0].reason == "r"


def test_build_cards_empty_links_returns_empty_list() -> None:
    assert build_cards([]) == []


def test_apply_review_does_not_change_original_links(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    links = [
        _link(link_id="l-1", event_id="e-1", mention_id="m-1"),
        _link(link_id="l-2", event_id="e-1", mention_id="m-2"),
    ]
    snapshot = [link.model_dump(mode="json") for link in links]
    card = build_cards(links)[0]

    apply_review(card, ReviewAction.CONFIRM, actor="judge", reason="ok", store=store, now=NOW)

    assert [link.model_dump(mode="json") for link in links] == snapshot
