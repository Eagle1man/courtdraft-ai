"""Генерация задач CDTP из реальных операций FAV.

Задачи рождаются из фактов, уже извлечённых системой: упоминаний фактов и
связей событий. Никакой фантазии — только то, что прошло через FAV.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from app.distillation.schema import (
    Difficulty,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
)
from app.distillation.tasks import default_registry
from app.fav.schema import EventLink, FactMention, LinkStatus, UniqueEvent


def fact_extraction_tasks(
    mentions: Sequence[FactMention],
    *,
    task_prefix: str,
    now: datetime,
) -> list[TaskRecord]:
    """Создаёт по одной задаче FACT_EXTRACTION на каждое упоминание факта."""
    registry = default_registry()
    tasks: list[TaskRecord] = []
    for index, mention in enumerate(mentions):
        task_id = f"{task_prefix}-{index:04d}"
        difficulty = _fact_extraction_difficulty(mention)
        task = registry.build_task(
            TaskType.FACT_EXTRACTION,
            task_id=task_id,
            created_at=now,
            input={"text": mention.span.quote, "case_id": mention.case_id},
            difficulty=difficulty,
            source_mode=SourceMode.SYNTHETIC,
        )
        tasks.append(task)
    return tasks


def _fact_extraction_difficulty(mention: FactMention) -> Difficulty:
    has_amount = mention.amount is not None
    has_negation = mention.negation
    if has_negation and not has_amount:
        return Difficulty.HARD
    if not has_amount or has_negation:
        return Difficulty.MEDIUM
    return Difficulty.EASY


def event_linking_tasks(
    links: Sequence[EventLink],
    mentions: Sequence[FactMention],
    events: Sequence[UniqueEvent],
    *,
    task_prefix: str,
    now: datetime,
) -> list[TaskRecord]:
    """Создаёт по одной задаче EVENT_LINKING на каждую связь с полной парой.

    Связи без соответствующего упоминания или события пропускаются.
    Порядок задач детерминирован по link_id.
    """
    registry = default_registry()
    mentions_by_id = {mention.mention_id: mention for mention in mentions}
    events_by_id = {event.event_id: event for event in events}

    ordered_links = sorted(links, key=lambda link: link.link_id)
    tasks: list[TaskRecord] = []
    task_index = 0
    for link in ordered_links:
        mention = mentions_by_id.get(link.mention_id)
        event = events_by_id.get(link.event_id)
        if mention is None or event is None:
            continue

        task_id = f"{task_prefix}-{task_index:04d}"
        task_index += 1
        difficulty = _event_linking_difficulty(link.status)
        task = registry.build_task(
            TaskType.EVENT_LINKING,
            task_id=task_id,
            created_at=now,
            input={
                "mention_a": mention.mention_id,
                "mention_b": event.event_id,
                "mention": {
                    "id": mention.mention_id,
                    "fact_type": mention.fact_type,
                    "amount": mention.amount,
                    "quote": mention.span.quote,
                },
                "event": {
                    "id": event.event_id,
                    "event_type": event.event_type,
                    "summary": event.summary,
                },
            },
            difficulty=difficulty,
            source_mode=SourceMode.SYNTHETIC,
        )
        tasks.append(task)
    return tasks


def _event_linking_difficulty(status: LinkStatus) -> Difficulty:
    if status in {LinkStatus.LINK_REQUIRES_REVIEW, LinkStatus.LINK_UNRESOLVED}:
        return Difficulty.HARD
    return Difficulty.MEDIUM


def teacher_requests(
    tasks: Sequence[TaskRecord],
    *,
    instruction: str,
    prefix: str,
) -> list[TeacherRequest]:
    """Упаковывает задачи в запросы учителю с общей инструкцией."""
    requests: list[TeacherRequest] = []
    for index, task in enumerate(tasks):
        requests.append(
            TeacherRequest(
                request_id=f"{prefix}-{index:04d}",
                task=task,
                instruction=instruction,
                temperature=0.0,
            )
        )
    return requests
