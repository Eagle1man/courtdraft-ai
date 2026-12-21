"""Предел числа документов в деле.

`case_ingest_max_documents` объявлен в настройках, но до этой проверки ни
на одном пути приёма не читался: 501-й документ принимался так же, как
первый, и дело разрасталось без предела. Молчаливое усечение здесь
недопустимо — клиент должен знать, что документ не принят и почему.
"""

from __future__ import annotations

from app.ingestion.pipeline import IngestionError


class DocumentLimitExceededError(IngestionError):
    """Новый документ вывел бы дело за предел числа материалов.

    Наследник `IngestionError`: маршруты уже превращают эту ошибку в
    ответ 422 с текстом для человека, а не в 500.
    """


def ensure_document_limit(current: int, limit: int) -> None:
    """Отказать, если в деле уже `limit` документов.

    `limit <= 0` выключает ограничение: это явный способ отключить
    предел, а не значение по умолчанию.
    """
    if limit > 0 and current >= limit:
        raise DocumentLimitExceededError(
            f"В деле уже {current} документов, предел — {limit}. "
            f"Новый документ ({current + 1}-й) не принят: удалите лишние "
            "материалы или увеличьте CASE_INGEST_MAX_DOCUMENTS."
        )
