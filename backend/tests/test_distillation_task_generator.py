"""Тесты генератора задач CDTP из FAV-операций."""

from __future__ import annotations

from datetime import UTC, datetime

from app.distillation.schema import Difficulty, TaskType
from app.distillation.tasks_generator import (
    event_linking_tasks,
    fact_extraction_tasks,
    teacher_requests,
)
from app.fav.schema import (
    DecisionMethod,
    EventLink,
    FactMention,
    LinkStatus,
    TextSpan,
    UniqueEvent,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _span(quote: str = "факт") -> TextSpan:
    return TextSpan(start=0, end=len(quote), quote=quote)


def _mention(
    mention_id: str = "m-1",
    *,
    quote: str = "уплата 100 руб",
    amount: float | None = 100.0,
    negation: bool = False,
    case_id: str = "case-1",
) -> FactMention:
    return FactMention(
        mention_id=mention_id,
        case_id=case_id,
        case_family_id="fam-1",
        annotation_id="ann-1",
        source_id="src-1",
        text_version_id="tv-1",
        span=_span(quote),
        fact_type="PAYMENT",
        amount=amount,
        negation=negation,
        created_at=NOW,
    )


def _event(event_id: str = "e-1") -> UniqueEvent:
    return UniqueEvent(
        event_id=event_id,
        case_id="case-1",
        case_family_id="fam-1",
        event_type="PAYMENT",
        summary="Оплата по договору",
        mention_ids=["m-1"],
        created_at=NOW,
    )


def _link(
    link_id: str = "l-1",
    *,
    mention_id: str = "m-1",
    event_id: str = "e-1",
    status: LinkStatus = LinkStatus.LINK_CONFIRMED,
) -> EventLink:
    data: dict[str, object] = {
        "link_id": link_id,
        "case_id": "case-1",
        "case_family_id": "fam-1",
        "event_id": event_id,
        "mention_id": mention_id,
        "status": status,
        "method": DecisionMethod.HUMAN,
        "created_at": NOW,
    }
    if status is LinkStatus.LINK_CONFIRMED:
        data["decided_by"] = "reviewer-1"
        data["decided_at"] = NOW
    if status is LinkStatus.LINK_PROPOSED:
        data["method"] = DecisionMethod.PROBABILISTIC
        data["score"] = 0.8
        data["policy_version"] = "v1"
    return EventLink.model_validate(data)


def test_one_mention_creates_one_fact_extraction_task() -> None:
    tasks = fact_extraction_tasks([_mention()], task_prefix="fx", now=NOW)

    assert len(tasks) == 1
    task = tasks[0]
    assert task.task_type is TaskType.FACT_EXTRACTION
    assert task.input == {"text": "уплата 100 руб", "case_id": "case-1"}


def test_amount_without_negation_is_easy() -> None:
    tasks = fact_extraction_tasks(
        [_mention(amount=500.0, negation=False)],
        task_prefix="fx",
        now=NOW,
    )

    assert tasks[0].difficulty is Difficulty.EASY


def test_negation_without_amount_is_hard() -> None:
    tasks = fact_extraction_tasks(
        [_mention(amount=None, negation=True)],
        task_prefix="fx",
        now=NOW,
    )

    assert tasks[0].difficulty is Difficulty.HARD


def test_no_amount_no_negation_is_medium() -> None:
    tasks = fact_extraction_tasks(
        [_mention(amount=None, negation=False)],
        task_prefix="fx",
        now=NOW,
    )

    assert tasks[0].difficulty is Difficulty.MEDIUM


def test_empty_mentions_returns_empty_list() -> None:
    assert fact_extraction_tasks([], task_prefix="fx", now=NOW) == []


def test_fact_extraction_task_ids_are_sequential() -> None:
    mentions = [_mention("m-1"), _mention("m-2")]
    tasks = fact_extraction_tasks(mentions, task_prefix="prefix", now=NOW)

    assert [task.task_id for task in tasks] == ["prefix-0000", "prefix-0001"]


def test_event_linking_creates_task_only_when_pair_exists() -> None:
    mentions = [_mention("m-1")]
    events = [_event("e-1")]
    links = [
        _link("l-1", mention_id="m-1", event_id="e-1"),
        _link("l-2", mention_id="m-missing", event_id="e-1"),
        _link("l-3", mention_id="m-1", event_id="e-missing"),
    ]

    tasks = event_linking_tasks(links, mentions, events, task_prefix="el", now=NOW)

    assert len(tasks) == 1
    assert tasks[0].task_type is TaskType.EVENT_LINKING
    assert tasks[0].input["mention"] == {
        "id": "m-1",
        "fact_type": "PAYMENT",
        "amount": 100.0,
        "quote": "уплата 100 руб",
    }
    assert tasks[0].input["event"] == {
        "id": "e-1",
        "event_type": "PAYMENT",
        "summary": "Оплата по договору",
    }


def test_event_linking_requires_review_is_hard() -> None:
    tasks = event_linking_tasks(
        [_link(status=LinkStatus.LINK_REQUIRES_REVIEW)],
        [_mention()],
        [_event()],
        task_prefix="el",
        now=NOW,
    )

    assert tasks[0].difficulty is Difficulty.HARD


def test_event_linking_order_is_deterministic_by_link_id() -> None:
    mentions = [_mention("m-1"), _mention("m-2")]
    events = [_event("e-1"), _event("e-2")]
    links = [
        _link("l-20", mention_id="m-2", event_id="e-2"),
        _link("l-10", mention_id="m-1", event_id="e-1"),
    ]

    tasks = event_linking_tasks(links, mentions, events, task_prefix="el", now=NOW)

    assert [task.input["mention"]["id"] for task in tasks] == ["m-1", "m-2"]
    assert [task.input["event"]["id"] for task in tasks] == ["e-1", "e-2"]


def test_teacher_requests_carry_prefix_and_instruction() -> None:
    tasks = fact_extraction_tasks([_mention("m-1"), _mention("m-2")], task_prefix="fx", now=NOW)

    requests = teacher_requests(tasks, instruction="Извлеки факты", prefix="req")

    assert [request.request_id for request in requests] == ["req-0000", "req-0001"]
    assert all(request.instruction == "Извлеки факты" for request in requests)
    assert all(request.temperature == 0.0 for request in requests)
    assert [request.task.task_id for request in requests] == ["fx-0000", "fx-0001"]
