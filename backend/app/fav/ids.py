"""Детерминированные идентификаторы FAV-объектов.

ID вычисляются как uuid5 от канонического ключа в фиксированном namespace.
Одинаковый вход даёт одинаковый ID в разных процессах и запусках, поэтому
идентификаторы можно воспроизводить без координации между воркерами.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

# Фиксированный namespace для всех FAV-ID: меняется только при намеренной
# миграции схемы идентификаторов, иначе ломается воспроизводимость.
NAMESPACE: uuid.UUID = uuid.UUID("a3b8c2d1-4e5f-4a6b-8c9d-0e1f2a3b4c5d")

_FIELD_SEP = "\x00"


def _uuid5(*parts: str) -> str:
    # Разделитель \x00 исключает склейку полей: ("ab", "c") != ("a", "bc").
    # Позиция каждого поля фиксирована сигнатурой функции, поэтому имена полей
    # в ключ не включаются.
    name = _FIELD_SEP.join(parts)
    return str(uuid.uuid5(NAMESPACE, name))


def mention_id(
    case_family_id: str, source_id: str, start: int, end: int, fact_type: str
) -> str:
    """ID упоминания факта, детерминированный от канонического ключа."""
    return _uuid5(case_family_id, source_id, str(start), str(end), fact_type)


def event_id(case_family_id: str, mention_ids: Sequence[str]) -> str:
    """ID уникального события.

    Порядок упоминаний не влияет на результат: перед хешированием ID
    сортируются, чтобы одно и то же множество давало один event_id.
    """
    ordered = sorted(mention_ids)
    return _uuid5(case_family_id, *ordered)


def link_id(event_id: str, mention_id: str) -> str:
    """ID связи события с упоминанием."""
    return _uuid5(event_id, mention_id)


def review_id(case_id: str, target_id: str, action: str) -> str:
    """ID решения ревьюера по целевому объекту."""
    return _uuid5(case_id, target_id, action)
