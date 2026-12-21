"""Schema-Guided Reasoning для гражданского multi-agent пайплайна.

Стадии уже зафиксированы в `app/agents/pipeline.py`, но раньше были просто
строками. Здесь они превращаются в контракты: разрешённые инструменты,
ожидаемый результат, обязательный источник. Порядок по-прежнему задаётся
кодом — модель не планирует шаги и не вызывает инструменты сама.

Последний шаг (harness_capabilities) необязателен: контракт допускает
префикс порядка, как и в уголовном контуре.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

MAX_STEPS = 6


class StepName(StrEnum):
    RESEARCH = "research"
    VERIFY_MATERIALS = "verify_materials"
    SYNTHESIZE = "synthesize"
    GENERATE = "generate"
    REVIEW = "review"
    HARNESS_CAPABILITIES = "harness_capabilities"


class StepContract(BaseModel):
    name: StepName
    allowed_tools: tuple[str, ...]
    output: str
    requires_source: bool


CONTRACTS: dict[StepName, StepContract] = {
    StepName.RESEARCH: StepContract(
        name=StepName.RESEARCH,
        allowed_tools=("graphrag.from_pack", "pageindex.search"),
        output="граф связей и найденные фрагменты материалов с источниками",
        requires_source=True,
    ),
    StepName.VERIFY_MATERIALS: StepContract(
        name=StepName.VERIFY_MATERIALS,
        allowed_tools=(),
        output="фиксация проверенных узлов графа",
        requires_source=True,
    ),
    StepName.SYNTHESIZE: StepContract(
        name=StepName.SYNTHESIZE,
        allowed_tools=("agents.generate_draft", "graphrag.context_for"),
        output="проект судебного акта со ссылками на материалы",
        requires_source=True,
    ),
    StepName.GENERATE: StepContract(
        name=StepName.GENERATE,
        allowed_tools=("verification.verify_draft",),
        output="отчёт верификации до публикации проекта",
        requires_source=True,
    ),
    StepName.REVIEW: StepContract(
        name=StepName.REVIEW,
        allowed_tools=(),
        output="итоговый отчёт и список замечаний",
        requires_source=True,
    ),
    StepName.HARNESS_CAPABILITIES: StepContract(
        name=StepName.HARNESS_CAPABILITIES,
        allowed_tools=("harness.run_capabilities",),
        output="результаты дополнительных capability-проверок",
        requires_source=False,
    ),
}

ORDER: tuple[StepName, ...] = (
    StepName.RESEARCH,
    StepName.VERIFY_MATERIALS,
    StepName.SYNTHESIZE,
    StepName.GENERATE,
    StepName.REVIEW,
    StepName.HARNESS_CAPABILITIES,
)


class StepRecord(BaseModel):
    name: StepName
    order: int = Field(ge=1, le=MAX_STEPS)
    tools: tuple[str, ...] = ()
    source_verified: bool = False


def make_step(name: StepName, *, tools: tuple[str, ...] = ()) -> StepRecord:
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
    """Вернуть причины отказа; пустой список — корректный прогон."""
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
