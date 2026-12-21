"""Контракт провайдера-учителя.

Агенты и конвейер дистилляции зависят от этого протокола, а не от конкретной
LLM или API-клиента. Реализация может быть детерминированной заглушкой
или сетевым провайдером — вызывающий код об этом не знает.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.distillation.schema import TeacherRequest, TeacherResponse


class TeacherError(RuntimeError):
    """Ошибка генерации учителя: некорректный запрос или отказ провайдера."""


@runtime_checkable
class TeacherProvider(Protocol):
    """Минимальный интерфейс учителя для конвейера CDTP."""

    name: str

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        """Сгенерировать ответ учителя на запрос дистилляции."""
        ...

    async def health(self) -> bool:
        """Проверить готовность провайдера отвечать на запросы."""
        ...
