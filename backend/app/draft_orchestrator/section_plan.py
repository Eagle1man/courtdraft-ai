"""Детерминированный построитель Section Input Pack и плана разделов.

Модуль собирает входные пакеты для генерации разделов судебного акта
и управляет планом секций. Никаких вызовов LLM, только детерминированная
сборка на основе EvidencePack.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.agents.evidence_pack import EvidenceItem, EvidencePack


class SectionRunStatus(StrEnum):
    """Статус выполнения отдельного раздела документа."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    GENERATED = "GENERATED"
    PARTIAL = "PARTIAL"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCKED = "BLOCKED"
    GENERATION_ERROR = "GENERATION_ERROR"
    OUTPUT_TRUNCATED = "OUTPUT_TRUNCATED"


class SectionInputPack(BaseModel):
    """Входной пакет данных для генерации одного документа.

    Содержит только факты из материалов дела. Отсутствующие данные
    передаются пустыми коллекциями, а не выдумываются.
    """

    model_config = ConfigDict(extra="forbid")

    document_type: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    claims: list[str] = Field(default_factory=list)
    objections: list[str] = Field(default_factory=list)
    facts: list[dict[str, str]] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    evidence: list[dict[str, str]] = Field(default_factory=list)
    legal_sources: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    required_elements: list[str] = Field(default_factory=list)

    def to_prompt_context(self) -> str:
        """Собрать детерминированный текстовый контекст без усечения.

        Все поля включаются полностью в фиксированном порядке.
        Пустые коллекции отображаются явно, чтобы отсутствие данных
        было видно проверяющему.
        """
        lines: list[str] = [
            f"Тип документа: {self.document_type}",
            f"Идентификатор дела: {self.case_id}",
            "",
            "Требования:",
        ]
        lines.extend(_render_str_list(self.claims))

        lines.append("")
        lines.append("Возражения:")
        lines.extend(_render_str_list(self.objections))

        lines.append("")
        lines.append("Факты:")
        lines.extend(_render_dict_list(self.facts))

        lines.append("")
        lines.append("Противоречия:")
        lines.extend(_render_str_list(self.contradictions))

        lines.append("")
        lines.append("Доказательства:")
        lines.extend(_render_dict_list(self.evidence))

        lines.append("")
        lines.append("Нормативные источники:")
        lines.extend(_render_str_list(self.legal_sources))

        lines.append("")
        lines.append("Ограничения:")
        lines.extend(_render_str_list(self.constraints))

        lines.append("")
        lines.append("Обязательные элементы:")
        lines.extend(_render_str_list(self.required_elements))

        return "\n".join(lines)


class PlannedSection(BaseModel):
    """Запланированный раздел документа."""

    model_config = ConfigDict(extra="forbid")

    section_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    order: int = Field(ge=1)
    status: SectionRunStatus = SectionRunStatus.PENDING
    required_elements: list[str] = Field(default_factory=list)


#: Порядок разделов судебного решения по §8.2.
DEFAULT_JUDGMENT_SECTIONS: list[str] = [
    "intro",
    "description",
    "facts",
    "evidence",
    "legal",
    "operative",
]

_SECTION_TITLES: dict[str, str] = {
    "intro": "Вводная часть",
    "description": "Описание требований и возражений",
    "facts": "Установленные факты",
    "evidence": "Оценка доказательств",
    "legal": "Правовое обоснование",
    "operative": "Резолютивная часть",
}

_JUDGMENT_REQUIRED_ELEMENTS: dict[str, list[str]] = {
    "intro": [
        "дата и место",
        "наименование суда",
        "состав суда/судья",
        "стороны и представители",
    ],
    "description": [
        "требования истца",
        "позиция ответчика",
        "позиции других участников",
    ],
    "facts": [
        "установленные факты",
        "спорные факты",
        "источники фактов",
    ],
    "evidence": [
        "перечень исследованных доказательств",
        "оценка относимости/допустимости/достоверности",
        "основания принятия/отклонения доказательств",
    ],
    "legal": [
        "применимые нормы права",
        "правовая квалификация",
        "мотивы вывода",
    ],
    "operative": [
        "итог по требованиям",
        "распределение расходов",
        "срок и порядок обжалования",
    ],
}

_DOCUMENT_REQUIRED_ELEMENTS: dict[str, list[str]] = {
    "judgment": [
        "вводная часть",
        "описательная часть",
        "установленные факты",
        "оценка доказательств",
        "правовое обоснование",
        "резолютивная часть",
    ],
}

_FACT_CATEGORIES: tuple[str, ...] = (
    "established_facts",
    "protocol_findings",
    "disputed_facts",
    "legal_position",
)


def _render_str_list(values: list[str]) -> list[str]:
    """Отрендерить список строк детерминированно."""
    if not values:
        return ["- (нет данных)"]
    return [f"- {value}" for value in values]


def _render_dict_list(values: list[dict[str, str]]) -> list[str]:
    """Отрендерить список словарей детерминированно."""
    if not values:
        return ["- (нет данных)"]
    lines: list[str] = []
    for index, item in enumerate(values, start=1):
        parts = [f"{key}={item[key]}" for key in sorted(item)]
        lines.append(f"- {index}. " + "; ".join(parts))
    return lines


def _item_to_fact(item: EvidenceItem) -> dict[str, str]:
    """Преобразовать элемент evidence pack в словарь факта."""
    fact: dict[str, str] = {
        "text": item.text,
        "category": item.category,
        "source_document": item.source_document,
        "source_type": item.source_type,
    }
    if item.page is not None:
        fact["page"] = str(item.page)
    if item.chunk_anchor:
        fact["chunk_anchor"] = item.chunk_anchor
    return fact


def _item_to_evidence(item: EvidenceItem) -> dict[str, str]:
    """Преобразовать элемент evidence pack в словарь доказательства."""
    evidence: dict[str, str] = {
        "text": item.text,
        "source_document": item.source_document,
        "source_type": item.source_type,
        "category": item.category,
    }
    if item.page is not None:
        evidence["page"] = str(item.page)
    if item.chunk_anchor:
        evidence["chunk_anchor"] = item.chunk_anchor
    if item.amounts:
        evidence["amounts"] = ", ".join(item.amounts)
    return evidence


def _collect_contradictions(pack: EvidencePack) -> list[str]:
    """Собрать противоречия из gaps без выдумывания новых фактов.

    Берутся только gaps, которые явно помечены как противоречия.
    Если таких пометок нет, возвращается пустой список.
    """
    contradictions: list[str] = []
    for gap in pack.gaps:
        lowered = gap.lower()
        if "противореч" in lowered or "конфликт" in lowered:
            contradictions.append(gap)
    return contradictions


def build_section_input_pack(
    pack: EvidencePack,
    case_id: str,
    document_type: str = "judgment",
    requirements: list[str] | None = None,
    objections: list[str] | None = None,
    legal_sources: list[str] | None = None,
) -> SectionInputPack:
    """Построить Section Input Pack из EvidencePack детерминированно.

    Claims/objections/evidence берутся из категорий EvidencePack.
    Facts собираются из остальных категорий без добавления новых сведений.
    Contradictions берутся из gaps (только явные противоречия), иначе пусто.
    """
    claim_items = pack.by_category("claims")
    claim_texts = [item.text for item in claim_items]
    if requirements:
        # Явно переданные требования дополняют, но не дублируют.
        for value in requirements:
            if value not in claim_texts:
                claim_texts.append(value)

    objection_items = pack.by_category("objections")
    objection_texts = [item.text for item in objection_items]
    if objections:
        for value in objections:
            if value not in objection_texts:
                objection_texts.append(value)

    facts: list[dict[str, str]] = []
    seen_fact_keys: set[tuple[str, str, str]] = set()
    for category in _FACT_CATEGORIES:
        for item in pack.by_category(category):
            key = (item.text, item.source_document, item.category)
            if key in seen_fact_keys:
                continue
            seen_fact_keys.add(key)
            facts.append(_item_to_fact(item))

    evidence_items = pack.by_category("evidence")
    evidence: list[dict[str, str]] = [_item_to_evidence(item) for item in evidence_items]

    required_elements = list(_DOCUMENT_REQUIRED_ELEMENTS.get(document_type, []))

    return SectionInputPack(
        document_type=document_type,
        case_id=case_id,
        claims=claim_texts,
        objections=objection_texts,
        facts=facts,
        contradictions=_collect_contradictions(pack),
        evidence=evidence,
        legal_sources=list(legal_sources or []),
        constraints=[],
        required_elements=required_elements,
    )


def plan_sections(document_type: str = "judgment") -> list[PlannedSection]:
    """Построить план разделов документа в детерминированном порядке.

    Для типа judgment используется порядок §8.2.
    Неизвестный тип документа получает пустой план, чтобы не выдумывать структуру.
    """
    if document_type != "judgment":
        return []

    plan: list[PlannedSection] = []
    for order, section_id in enumerate(DEFAULT_JUDGMENT_SECTIONS, start=1):
        plan.append(
            PlannedSection(
                section_id=section_id,
                title=_SECTION_TITLES[section_id],
                order=order,
                status=SectionRunStatus.PENDING,
                required_elements=list(_JUDGMENT_REQUIRED_ELEMENTS[section_id]),
            )
        )
    return plan


def apply_section_status(
    plan: list[PlannedSection],
    section_id: str,
    status: SectionRunStatus,
) -> list[PlannedSection]:
    """Обновить статус одного раздела, не затрагивая остальные.

    Неизвестный section_id приводит к ValueError.
    """
    updated = False
    for section in plan:
        if section.section_id == section_id:
            section.status = status
            updated = True
            break
    if not updated:
        raise ValueError(f"Неизвестный раздел плана: {section_id}")
    return plan


def assemble_document(plan: list[PlannedSection], texts: dict[str, str]) -> str:
    """Собрать документ из готовых текстов разделов по плану.

    Пустые или отсутствующие разделы не теряют место: вставляется маркер.
    Уже готовые разделы сохраняются независимо от статуса других.
    """
    ordered = sorted(plan, key=lambda section: section.order)
    parts: list[str] = []
    for section in ordered:
        text = texts.get(section.section_id, "")
        if text.strip():
            parts.append(text.rstrip())
        else:
            parts.append(f"[РАЗДЕЛ НЕ СФОРМИРОВАН: {section.section_id}]")
    return "\n\n".join(parts)


def document_readiness(plan: list[PlannedSection]) -> dict[str, int]:
    """Посчитать количество разделов по статусам для отчёта."""
    counts: dict[str, int] = {status.value: 0 for status in SectionRunStatus}
    for section in plan:
        counts[section.status.value] = counts.get(section.status.value, 0) + 1
    return counts


