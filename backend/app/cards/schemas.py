"""Pydantic-схемы модуля «Карточки дела».

Тип, статус и приоритет в БД — строки (переносимость SQLite/PostgreSQL и
расширяемость без миграции). Проверка допустимых значений живёт здесь,
как и во всём проекте: модель ничего не ломает, а API отвечает 422.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Перечень типов из спецификации. Новые типы добавляются здесь и в
# словарях конвейера, но не требуют изменения схемы БД.
CARD_TYPES: frozenset[str] = frozenset(
    {
        "evidence",
        "episode",
        "person",
        "norm",
        "practice",
        "argument",
        "document",
        "deadline",
        "event",
        "claim",
        "task",
        "claim_calc",
        "case",
        "fact",
        "position",
    }
)
CARD_DOMAINS: frozenset[str] = frozenset({"criminal", "civil"})
CARD_PRIORITIES: frozenset[str] = frozenset({"blocker", "normal", "low"})
CARD_STATUSES: frozenset[str] = frozenset(
    {"draft", "review", "confirmed", "rejected", "linked", "archived"}
)
CARD_ACTIONS: frozenset[str] = frozenset(
    {"confirm", "edit", "reject", "link", "flag"}
)


class CardCreate(BaseModel):
    """Создание карточки. Статус всегда `draft`, версия — 1."""

    id: str | None = Field(
        default=None,
        max_length=64,
        description="Идентификатор карточки; если не задан, генерируется системой",
    )
    case_id: str = Field(min_length=1, max_length=200)
    type: str = Field(min_length=1, max_length=40)
    domain: str = Field(min_length=1, max_length=20)
    title: str = Field(default="", max_length=500)
    priority: str = Field(default="normal", max_length=20)
    data: dict[str, Any] = Field(default_factory=dict)
    links: list[dict[str, Any]] = Field(default_factory=list)
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    needs_check: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("id", "case_id", "type", "domain", "priority")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        if value not in CARD_TYPES:
            raise ValueError(f"неизвестный тип карточки: {value}")
        return value

    @field_validator("domain")
    @classmethod
    def _known_domain(cls, value: str) -> str:
        if value not in CARD_DOMAINS:
            raise ValueError("домен должен быть criminal или civil")
        return value

    @field_validator("priority")
    @classmethod
    def _known_priority(cls, value: str) -> str:
        if value not in CARD_PRIORITIES:
            raise ValueError("приоритет должен быть blocker, normal или low")
        return value


class CardOut(BaseModel):
    """Карточка в ответе API."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    case_id: str
    type: str
    domain: str
    title: str
    status: str
    priority: str
    data: dict[str, Any]
    links: list[dict[str, Any]]
    source_refs: list[dict[str, Any]]
    needs_check: list[str]
    confidence: float | None = None
    version: int
    history: list[dict[str, Any]]
    created: datetime
    updated: datetime


class CardActionIn(BaseModel):
    """Действие адвоката над карточкой.

    `payload` необязателен для `confirm`; для `reject` обязателен `reason`,
    для `link` — `to` и `rel`, для `flag` — текст проверки.
    """

    action: Literal["confirm", "edit", "reject", "link", "flag"]
    payload: dict[str, Any] = Field(default_factory=dict)


class CardGraphOut(BaseModel):
    """Окрестность карточки: сама карточка и её соседи по рёбрам."""

    card: CardOut
    outgoing: list[CardOut] = Field(default_factory=list)
    incoming: list[CardOut] = Field(default_factory=list)
    edges: list[dict[str, str]] = Field(default_factory=list)

class CardAutobuildIn(BaseModel):
    """Запрос на автоматическое построение карточек из фактов доказательств."""

    case_id: str = Field(min_length=1, max_length=200)

    @field_validator("case_id")
    @classmethod
    def _strip_case_id(cls, value: str) -> str:
        return value.strip()

