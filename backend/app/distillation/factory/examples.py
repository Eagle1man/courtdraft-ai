"""Преобразование ответов учителя в обучающие примеры.

Этот шаг связывает teacher-слой и Data Factory: без него ответ учителя
остаётся «сырым» результатом, который нельзя валидировать и положить в датасет.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from app.distillation.schema import (
    ExampleStatus,
    TeacherRequest,
    TeacherResponse,
    TrainingExample,
)
from app.fav.schema import TextSpan


class ExampleBuildError(ValueError):
    """Ответ учителя нельзя превратить в обучающий пример."""


def example_from_response(
    request: TeacherRequest,
    response: TeacherResponse,
    *,
    example_id: str,
    grounding: TextSpan | None = None,
    now: datetime,
) -> TrainingExample:
    """Собрать ``TrainingExample`` из пары запрос/ответ.

    Пример создаётся со статусом ``TEACHER_DONE``: одобрение возможно только
    после детерминированной валидации в Data Factory.
    """
    if not example_id:
        msg = "example_id не должен быть пустым"
        raise ValueError(msg)

    if response.error is not None:
        raise ExampleBuildError(response.error)

    if response.parsed is None:
        raise ExampleBuildError("ответ не разобран как JSON")

    task = request.task
    return TrainingExample(
        example_id=example_id,
        task_id=task.task_id,
        task_type=task.task_type,
        source_mode=task.source_mode,
        input=task.input,
        output=response.parsed,
        teacher_provider=response.provider,
        teacher_model=response.model,
        grounding=grounding,
        validators_passed=[],
        status=ExampleStatus.TEACHER_DONE,
        created_at=now,
    )


def examples_from_batch(
    requests: Sequence[TeacherRequest],
    responses: Sequence[TeacherResponse],
    *,
    id_prefix: str,
    now: datetime,
) -> tuple[list[TrainingExample], list[str]]:
    """Преобразовать пакет ответов, не теряя годные примеры из-за битых.

    Возвращает ``(examples, errors)``. Ошибки имеют формат ``"index: причина"``,
    порядок обоих списков соответствует порядку входа.
    """
    if len(requests) != len(responses):
        msg = (
            f"длины requests ({len(requests)}) и responses ({len(responses)}) "
            "должны совпадать"
        )
        raise ValueError(msg)

    examples: list[TrainingExample] = []
    errors: list[str] = []
    for index, (request, response) in enumerate(zip(requests, responses, strict=True)):
        example_id = f"{id_prefix}-{index:04d}"
        try:
            examples.append(
                example_from_response(
                    request,
                    response,
                    example_id=example_id,
                    now=now,
                )
            )
        except ValueError as exc:
            errors.append(f"{index}: {exc}")

    return examples, errors
