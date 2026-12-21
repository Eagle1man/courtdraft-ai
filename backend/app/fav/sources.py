"""Реестр источников и подсчёт независимости доказательств.

Независимость считается по корню происхождения: копия или производный
документ не дают дополнительный «голос», даже если формально оформлены
отдельным источником.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.fav.schema import DependencyKind, SourceDocument


class SourceRegistry:
    """In-memory реестр источников дела."""

    def __init__(self) -> None:
        self._documents: dict[str, SourceDocument] = {}

    def add(self, document: SourceDocument) -> None:
        """Добавить источник. Повторный source_id запрещён."""
        if document.source_id in self._documents:
            msg = f"Источник {document.source_id!r} уже зарегистрирован"
            raise ValueError(msg)
        self._documents[document.source_id] = document

    def get(self, source_id: str) -> SourceDocument:
        """Вернуть источник по идентификатору."""
        try:
            return self._documents[source_id]
        except KeyError as exc:
            msg = f"Неизвестный source_id: {source_id!r}"
            raise KeyError(msg) from exc

    def children(self, source_id: str) -> list[SourceDocument]:
        """Вернуть прямых потомков источника, отсортированных по source_id."""
        self.get(source_id)
        result = [
            document
            for document in self._documents.values()
            if document.root_source_id == source_id
        ]
        return sorted(result, key=lambda document: document.source_id)

    def root_of(self, source_id: str) -> str:
        """Подняться по цепочке root_source_id до корня.

        Цикл считается битыми данными и приводит к ValueError.
        """
        self.get(source_id)
        current_id = source_id
        visited: set[str] = set()
        while True:
            if current_id in visited:
                msg = f"Обнаружен цикл в цепочке источников: {source_id!r}"
                raise ValueError(msg)
            visited.add(current_id)
            document = self.get(current_id)
            parent_id = document.root_source_id
            if parent_id is None or parent_id == current_id:
                return current_id
            # Родитель может отсутствовать в реестре — это тоже битые данные,
            # но контракт явно требует KeyError для unknown source_id; здесь
            # поднимаемся только по известным узлам.
            if parent_id not in self._documents:
                msg = f"Неизвестный root_source_id: {parent_id!r} для {current_id!r}"
                raise KeyError(msg)
            current_id = parent_id

    def independent_sources(self, source_ids: Sequence[str]) -> list[str]:
        """Вернуть source_id независимых источников, дедуплицированных по корню.

        Независимым считается только INDEPENDENT. DERIVED,
        PARTIALLY_DEPENDENT и UNKNOWN не дают независимого голоса.
        Результат детерминирован: отсортирован по source_id.
        """
        seen_roots: set[str] = set()
        result: list[str] = []
        for source_id in source_ids:
            document = self.get(source_id)
            if document.dependency is not DependencyKind.INDEPENDENT:
                continue
            root_id = self.root_of(source_id)
            if root_id in seen_roots:
                continue
            seen_roots.add(root_id)
            result.append(source_id)
        return sorted(result)

    def independent_count(self, source_ids: Sequence[str]) -> int:
        """Количество независимых источников после дедупликации по корню."""
        return len(self.independent_sources(source_ids))
