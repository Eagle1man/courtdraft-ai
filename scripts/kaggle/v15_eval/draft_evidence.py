"""Подставляет в draft-промпт материалы дела, уже полученные инструментами.

Зачем это нужно
---------------
В eval-наборе draft-запись содержит не только system/user, но и готовую
агентную траекторию: вызовы инструментов и их результаты с дословным текстом
документов дела. Генератор (`real_generator.initial_messages`) оставляет
только сообщения до последнего user-сообщения, то есть выбрасывает эту
траекторию, и модель заново «ищет» материалы с нуля. На 4B-модели это
заканчивается отказом «не найдено подтверждения», хотя нужные предложения
уже лежали в самой записи.

Для метрики `draft_coverage` измеряется не качество поиска, а качество
проекта по найденным материалам (в продукте поиск делает backend, а не
модель). Поэтому здесь материалы из траектории переносятся в user-сообщение
явным блоком. Это детерминированное преобразование: ничего не придумывается,
берутся только уже содержащиеся в записи результаты инструментов.

Ограничения
-----------
- Меняются только записи с `task == "draft"`.
- Если результатов инструментов нет, запись не меняется.
- Повторный вызов не дублирует блок (идемпотентность по маркеру).
- Общий объём блока ограничен, чтобы не выйти за контекст модели.
"""

from __future__ import annotations

import json
from typing import Any

DRAFT_TASK = "draft"
EVIDENCE_MARKER = "МАТЕРИАЛЫ ДЕЛА (получены инструментами, используй дословно):"
EVIDENCE_HEADER = (
    EVIDENCE_MARKER
    + "\nНиже — уже полученные результаты поиска и просмотра документов. Это "
    "единственный допустимый источник фактов для этого ответа. Бери формулировки "
    "фактов дословно из этого текста. Не выдумывай новые факты, нормы, даты, "
    "номера или выводы сверх текста. Если нужного подтверждения здесь нет, "
    "отметь это через gap/needs_review и «ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ», а не "
    "угадывай."
)
MAX_EVIDENCE_CHARS = 12000


class EvidenceError(ValueError):
    """Некорректная структура draft-записи."""


def _tool_blocks(messages: list[Any]) -> list[str]:
    blocks: list[str] = []
    seen: set[str] = set()
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        text = content.strip()
        if text in seen:
            continue
        seen.add(text)
        blocks.append(text)
    return blocks


def _last_user_index(messages: list[Any]) -> int:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, dict) and message.get("role") == "user":
            return index
    return -1


def inject_evidence(record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Возвращает (запись, изменена ли). Исходная запись не мутируется."""
    if not isinstance(record, dict):
        raise EvidenceError("record must be an object")
    if record.get("task") != DRAFT_TASK:
        return record, False

    messages = record.get("messages")
    if not isinstance(messages, list):
        raise EvidenceError(f"draft record {record.get('id')!r} has no messages")

    user_index = _last_user_index(messages)
    if user_index == -1:
        return record, False

    user_message = messages[user_index]
    content = user_message.get("content")
    if not isinstance(content, str):
        return record, False
    if EVIDENCE_MARKER in content:
        return record, False

    blocks = _tool_blocks(messages)
    if not blocks:
        return record, False

    evidence = EVIDENCE_HEADER + "\n" + "\n\n".join(blocks)
    if len(evidence) > MAX_EVIDENCE_CHARS:
        evidence = evidence[:MAX_EVIDENCE_CHARS].rstrip() + "\n[...обрезано по лимиту контекста]"

    new_messages = list(messages)
    new_user = dict(user_message)
    separator = "" if content.endswith("\n") else "\n\n"
    new_user["content"] = content + separator + evidence
    new_messages[user_index] = new_user

    new_record = dict(record)
    new_record["messages"] = new_messages
    return new_record, True


def inject_all(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Применяет инъекцию ко всем записям, возвращает статистику."""
    out: list[dict[str, Any]] = []
    stats = {"total": 0, "draft": 0, "injected": 0}
    for record in records:
        stats["total"] += 1
        if record.get("task") == DRAFT_TASK:
            stats["draft"] += 1
        new_record, changed = inject_evidence(record)
        if changed:
            stats["injected"] += 1
        out.append(new_record)
    return out, stats


def process_jsonl(src: Any, out: Any) -> dict[str, int]:
    """Читает JSONL, подставляет материалы, пишет результат."""
    from pathlib import Path

    src_path = Path(src)
    out_path = Path(out)
    lines = src_path.read_text(encoding="utf-8-sig").splitlines()
    records: list[dict[str, Any]] = []
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvidenceError(f"invalid JSONL at line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise EvidenceError(f"JSONL record at line {line_no} must be an object")
        records.append(obj)

    new_records, stats = inject_all(records)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in new_records) + "\n",
        encoding="utf-8",
    )
    return stats


__all__ = [
    "EVIDENCE_MARKER",
    "EvidenceError",
    "inject_all",
    "inject_evidence",
    "process_jsonl",
]
