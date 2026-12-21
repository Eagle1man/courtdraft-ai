"""Реестр типов задач CDTP.

Единственное место, где описаны типы задач, их JSON Schema ответа и
версия контракта. Остальные модули берут спецификацию отсюда, а не
придумывают свои типы.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.distillation.schema import (
    TASK_CONTRACT_VERSION,
    Difficulty,
    ExampleStatus,
    SourceMode,
    TaskRecord,
    TaskType,
)


class TaskSpec(BaseModel):
    """Спецификация типа задачи: схема ответа и обязательные поля входа."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_type: TaskType
    description: str
    contract_version: str = TASK_CONTRACT_VERSION
    output_schema: dict[str, object]
    required_input_fields: list[str]


class TaskRegistry:
    """Реестр спецификаций задач. Один тип — одна спека."""

    def __init__(self) -> None:
        self._specs: dict[TaskType, TaskSpec] = {}

    def register(self, spec: TaskSpec) -> None:
        if spec.task_type in self._specs:
            msg = f"тип задачи {spec.task_type.value!r} уже зарегистрирован"
            raise ValueError(msg)
        self._specs[spec.task_type] = spec

    def get(self, task_type: TaskType) -> TaskSpec:
        if task_type not in self._specs:
            msg = f"тип задачи {task_type.value!r} не зарегистрирован"
            raise KeyError(msg)
        return self._specs[task_type]

    def has(self, task_type: TaskType) -> bool:
        return task_type in self._specs

    def all_types(self) -> list[TaskType]:
        return list(self._specs.keys())

    def build_task(
        self,
        task_type: TaskType,
        *,
        task_id: str,
        created_at: datetime,
        input: dict[str, object],
        difficulty: Difficulty = Difficulty.MEDIUM,
        source_mode: SourceMode = SourceMode.SYNTHETIC,
    ) -> TaskRecord:
        spec = self.get(task_type)
        missing = [field for field in spec.required_input_fields if field not in input]
        if missing:
            msg = (
                f"отсутствуют обязательные поля входа для {task_type.value!r}: "
                + ", ".join(sorted(missing))
            )
            raise ValueError(msg)
        return TaskRecord(
            task_id=task_id,
            task_type=task_type,
            source_mode=source_mode,
            difficulty=difficulty,
            contract_version=spec.contract_version,
            input=dict(input),
            expected_output_schema=dict(spec.output_schema),
            created_at=created_at,
            status=ExampleStatus.CREATED,
        )


def _minimal_items_schema(description: str) -> dict[str, object]:
    return {
        "type": "object",
        "description": description,
        "properties": {
            "items": {
                "type": "array",
                "items": {"type": "object"},
            }
        },
        "required": ["items"],
        "additionalProperties": False,
    }


def _fact_extraction_schema() -> dict[str, object]:
    return {
        "type": "object",
        "description": "Извлечённые факты с привязкой к источнику.",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "fact_type": {"type": "string", "minLength": 1},
                        "value": {},
                        "source": {
                            "type": "object",
                            "properties": {
                                "start": {"type": "integer", "minimum": 0},
                                "end": {"type": "integer", "minimum": 0},
                                "quote": {"type": "string"},
                            },
                            "required": ["start", "end", "quote"],
                            "additionalProperties": False,
                        },
                    },
                    "required": ["fact_type", "value", "source"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["items"],
        "additionalProperties": False,
    }


def _event_linking_schema() -> dict[str, object]:
    return {
        "type": "object",
        "description": "Решение о связывании упоминаний события.",
        "properties": {
            "decision": {
                "type": "string",
                "enum": [
                    "LINK_CONFIRMED",
                    "LINK_SEPARATE",
                    "LINK_REQUIRES_REVIEW",
                    "LINK_UNRESOLVED",
                ],
            },
            "reason": {"type": "string"},
            "identity_keys": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
        "required": ["decision", "reason", "identity_keys"],
        "additionalProperties": False,
    }


def default_registry() -> TaskRegistry:
    registry = TaskRegistry()
    specs = [
        TaskSpec(
            task_type=TaskType.FACT_EXTRACTION,
            description="Извлечение фактов из текста с указанием источника.",
            output_schema=_fact_extraction_schema(),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.CASE_PASSPORT,
            description="Сбор паспорта дела из материалов.",
            output_schema=_minimal_items_schema("Поля паспорта дела."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.EVENT_MENTION_EXTRACTION,
            description="Извлечение упоминаний событий из текста.",
            output_schema=_minimal_items_schema("Упоминания событий."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.EVENT_LINKING,
            description="Связывание упоминаний событий между документами.",
            output_schema=_event_linking_schema(),
            required_input_fields=["mention_a", "mention_b"],
        ),
        TaskSpec(
            task_type=TaskType.SOURCE_DEPENDENCY,
            description="Определение зависимости факта от источника.",
            output_schema=_minimal_items_schema("Зависимости фактов от источников."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.CONTRADICTION_DETECTION,
            description="Поиск противоречий между источниками.",
            output_schema=_minimal_items_schema("Найденные противоречия."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.AMOUNT_EXTRACTION,
            description="Извлечение денежных сумм и их контекста.",
            output_schema=_minimal_items_schema("Извлечённые суммы."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.DATE_EXTRACTION,
            description="Извлечение дат и их контекста.",
            output_schema=_minimal_items_schema("Извлечённые даты."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.LEGAL_NORM_IDENTIFICATION,
            description="Определение правовых норм, применимых к тексту.",
            output_schema=_minimal_items_schema("Идентифицированные правовые нормы."),
            required_input_fields=["text"],
        ),
        TaskSpec(
            task_type=TaskType.DOCUMENT_SECTION_GENERATION,
            description="Генерация раздела документа по исходным данным.",
            output_schema=_minimal_items_schema("Сгенерированные разделы документа."),
            required_input_fields=["text"],
        ),
    ]
    for spec in specs:
        registry.register(spec)
    return registry
