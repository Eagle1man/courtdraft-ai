"""Промпт-контракт структурированного вывода проекта судебного акта.

Модуль задаёт узкий машиночитаемый формат ответа для draft-задач:
модель возвращает один JSON-объект внутри тега <answer>...</answer>.
Контракт используется поверх task-промптов и не подменяет доменные правила.
"""

from __future__ import annotations

import json
from typing import Final

DRAFT_OUTPUT_SCHEMA_VERSION: Final[str] = "v1"
ANSWER_WRAPPER_OPEN: Final[str] = "<answer>"
ANSWER_WRAPPER_CLOSE: Final[str] = "</answer>"

# Канонический набор ключей верхнего уровня ответа v1.
# Должен совпадать с DraftAnswer в draft_output_schema.py.
DRAFT_OUTPUT_KEYS: Final[tuple[str, ...]] = (
    "answer",
    "summary",
    "sections",
    "citations",
    "facts",
    "norms",
    "needs_review",
    "gaps",
    "citations_status",
)

# Компактный few-shot без PII и вымышленных фактов: только роли и нейтральные данные.
_FEW_SHOT_EXAMPLE: Final[dict[str, object]] = {
    "answer": "Подготовлен проект судебного акта по переданным материалам.",
    "summary": None,
    "sections": [
        {
            "section_id": "introductory",
            "title": "Вводная часть",
            "text": "Суд рассмотрел материалы по иску истца к ответчику.",
            "citations": [
                {
                    "document_id": "doc-1",
                    "page": 1,
                    "quote": "Истец обратился с иском к ответчику.",
                }
            ],
            "claims": [
                {
                    "claim_id": "claim-1",
                    "text": "Истец обратился с иском к ответчику.",
                    "fact_ids": [],
                    "evidence_ids": [],
                    "citation_status": "SUPPORTED",
                }
            ],
        }
    ],
    "citations": [
        {
            "document_id": "doc-1",
            "page": 1,
            "quote": "Истец обратился с иском к ответчику.",
        }
    ],
    "facts": [],
    "norms": [],
    "needs_review": [],
    "gaps": [
        "Не указан срок исполнения обязательства; источник не представлен."
    ],
    "citations_status": "complete",
}


def _schema_description(schema_version: str) -> str:
    if schema_version != DRAFT_OUTPUT_SCHEMA_VERSION:
        raise ValueError(f"Unsupported draft output schema version: {schema_version!r}")
    return (
        "Схема JSON (v1): answer (string), summary (string|null), "
        "sections (array, минимум 1), citations (array), facts (array), "
        "norms (array), needs_review (array of strings), gaps (array of strings), "
        "citations_status (complete|partial|missing|invalid|null). "
        "Каждая section: section_id, title, text, citations, claims. "
        "Каждая citation: document_id (или alias doc_id), page (int|null), quote, "
        "start/end (int|null), evidence_id (string|null). "
        "Каждый claim: claim_id, text, fact_ids, evidence_ids, citation_status "
        "(SUPPORTED|UNSUPPORTED|CONTRADICTED|UNVERIFIABLE)."
    )


def draft_output_system_addendum(schema_version: str = "v1") -> str:
    """Системная добавка: формат, запреты на выдумку/отказ, правила цитирования."""
    schema = _schema_description(schema_version)
    example_json = json.dumps(_FEW_SHOT_EXAMPLE, ensure_ascii=False, separators=(",", ":"))
    return (
        "ФОРМАТ ОТВЕТА (обязательно).\n"
        f"Верни результат строго в обёртке {ANSWER_WRAPPER_OPEN}...{ANSWER_WRAPPER_CLOSE}. "
        "Внутри обёртки должен быть ровно один валидный JSON-объект.\n"
        f"{schema}\n"
        "Правила содержания:\n"
        "- Готовь проект судебного акта по переданным материалам. "
        "Запрещено отказываться от подготовки проекта.\n"
        "- Не выдумывай факты, даты, суммы, нормы, доказательства или ссылки. "
        "Если факта нет в материалах, не дополняй его: укажи проблему в needs_review или gaps.\n"
        "- citations допускаются только из переданных источников "
        "(document_id/doc_id, page и quote должны ссылаться на предоставленный материал).\n"
        "- Для каждого существенного claim укажи fact_ids/evidence_ids и citation_status. "
        "Если подтверждения нет, ставь citation_status=\"UNSUPPORTED\" "
        "и добавь запись в needs_review/gaps.\n"
        "- Не добавляй текст до или после обёртки: снаружи допускается только сама "
        "конструкция answer.\n"
        "Компактный пример (без персональных данных, факты только иллюстративные):\n"
        f"{ANSWER_WRAPPER_OPEN}{example_json}{ANSWER_WRAPPER_CLOSE}"
    )


def draft_output_user_addendum(schema_version: str = "v1") -> str:
    """Пользовательская добавка: короткое напоминание о формате и поведении при пробелах."""
    _schema_description(schema_version)  # валидация версии
    return (
        "Требование к ответу: верни проект в формате "
        f"{ANSWER_WRAPPER_OPEN}{{...JSON...}}{ANSWER_WRAPPER_CLOSE} "
        "(поля answer/sections/citations/facts/norms/needs_review/gaps/"
        "citations_status). "
        "Не отказывайся от подготовки проекта. "
        "Если данных недостаточно, заполни needs_review/gaps и не выдумывай факты; "
        "цитаты указывай только из переданных источников."
    )


def build_draft_output_instruction(schema_version: str = "v1") -> str:
    """Собирает полную инструкцию по структурированному выводу для draft-задачи."""
    system_part = draft_output_system_addendum(schema_version=schema_version)
    user_part = draft_output_user_addendum(schema_version=schema_version)
    return (
        f"[draft-output-contract:{schema_version}]\n"
        f"{system_part}\n\n"
        "ИНСТРУКЦИЯ ДЛЯ ЗАПРОСА:\n"
        f"{user_part}"
    )


__all__ = [
    "ANSWER_WRAPPER_CLOSE",
    "ANSWER_WRAPPER_OPEN",
    "DRAFT_OUTPUT_KEYS",
    "DRAFT_OUTPUT_SCHEMA_VERSION",
    "build_draft_output_instruction",
    "draft_output_system_addendum",
    "draft_output_user_addendum",
]
