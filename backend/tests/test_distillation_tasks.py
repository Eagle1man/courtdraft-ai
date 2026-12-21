"""Тесты реестра типов задач CDTP."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.schema import Difficulty, SourceMode, TaskType
from app.distillation.tasks import TaskRegistry, TaskSpec, default_registry


def _created_at() -> datetime:
    return datetime(2026, 1, 1, tzinfo=UTC)


def test_default_registry_contains_all_task_types() -> None:
    registry = default_registry()

    assert set(registry.all_types()) == set(TaskType)
    assert len(registry.all_types()) == 10


def test_get_returns_spec_with_nonempty_output_schema() -> None:
    registry = default_registry()

    for task_type in TaskType:
        spec = registry.get(task_type)
        assert spec.task_type is task_type
        assert spec.output_schema
        assert isinstance(spec.output_schema, dict)


def test_register_duplicate_raises_value_error() -> None:
    registry = TaskRegistry()
    spec = TaskSpec(
        task_type=TaskType.FACT_EXTRACTION,
        description="test",
        output_schema={"type": "object"},
        required_input_fields=[],
    )

    registry.register(spec)

    with pytest.raises(ValueError, match="уже зарегистрирован"):
        registry.register(spec)


def test_get_unknown_type_raises_key_error() -> None:
    registry = TaskRegistry()

    with pytest.raises(KeyError):
        registry.get(TaskType.FACT_EXTRACTION)


def test_build_task_fills_expected_output_schema_from_spec() -> None:
    registry = default_registry()
    spec = registry.get(TaskType.FACT_EXTRACTION)

    task = registry.build_task(
        TaskType.FACT_EXTRACTION,
        task_id="task-1",
        created_at=_created_at(),
        input={"text": "пример текста"},
    )

    assert task.expected_output_schema == spec.output_schema
    assert task.task_type is TaskType.FACT_EXTRACTION


def test_build_task_fails_on_missing_required_input_field() -> None:
    registry = default_registry()

    with pytest.raises(ValueError) as exc_info:
        registry.build_task(
            TaskType.EVENT_LINKING,
            task_id="task-2",
            created_at=_created_at(),
            input={"mention_a": "A"},
        )

    message = str(exc_info.value)
    assert "mention_b" in message
    assert "EVENT_LINKING" in message


def test_all_types_is_deterministic() -> None:
    registry = default_registry()

    assert registry.all_types() == registry.all_types()


def test_event_linking_schema_contains_required_fields() -> None:
    registry = default_registry()
    schema = registry.get(TaskType.EVENT_LINKING).output_schema

    properties = schema.get("properties")
    assert isinstance(properties, dict)
    assert set(properties.keys()) >= {"decision", "reason", "identity_keys"}

    decision = properties["decision"]
    assert isinstance(decision, dict)
    assert decision.get("enum") == [
        "LINK_CONFIRMED",
        "LINK_SEPARATE",
        "LINK_REQUIRES_REVIEW",
        "LINK_UNRESOLVED",
    ]

    reason = properties["reason"]
    assert isinstance(reason, dict)
    assert reason.get("type") == "string"

    identity_keys = properties["identity_keys"]
    assert isinstance(identity_keys, dict)
    assert identity_keys.get("type") == "array"
    assert identity_keys.get("items") == {"type": "string"}


def test_fact_extraction_schema_contains_items_with_source() -> None:
    registry = default_registry()
    schema = registry.get(TaskType.FACT_EXTRACTION).output_schema

    properties = schema.get("properties")
    assert isinstance(properties, dict)
    items = properties.get("items")
    assert isinstance(items, dict)
    item_schema = items.get("items")
    assert isinstance(item_schema, dict)

    item_properties = item_schema.get("properties")
    assert isinstance(item_properties, dict)
    assert set(item_properties.keys()) >= {"fact_type", "value", "source"}

    source = item_properties["source"]
    assert isinstance(source, dict)
    assert source.get("type") == "object"
    source_properties = source.get("properties")
    assert isinstance(source_properties, dict)
    assert set(source_properties.keys()) >= {"start", "end", "quote"}


def test_build_task_preserves_source_mode_and_difficulty() -> None:
    registry = default_registry()

    task = registry.build_task(
        TaskType.DATE_EXTRACTION,
        task_id="task-3",
        created_at=_created_at(),
        input={"text": "01.01.2026"},
        difficulty=Difficulty.HARD,
        source_mode=SourceMode.PUBLIC,
    )

    assert task.difficulty is Difficulty.HARD
    assert task.source_mode is SourceMode.PUBLIC
