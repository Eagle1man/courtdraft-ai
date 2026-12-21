"""Схемы ответа аналитики практики по суду/судье.

Отчёт — опора для наблюдений, а не готовое решение. Поля
`outcomes` и `appeal` заполняются только из размеченных актов; счётчик
`*_reported` показывает, сколько актов вообще сообщило соответствующее
поле, чтобы пустота не выглядела как «всё проиграно по нулям».
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class JudgePracticeRequest(BaseModel):
    """POST /api/practice/judge — тело запроса аналитики по суду/судье.

    ФИО судьи передаётся в JSON-теле, а не в query-строке, чтобы оно не
    попадало в access-логи прокси/сервера. Поля и валидация совпадают с
    GET-вариантом.
    """

    court: str = Field(min_length=1, max_length=300)
    judge: str = Field(default="", max_length=300)
    article: str = Field(default="", max_length=100)
    year_from: int | None = Field(default=None, ge=1900, le=2100)
    year_to: int | None = Field(default=None, ge=1900, le=2100)


class MotivationOut(BaseModel):
    """Повторяющаяся формулировка из размеченных актов."""

    text: str
    count: int


class PracticeItemOut(BaseModel):
    """Короткая карта: реквизиты и вывод из фрагмента."""

    chunk_id: str
    document_id: str
    case_ref: str
    court: str
    judge: str
    composition: str
    instance: str
    region: str
    year: int | None = None
    decision_date: str | None = None
    outcome: str
    appeal: str
    summary: str
    quote: str
    official: bool
    official_marked: bool
    kind: str
    source: str


class OutcomeCountsOut(BaseModel):
    """Исходы, размеченные в payload."""

    satisfied: int = 0
    denied: int = 0
    partial: int = 0
    other: int = 0


class AppealCountsOut(BaseModel):
    """Результаты обжалования, размеченные в payload."""

    upheld: int = 0
    overturned: int = 0
    other: int = 0


class JudgePracticeResponse(BaseModel):
    """Ответ аналитики по суду/судье и статье."""

    court: str
    judge: str
    #: false, если судья не найден явно или не указан в данных.
    judge_matched: bool
    article: str
    year_from: int | None = None
    year_to: int | None = None
    total: int = Field(description="Сколько актов попало в выборку показателя")
    outcomes: OutcomeCountsOut
    outcome_reported: int = Field(
        default=0, description="Сколько актов имело поле outcome"
    )
    appeal: AppealCountsOut
    appeal_reported: int = Field(
        default=0, description="Сколько актов имело результат обжалования"
    )
    motivations: list[MotivationOut] = Field(default_factory=list)
    items: list[PracticeItemOut] = Field(default_factory=list)
    disclaimer: str
    #: Машинная причина пустого результата; "" — нормальный ответ.
    empty_reason: str = ""
    notes: list[str] = Field(default_factory=list)
