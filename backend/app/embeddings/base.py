"""Интерфейс провайдера эмбеддингов (п.5, п.53).

Требование ТЗ: система обязана стартовать и работать при отсутствии
embedding-модели, сообщая о degraded-режиме. Поэтому провайдер умеет
отвечать недоступностью, не бросая исключений на старте.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field


class EmbeddingStatus(StrEnum):
    """Состояние провайдера эмбеддингов."""

    READY = "ready"
    UNAVAILABLE = "unavailable"
    MOCK = "mock"


class Embedding(BaseModel):
    """Вектор вместе с provenance (п.12).

    Хранить источник обязательно: без него нельзя показать
    «источник утверждения» в интерфейсе.
    """

    vector: list[float]
    chunk_id: str
    document_id: str
    filename: str = ""
    document_type: str = ""
    page: int | None = None
    paragraph: int | None = None
    character_start: int | None = None
    character_end: int | None = None
    text: str = ""
    score: float | None = Field(default=None, description="Релевантность после поиска")
    # Метаданные для фильтрации (п.16, п.25). Без них фильтры `court`,
    # `category` и редакции нормы молча не срабатывают: Qdrant не находит
    # поле в payload и возвращает пустоту, не сообщая об ошибке.
    court: str | None = None
    category: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    #: Дополнительные поля payload. Отдельный словарь, а не десяток полей:
    #: набор метаданных зависит от корпуса (практика: инстанция, регион,
    #: исход, official, kind). Канонические поля при записи имеют приоритет.
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Протокол эмбеддингов.

    Реализации: MockEmbeddingProvider, LocalEmbeddingProvider.
    """

    name: str

    @property
    def status(self) -> EmbeddingStatus:
        """Текущее состояние (для /api/health и UI)."""
        ...

    @property
    def dimension(self) -> int:
        """Размерность вектора."""
        ...

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Построить векторы для пачки текстов."""
        ...

    async def health(self) -> bool:
        """Готов ли провайдер к работе."""
        ...
