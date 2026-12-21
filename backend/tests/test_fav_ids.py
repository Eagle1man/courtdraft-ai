"""Тесты детерминированных идентификаторов FAV."""

from __future__ import annotations

from app.fav.ids import event_id, link_id, mention_id, review_id


def test_mention_id_is_stable_across_calls() -> None:
    first = mention_id("fam-1", "src-1", 10, 20, "DELIVERY")
    second = mention_id("fam-1", "src-1", 10, 20, "DELIVERY")
    assert first == second


def test_mention_id_changes_when_start_changes() -> None:
    base = mention_id("fam-1", "src-1", 10, 20, "DELIVERY")
    shifted = mention_id("fam-1", "src-1", 11, 20, "DELIVERY")
    assert base != shifted


def test_mention_id_separator_prevents_field_concatenation() -> None:
    # ("ab", "c") и ("a", "bc") не должны склеиваться в один ключ.
    left = mention_id("ab", "c", 1, 2, "T")
    right = mention_id("a", "bc", 1, 2, "T")
    assert left != right


def test_event_id_is_independent_of_mention_order() -> None:
    mentions = ["m-1", "m-2", "m-3"]
    assert event_id("fam-1", mentions) == event_id("fam-1", list(reversed(mentions)))


def test_event_id_changes_when_mention_added() -> None:
    base = event_id("fam-1", ["m-1", "m-2"])
    extended = event_id("fam-1", ["m-1", "m-2", "m-3"])
    assert base != extended


def test_link_id_changes_when_mention_changes() -> None:
    base = link_id("e-1", "m-1")
    other = link_id("e-1", "m-2")
    assert base != other


def test_review_id_is_stable_and_changes_with_action() -> None:
    first = review_id("case-1", "target-1", "CONFIRM")
    second = review_id("case-1", "target-1", "CONFIRM")
    changed = review_id("case-1", "target-1", "REJECT")
    assert first == second
    assert first != changed
