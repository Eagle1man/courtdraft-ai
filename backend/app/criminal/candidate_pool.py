"""Единый строитель пула выдержек для production-агента и eval.

Модуль выделяет фильтрацию документов и нарезку выдержек из agent.py/score.py,
чтобы обе стороны использовали один и тот же путь и одинаковые константы.
"""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from app.criminal.excerpts import Excerpt, build_excerpts
from app.criminal.ranker import select_with_budget


@dataclass(frozen=True)
class PoolDocument:
    document_id: str
    text: str
    document_type: str = ""
    label: str = ""


EXTERNAL_DOCUMENT_TYPES: frozenset[str] = frozenset({"CLAIM", "RESPONSE", "MOTION", "EVIDENCE"})
EXCLUDED_LABELS: tuple[str, ...] = (
    "протокол", "protocol", "биллинг", "billing", "детализац",
    "медицин", "medical", "minor", "несовершеннолет",
)
EXCLUDED_CONTENT_MARKERS: tuple[str, ...] = (
    "протокол", "protocol", "допрос", "допрош", "допраш", "объясн",
    "поясн", "показан", "свидетель", "интервью",
    "interrog", "interview", "statement", "explanation", "testif",
)
MAX_EXTERNAL_CHARS: int = 900


def allowed_documents(documents: Sequence[PoolDocument]) -> list[PoolDocument]:
    """Отфильтровать документы, разрешённые для внешнего пула.

    Порядок входной последовательности сохраняется. Документ допускается,
    если его тип разрешён, а метка и текст не содержат запрещённых маркеров.
    """
    allowed: list[PoolDocument] = []
    for document in documents:
        if document.document_type not in EXTERNAL_DOCUMENT_TYPES:
            continue
        label = document.label.lower()
        if any(word in label for word in EXCLUDED_LABELS):
            continue
        low = document.text.lower()
        if any(word in low for word in EXCLUDED_CONTENT_MARKERS):
            continue
        allowed.append(document)
    return allowed


def external_texts(documents: Sequence[PoolDocument]) -> dict[str, str]:
    """Построить отображение document_id -> текст для разрешённых документов.

    Текст обрезается до MAX_EXTERNAL_CHARS. Повторяющийся document_id
    считается ошибкой конфигурации пула, а не тихим перезаписыванием.
    """
    result: dict[str, str] = {}
    for document in allowed_documents(documents):
        if document.document_id in result:
            raise ValueError(f"повторный document_id: {document.document_id}")
        result[document.document_id] = document.text[:MAX_EXTERNAL_CHARS]
    return result


def build_candidate_pool(
    documents: Sequence[PoolDocument],
    *,
    per_document: int = 6,
    limit: int = 24,
    max_total_chars: int = 3000,
    ranked: bool = False,
) -> list[Excerpt]:
    """Построить пул выдержек через единый путь фильтрации и нарезки.

    ``ranked=True`` включает гибридное ранжирование: пул сначала строится с
    запасом, затем юридически значимые выдержки (суммы, даты, отрицания,
    процессуальные события, нормы) выбираются по бюджету. По умолчанию
    выключено: включение меняет состав пула, а значит и приёмочные хэши,
    поэтому это отдельное решение, а не побочный эффект.
    """
    if not ranked:
        return build_excerpts(
            external_texts(documents),
            per_document=per_document,
            limit=limit,
            max_total_chars=max_total_chars,
        )

    oversized = build_excerpts(
        external_texts(documents),
        per_document=per_document,
        limit=max(limit, 4096),
        max_total_chars=max(max_total_chars, 10**9),
    )
    return select_with_budget(
        oversized, max_items=limit, max_chars=max_total_chars
    )


def pool_fingerprint(excerpts: Sequence[Excerpt]) -> str:
    """Устойчивый отпечаток пула для сравнения в тестах и eval."""
    hasher = hashlib.sha256()
    for excerpt in excerpts:
        start = getattr(excerpt, "start", "")
        end = getattr(excerpt, "end", "")
        line = f"{excerpt.document_id}|{start}|{end}|{excerpt.text}"
        hasher.update(line.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()

