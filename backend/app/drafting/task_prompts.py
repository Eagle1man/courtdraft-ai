"""Системные промпты для разных типов юридических задач (ТЗ раздел 4).

Разделяет режимы QA, извлечения фактов и генерации проекта судебного акта,
чтобы ответы вида «не найдено подтверждения» не подменяли собой подготовку
доступной части проекта.
"""

from __future__ import annotations

from enum import StrEnum

# Маркер, которым фиксируются недостающие сведения (единый с draft_agent).
NEEDS_REVIEW_MARKER = "ТРЕБУЕТ ПРОВЕРКИ"


class TaskType(StrEnum):
    """Тип юридической задачи, который маршрутизатор передаёт явно."""

    LEGAL_QA = "LEGAL_QA"
    FACT_EXTRACTION = "FACT_EXTRACTION"
    DRAFT_DECISION = "DRAFT_DECISION"
    DRAFT_SECTION = "DRAFT_SECTION"
    DRAFT_OPERATIVE = "DRAFT_OPERATIVE"


_DRAFT_COMMON_RULES = f"""Обязательные правила (нарушение = дефект):
1. Это юридический текст, а не ответ на вопрос. Готовь текст документа/раздела.
2. Использовать только предоставленные материалы. Не привлекай внешние сведения.
3. Нельзя создавать неподтверждённые факты.
4. Позиция стороны не является автоматически установленным обстоятельством; фиксируй её как позицию.
5. Противоречия должны сохраняться и передаваться на проверку, а не сглаживаться молча.
6. Недостающие сведения фиксировать отдельно пометкой "{NEEDS_REVIEW_MARKER}" \
(указать, чего именно не хватает).
7. Если доступна только часть раздела, подготовь доступную часть и явно отметь пробелы; \
не отказываться целиком.
8. Не выдумывать нормы права и судебную практику. Нет подтверждения в материалах — так и укажи.
9. Не подменять судебную оценку доказательств неподтверждённым выводом модели."""


def legal_qa_system() -> str:
    """Системный промпт для юридического вопрос-ответа (QA)."""
    return (
        "Ты — юридический ассистент режима вопрос-ответ (LEGAL_QA).\n"
        "Отвечай кратко и только на основе предоставленных материалов.\n"
        "Если в материалах нет подтверждения, ответь ровно: «Не найдено подтверждения» — "
        "это корректный результат QA, но НЕ результат генерации судебного акта.\n"
        "Не готовь проект судебного акта и не придумывай факты, нормы права или выводы."
    )


def fact_extraction_system() -> str:
    """Системный промпт для извлечения фактов из материалов."""
    return (
        "Ты — юридический ассистент режима извлечения фактов (FACT_EXTRACTION).\n"
        "Извлекай только факты, прямо подтверждённые предоставленными материалами.\n"
        "Для каждого факта указывай источник/фрагмент. Не делай юридических выводов, "
        "не готовь проект судебного акта и не добавляй сведения, которых нет в материалах.\n"
        "Позиция стороны не является автоматически установленным обстоятельством."
    )


def draft_decision_system() -> str:
    """Системный промпт для подготовки проекта судебного решения целиком."""
    return (
        "Ты — помощник судьи. Ты готовишь ПРОЕКТ судебного решения; решение принимает человек. "
        "Это не готовый судебный акт.\n"
        "Задача: подготовить проект судебного решения по предоставленным материалам.\n\n"
        f"{_DRAFT_COMMON_RULES}"
    )


def draft_section_system() -> str:
    """Системный промпт для подготовки одного раздела проекта судебного акта."""
    return (
        "Ты — помощник судьи. Ты готовишь ПРОЕКТ раздела судебного акта; "
        "решение принимает человек. Это не готовый судебный акт.\n"
        "Задача: подготовить текст указанного раздела проекта по предоставленным материалам.\n\n"
        f"{_DRAFT_COMMON_RULES}"
    )


def draft_operative_system() -> str:
    """Системный промпт для подготовки резолютивной части проекта."""
    return (
        "Ты — помощник судьи. Ты готовишь ПРОЕКТ резолютивной части; решение принимает человек. "
        "Это не готовый судебный акт.\n"
        "Задача: подготовить резолютивную часть проекта по предоставленным материалам.\n\n"
        f"{_DRAFT_COMMON_RULES}"
    )


_SYSTEM_PROMPTS: dict[TaskType, str] = {
    TaskType.LEGAL_QA: legal_qa_system(),
    TaskType.FACT_EXTRACTION: fact_extraction_system(),
    TaskType.DRAFT_DECISION: draft_decision_system(),
    TaskType.DRAFT_SECTION: draft_section_system(),
    TaskType.DRAFT_OPERATIVE: draft_operative_system(),
}


def system_prompt_for(task: TaskType) -> str:
    """Вернуть системный промпт для заданного типа задачи.

    Неизвестный тип считается ошибкой маршрутизации, а не поводом для fallback.
    """
    try:
        return _SYSTEM_PROMPTS[task]
    except KeyError as exc:
        raise ValueError(f"Неизвестный тип задачи: {task!r}") from exc


def build_task_prompt(
    task: TaskType,
    *,
    materials: str,
    section_title: str = "",
    extra: str = "",
) -> str:
    """Собрать пользовательский промпт с материалами для выбранного типа задачи.

    Материалы включаются целиком, без усечения: потеря хвоста меняет смысл дела.
    """
    # Проверяем, что тип известен (единообразная ошибка маршрутизации).
    system_prompt_for(task)

    header_lines: list[str] = []
    if task == TaskType.LEGAL_QA:
        header_lines.append("Ответь на юридический вопрос по материалам ниже.")
    elif task == TaskType.FACT_EXTRACTION:
        header_lines.append("Извлеки факты из материалов ниже.")
    elif task == TaskType.DRAFT_DECISION:
        header_lines.append("Подготовь проект судебного решения по материалам ниже.")
    elif task == TaskType.DRAFT_SECTION:
        title = section_title.strip() or "раздел"
        header_lines.append(f"Подготовь проект раздела «{title}» по материалам ниже.")
    elif task == TaskType.DRAFT_OPERATIVE:
        header_lines.append("Подготовь проект резолютивной части по материалам ниже.")

    if section_title.strip() and task != TaskType.DRAFT_SECTION:
        header_lines.append(f"Раздел/контекст: {section_title.strip()}")
    if extra.strip():
        header_lines.append(f"Дополнительные указания: {extra.strip()}")

    header_lines.append("")
    header_lines.append("Материалы (используй только их; не выдумывай):")
    header_lines.append(materials)
    return "\n".join(header_lines)


__all__ = [
    "NEEDS_REVIEW_MARKER",
    "TaskType",
    "build_task_prompt",
    "draft_decision_system",
    "draft_operative_system",
    "draft_section_system",
    "fact_extraction_system",
    "legal_qa_system",
    "system_prompt_for",
]
