"""Модели дерева документа и результата поиска."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Document:
    """Документ для индексации: текст уже обезличен и передан человеком."""

    document_id: str
    name: str
    text: str


@dataclass(frozen=True, slots=True)
class TreeNode:
    """Узел дерева: раздел, статья или абзац с точным местоположением."""

    node_id: str
    document_id: str
    title: str
    locator: str
    text: str
    children: tuple[str, ...] = ()

    @property
    def quote(self) -> str:
        """Дословная выдержка для цитирования, не длиннее 500 знаков."""
        return self.text[:500].strip()


@dataclass(frozen=True, slots=True)
class NavStep:
    """Один шаг навигации для аудита."""

    query: str
    candidates: tuple[str, ...]
    chosen: tuple[str, ...]
    source: str  # lexical | llm | fallback


@dataclass(frozen=True, slots=True)
class PageIndexHit:
    """Найденный фрагмент с источником."""

    document_id: str
    node_id: str
    title: str
    locator: str
    quote: str
    score: float


def node_id(document_id: str, locator: str, title: str) -> str:
    """Стабильный идентификатор узла для повторной индексации."""
    payload = f"{document_id}|{locator}|{title[:80]}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
