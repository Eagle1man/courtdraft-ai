from __future__ import annotations

from typing import Any

V7_ADDENDUM_VERSION = "v7-p1-amount-slots"
V7_ADDENDUM_MARKER = "[V7-P1 amount+slots]"
V7_MAX_CHARS = 4000

# V7-P1 (B+A): отдельный addendum поверх v6. Не заменяет и не дублирует v6.
# Цель: принудительно выбрать итоговую сумму из просительной/итоговой части,
# проверить арифметику и закрыть слоты evidence-обоснованием или явным gap.
V7_AMOUNT_SLOTS_ADDENDUM = f"""{V7_ADDENDUM_MARKER}
Обязательный протокол выбора фактов (итоговая сумма и ключевые слоты):

1) Итоговая сумма требования.
- Сумму иска бери из итоговой/просительной части документа (формулировки вида «прошу взыскать», «итого», резолютивная/просительная просьба), а не из первого числа в преамбуле или расчёте.
- Различай части суммы: основной долг, проценты/неустойка, госпошлина, итог. Не смешивай части.
- Арифметика: если части не сходятся с итогом или в материалах встречаются разные суммы — не выбирай число молча. Укажи итог, который прямо подтверждён документом, и добавь gap с расхождением.

2) Чек-лист слотов (каждый слот обязателен в ответе).
Для каждого слота дай либо подтверждение `(doc_id, дословная цитата)` из предоставленных материалов, либо строку `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ: <что именно не подтверждено>`.
Пустой слот без gap — ошибка ответа.
Слоты:
- (1) Предмет/итоговая сумма требования (итог и при наличии — разбивка по частям).
- (2) Позиция по протоколу судебного заседания (если заседание было): что заявлено/подтверждено/возражено.
- (3) Госпошлина (сумма/основание или явное отсутствие подтверждения).
- (4) Период/основание долга (за что и за какой период).
- (5) Проценты/неустойка (ставка/период/сумма или явное отсутствие подтверждения).
- (6) Процессуальные действия: отказ от иска, признание иска, неявка, мировое соглашение — только если это прямо есть в протоколе; иначе gap.

3) Правила цитирования и запреты.
- Цитата должна дословно присутствовать в указанном документе; doc_id — только из предоставленных материалов.
- Нельзя цитировать шапку дела (`00_case_info`/карточку дела) как подтверждение содержательного факта суммы, долга, протокола или процессуальной позиции.
- Нельзя создавать процессуальное событие, которого нет в протоколе.
- Нельзя выдумывать факты, нормы, суммы, даты, стороны или доказательства. Нет подтверждения в материалах — пиши gap `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ: ...`.
- Система готовит только ПРОЕКТ судебного акта; окончательное решение принимает человек.
"""


class V7PromptError(ValueError):
    """Некорректная структура messages для v7 addendum."""


def describe() -> dict[str, Any]:
    """Метаданные addendum для записи в run/manifest."""
    return {
        "version": V7_ADDENDUM_VERSION,
        "marker": V7_ADDENDUM_MARKER,
        "max_chars": V7_MAX_CHARS,
        "chars": len(V7_AMOUNT_SLOTS_ADDENDUM),
    }


def _append_if_missing(content: str, addendum: str) -> tuple[str, bool]:
    if V7_ADDENDUM_MARKER in content:
        return content, False
    separator = "" if not content or content.endswith("\n") else "\n"
    return content + separator + addendum, True


def apply_amount_slots_addendum(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    """Добавляет v7 addendum в первую system-сообщение (идемпотентно).

    Возвращает (messages, changed). Исходный список и сообщения не мутируются.
    Если system-сообщения нет, addendum вставляется как отдельное system-сообщение
    в начало списка (чтобы не затрагивать user-доказательства).
    """
    if not isinstance(messages, list):
        raise V7PromptError("messages must be a list")

    if len(V7_AMOUNT_SLOTS_ADDENDUM) > V7_MAX_CHARS:
        raise V7PromptError(
            f"v7 addendum is too long: {len(V7_AMOUNT_SLOTS_ADDENDUM)} > {V7_MAX_CHARS}"
        )

    # Idempotency / no-op: marker already present anywhere.
    for message in messages:
        if not isinstance(message, dict):
            raise V7PromptError("each message must be an object")
        content = message.get("content")
        if isinstance(content, str) and V7_ADDENDUM_MARKER in content:
            return messages, False

    patched: list[dict[str, Any]] = []
    changed = False
    system_patched = False

    for message in messages:
        if not isinstance(message, dict):
            raise V7PromptError("each message must be an object")
        role = message.get("role")
        content = message.get("content")
        if role == "system" and not system_patched and isinstance(content, str):
            new_content, did_change = _append_if_missing(content, V7_AMOUNT_SLOTS_ADDENDUM)
            new_message = dict(message)
            new_message["content"] = new_content
            patched.append(new_message)
            changed = changed or did_change
            system_patched = True
            continue
        patched.append(message)

    if not system_patched:
        patched.insert(0, {"role": "system", "content": V7_AMOUNT_SLOTS_ADDENDUM})
        changed = True

    return patched, changed
