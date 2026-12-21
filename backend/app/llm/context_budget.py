from __future__ import annotations

from collections.abc import Callable
from math import ceil
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContextBudget(BaseModel):
    """Бюджет контекста для одного вызова LLM.

    Определяет, сколько токенов можно отдать под входной контекст после
    резервирования места под ответ модели и страхового запаса.
    """

    model_config = ConfigDict(frozen=True)

    context_window: int = Field(gt=0, description="Размер контекстного окна модели в токенах.")
    reserved_output_tokens: int = Field(
        gt=0,
        description="Токены, зарезервированные под ответ модели.",
    )
    safety_margin: int = Field(
        gt=0,
        description="Страховой запас на служебные токены и погрешность оценки.",
    )

    @model_validator(mode="after")
    def _validate_available(self) -> ContextBudget:
        available = self.available_input_tokens
        if available < 0:
            msg = (
                "Недопустимый бюджет контекста: доступный объём входа отрицательный "
                f"({available}). Проверьте параметры: context_window={self.context_window}, "
                f"reserved_output_tokens={self.reserved_output_tokens}, "
                f"safety_margin={self.safety_margin}."
            )
            raise ValueError(msg)
        return self

    @property
    def available_input_tokens(self) -> int:
        """Количество токенов, доступных под входной контекст."""
        return self.context_window - self.reserved_output_tokens - self.safety_margin


def build_budget(
    context_window: int,
    reserved_output: int,
    safety_margin: int = 512,
) -> ContextBudget:
    """Удобная обёртка для создания :class:`ContextBudget`.

    Args:
        context_window: Размер контекстного окна модели в токенах.
        reserved_output: Токены, зарезервированные под ответ модели.
        safety_margin: Страховой запас (по умолчанию 512 токенов).

    Returns:
        Проверенный объект бюджета контекста.
    """
    return ContextBudget(
        context_window=context_window,
        reserved_output_tokens=reserved_output,
        safety_margin=safety_margin,
    )


def estimate_tokens(text: str, tokenizer: Callable[[str], int] | None = None) -> int:
    """Оценить количество токенов в тексте.

    Если передан ``tokenizer``, используется он (результат приводится к ``int``).
    Иначе применяется консервативная символьная оценка ``max(1, ceil(len(text) / 3))``.

    Для русского текста это именно оценка, а не точный подсчёт: в среднем один
    токен приходится меньше чем на 4 символа, поэтому деление на 3 даёт запас
    в сторону переоценки, а не недооценки.

    Args:
        text: Исходный текст.
        tokenizer: Необязательная функция подсчёта токенов.

    Returns:
        Оценочное (или точное, если передан tokenizer) число токенов.
    """
    if tokenizer is not None:
        return int(tokenizer(text))
    return max(1, ceil(len(text) / 3))


class ContextFragment(BaseModel):
    """Фрагмент контекста, претендующий на место в бюджете."""

    model_config = ConfigDict(frozen=True)

    fragment_id: str = Field(min_length=1, description="Устойчивый идентификатор фрагмента.")
    text: str = Field(description="Текст фрагмента.")
    source: str = Field(min_length=1, description="Источник фрагмента (документ/секция/система).")
    required: bool = Field(
        default=False,
        description="Обязательный фрагмент: нельзя исключить молча.",
    )
    priority: int = Field(default=0, description="Приоритет включения (больше — важнее).")


class ContextSelection(BaseModel):
    """Результат отбора фрагментов под бюджет контекста."""

    model_config = ConfigDict(frozen=True)

    included: list[str] = Field(description="Идентификаторы включённых фрагментов.")
    excluded: list[dict[str, Any]] = Field(
        description="Исключённые фрагменты с причиной и числом токенов.",
    )
    used_tokens: int = Field(ge=0, description="Сколько токенов заняли включённые фрагменты.")
    available_tokens: int = Field(ge=0, description="Доступный бюджет входа в токенах.")
    truncated: bool = Field(description="Были ли исключены фрагменты.")
    complete: bool = Field(description="Полностью ли уместился контекст без исключений.")


def _token_cost(
    fragment: ContextFragment,
    tokenizer: Callable[[str], int] | None,
) -> int:
    """Посчитать стоимость фрагмента в токенах."""
    return estimate_tokens(fragment.text, tokenizer=tokenizer)


def select_fragments(
    fragments: list[ContextFragment],
    budget: ContextBudget,
    tokenizer: Callable[[str], int] | None = None,
) -> ContextSelection:
    """Отобрать фрагменты контекста, укладываясь в бюджет.

    Алгоритм детерминированный и не выполняет молчаливого усечения:
    1. Сначала включаются обязательные (``required=True``) фрагменты в исходном порядке.
       Если обязательные фрагменты не помещаются, выбрасывается ``ValueError``.
    2. Затем включаются необязательные фрагменты по убыванию ``priority``
       (при равенстве — в исходном порядке), пока хватает токенов.
    3. Каждый невключённый фрагмент попадает в ``excluded`` с причиной и числом токенов.

    Args:
        fragments: Список фрагментов в исходном порядке.
        budget: Бюджет контекста.
        tokenizer: Необязательная функция подсчёта токенов.

    Returns:
        Результат отбора с прозрачным списком включённых и исключённых фрагментов.

    Raises:
        ValueError: Если обязательные фрагменты не помещаются в доступный бюджет.
    """
    available = budget.available_input_tokens
    costs = [_token_cost(fragment, tokenizer) for fragment in fragments]

    required_total = sum(
        cost
        for fragment, cost in zip(fragments, costs, strict=True)
        if fragment.required
    )
    if required_total > available:
        required_ids = [fragment.fragment_id for fragment in fragments if fragment.required]
        msg = (
            "Обязательные фрагменты не помещаются в бюджет контекста: "
            f"требуется {required_total} токенов, доступно {available}. "
            f"Обязательные fragment_id: {required_ids}"
        )
        raise ValueError(msg)

    included: list[str] = []
    excluded: list[dict[str, Any]] = []
    used_tokens = 0
    included_flags = [False] * len(fragments)

    # Шаг 1: обязательные фрагменты в исходном порядке.
    for index, (fragment, cost) in enumerate(zip(fragments, costs, strict=True)):
        if not fragment.required:
            continue
        included.append(fragment.fragment_id)
        included_flags[index] = True
        used_tokens += cost

    # Шаг 2: необязательные по priority desc, затем по исходному порядку.
    optional_indexes = [index for index, fragment in enumerate(fragments) if not fragment.required]
    optional_indexes.sort(key=lambda index: (-fragments[index].priority, index))

    for index in optional_indexes:
        fragment = fragments[index]
        cost = costs[index]
        if used_tokens + cost <= available:
            included.append(fragment.fragment_id)
            included_flags[index] = True
            used_tokens += cost
        else:
            excluded.append(
                {
                    "fragment_id": fragment.fragment_id,
                    "reason": "не хватает бюджета",
                    "tokens": cost,
                }
            )

    # Для детерминизма отчёта исключённые необязательные оставляем в порядке отбора,
    # а обязательные в excluded не попадают никогда (они либо включены, либо ошибка выше).
    truncated = bool(excluded)
    return ContextSelection(
        included=included,
        excluded=excluded,
        used_tokens=used_tokens,
        available_tokens=available,
        truncated=truncated,
        complete=not excluded,
    )


