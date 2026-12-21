"""Schema-Guided Reasoning для шести шагов уголовного анализа.

Идея SGR та же, что в разборе вебинара: модель не «решает, что делать
дальше», а следует контракту шага. Контракты заданы кодом и проверяются
после выполнения. Ни один шаг не может вызвать инструмент, которого нет в
его схеме, и суммарно их не больше шести.

От свободного агента разница принципиальная: orchestrator остаётся в коде,
а схемы лишь фиксируют, что именно разрешено на каждом шаге.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

MAX_STEPS = 6


class StepName(StrEnum):
    INVENTORY = "inventory"
    TIMELINE = "timeline"
    ADMISSIBILITY = "admissibility"
    TERMS_AND_NORMS = "terms_and_norms"
    MASK = "mask"
    CLOUD_OPTIONAL = "cloud_optional"


class StepContract(BaseModel):
    """Разрешённые инструменты и обязательный результат шага."""

    name: StepName
    allowed_tools: tuple[str, ...]
    output: str
    requires_source: bool


CONTRACTS: dict[StepName, StepContract] = {
    StepName.INVENTORY: StepContract(
        name=StepName.INVENTORY,
        allowed_tools=("vault.inventory",),
        output="список document_id и типов источников",
        requires_source=True,
    ),
    StepName.TIMELINE: StepContract(
        name=StepName.TIMELINE,
        allowed_tools=("skills.build_timeline", "skills.timeline_contradictions"),
        output="события с quote и document_id",
        requires_source=True,
    ),
    StepName.ADMISSIBILITY: StepContract(
        name=StepName.ADMISSIBILITY,
        allowed_tools=(
            "skills.admissibility_check",
            "skills.parse_billing_documents",
            "skills.billing_gaps",
        ),
        output="замечания о допустимости доказательств",
        requires_source=True,
    ),
    StepName.TERMS_AND_NORMS: StepContract(
        name=StepName.TERMS_AND_NORMS,
        allowed_tools=(
            "skills.limitation_check",
            "skills.presumption_check",
            "skills.norms_check",
            "skills.alibi_windows",
            "skills.parse_detention_moments",
            "skills.detention_check",
        ),
        output="сроки, нормы и презумпция с указанием редакции",
        requires_source=True,
    ),
    StepName.MASK: StepContract(
        name=StepName.MASK,
        allowed_tools=("vault.mask",),
        output="псевдонимизированные тексты и отчёт об остатках PII",
        requires_source=False,
    ),
    StepName.CLOUD_OPTIONAL: StepContract(
        name=StepName.CLOUD_OPTIONAL,
        allowed_tools=("policy.decide", "llm.generate", "evidence.check_quote"),
        output="проверенные выдержки или отказ внешнего вызова",
        requires_source=True,
    ),
}

#: Порядок зафиксирован кодом; модель не может его изменить.
ORDER: tuple[StepName, ...] = (
    StepName.INVENTORY,
    StepName.TIMELINE,
    StepName.ADMISSIBILITY,
    StepName.TERMS_AND_NORMS,
    StepName.MASK,
    StepName.CLOUD_OPTIONAL,
)


class StepRecord(BaseModel):
    """Фактически выполненный шаг для аудита."""

    name: StepName
    order: int = Field(ge=1, le=MAX_STEPS)
    tools: tuple[str, ...] = ()
    source_verified: bool = False


def make_step(name: StepName, *, tools: tuple[str, ...] = ()) -> StepRecord:
    """Создать запись шага, проверив инструменты по схеме."""
    contract = CONTRACTS[name]
    unknown = tuple(sorted(set(tools) - set(contract.allowed_tools)))
    if unknown:
        raise ValueError(
            f"шаг {name} не может вызвать инструменты: {', '.join(unknown)}"
        )
    return StepRecord(
        name=name,
        order=ORDER.index(name) + 1,
        tools=tools,
        source_verified=contract.requires_source,
    )


def validate_sequence(records: list[StepRecord]) -> list[str]:
    """Вернуть причины отказа; пустой список означает корректный прогон."""
    problems: list[str] = []
    if len(records) > MAX_STEPS:
        problems.append(f"превышен лимит шагов: {len(records)} > {MAX_STEPS}")
    names = [item.name for item in records]
    if names != list(ORDER[: len(names)]):
        problems.append(f"нарушен порядок шагов: {[item.value for item in names]}")
    for record in records:
        contract = CONTRACTS[record.name]
        if set(record.tools) - set(contract.allowed_tools):
            problems.append(f"шаг {record.name}: инструмент вне схемы")
        if record.order != ORDER.index(record.name) + 1:
            problems.append(f"шаг {record.name}: неверный номер")
    return problems
