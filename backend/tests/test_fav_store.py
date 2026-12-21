"""Тесты append-only хранилища FAV.

Хранилище — тонкий слой поверх контрактов: оно не меняет смысл данных,
только сохраняет и читает их без потерь и без перезаписи.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.fav.schema import (
    DecisionMethod,
    EventLink,
    FactMention,
    LinkStatus,
    ReviewAction,
    ReviewEvent,
    TargetKind,
    TextSpan,
    UniqueEvent,
)
from app.fav.store import FavStore

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
TEXT = "01.02.2020 поставлен товар на сумму 1 234 000 руб."


def _span() -> TextSpan:
    return TextSpan(start=0, end=10, quote=TEXT[0:10])


def _mention(mention_id: str = "m-1") -> FactMention:
    return FactMention(
        mention_id=mention_id,
        case_id="c-1",
        case_family_id="fam-1",
        annotation_id="a-1",
        source_id="s-1",
        text_version_id="tv-1",
        span=_span(),
        fact_type="DELIVERY",
        created_at=NOW,
    )


def _event(event_id: str = "e-1", mention_ids: list[str] | None = None) -> UniqueEvent:
    return UniqueEvent(
        event_id=event_id,
        case_id="c-1",
        case_family_id="fam-1",
        event_type="DELIVERY",
        mention_ids=mention_ids or ["m-1"],
        created_at=NOW,
    )


def _link(link_id: str = "l-1", mention_id: str = "m-1") -> EventLink:
    return EventLink(
        link_id=link_id,
        case_id="c-1",
        case_family_id="fam-1",
        event_id="e-1",
        mention_id=mention_id,
        status=LinkStatus.LINK_PROPOSED,
        method=DecisionMethod.PROBABILISTIC,
        score=0.8,
        policy_version="EIR-COST-1.0",
        created_at=NOW,
    )


def _review(review_id: str = "r-1") -> ReviewEvent:
    return ReviewEvent(
        review_id=review_id,
        case_id="c-1",
        target_kind=TargetKind.LINK,
        target_id="l-1",
        action=ReviewAction.CONFIRM,
        actor="judge",
        created_at=NOW,
    )


def test_round_trip_preserves_fields(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    mention = _mention()
    event = _event()
    link = _link()
    review = _review()

    store.append_mention(mention)
    store.append_event(event)
    store.append_link(link)
    store.append_review(review)

    assert store.mentions() == [mention]
    assert store.events() == [event]
    assert store.links() == [link]
    assert store.reviews() == [review]


def test_order_is_preserved(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    first = _mention("m-1")
    second = _mention("m-2")
    third = _mention("m-3")

    store.append_mention(first)
    store.append_mention(second)
    store.append_mention(third)

    assert [m.mention_id for m in store.mentions()] == ["m-1", "m-2", "m-3"]


def test_empty_directory_returns_empty_lists(tmp_path: Path) -> None:
    store = FavStore(tmp_path / "missing")
    assert store.mentions() == []
    assert store.events() == []
    assert store.links() == []
    assert store.reviews() == []


def test_broken_json_line_reports_line_number(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    store.append_mention(_mention("m-1"))
    path = tmp_path / "mentions.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{broken json\n")
        handle.write(json.dumps(_mention("m-3").model_dump(mode="json"), ensure_ascii=False))
        handle.write("\n")

    with pytest.raises(ValueError, match=r"строке 2"):
        store.mentions()


def test_invalid_object_on_read_raises_value_error(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    bad_link = _link().model_dump(mode="json")
    bad_link["status"] = "LINK_PROPOSED"
    bad_link["score"] = None
    path = tmp_path / "links.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bad_link, ensure_ascii=False) + "\n", encoding="utf-8")

    with pytest.raises(ValueError):
        store.links()


def test_append_does_not_overwrite_existing_lines(tmp_path: Path) -> None:
    store = FavStore(tmp_path)
    store.append_mention(_mention("m-1"))
    path = tmp_path / "mentions.jsonl"
    size_before = path.stat().st_size

    store.append_mention(_mention("m-2"))

    size_after = path.stat().st_size
    assert size_after > size_before
    assert [m.mention_id for m in store.mentions()] == ["m-1", "m-2"]


def test_two_store_instances_share_same_directory(tmp_path: Path) -> None:
    writer = FavStore(tmp_path)
    reader = FavStore(tmp_path)

    writer.append_review(_review("r-1"))
    writer.append_review(_review("r-2"))

    assert [r.review_id for r in reader.reviews()] == ["r-1", "r-2"]
