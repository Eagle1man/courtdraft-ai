"""Тесты реестра моделей дистилляции."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation.registry.models import (
    ALLOWED_MODEL_TRANSITIONS,
    ModelEvent,
    ModelRecord,
    ModelRegistry,
    ModelStatus,
    can_transition,
)


def _record(**overrides: object) -> ModelRecord:
    data: dict[str, object] = {
        "model_id": "model-1",
        "base_model": "qwen3.5:4b",
        "adapter_path": "/models/adapter-1",
        "dataset_id": "ds-1",
        "dataset_version": "v1",
        "training_config_hash": "hash-1",
        "evaluation_id": "eval-1",
        "status": ModelStatus.STAGING,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "note": "",
    }
    data.update(overrides)
    return ModelRecord.model_validate(data)


def test_register_and_get(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    record = _record()

    registry.register(record)

    assert registry.get("model-1") == record


def test_register_duplicate_model_id_raises(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-dup"))

    with pytest.raises(ValueError, match="model_id"):
        registry.register(_record(model_id="model-dup", base_model="other"))


def test_get_missing_raises_key_error(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)

    with pytest.raises(KeyError):
        registry.get("missing")


def test_staging_to_accepted_allowed_and_event_recorded(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    now = datetime(2026, 1, 2, tzinfo=UTC)

    event = registry.transition(
        "model-1",
        to_status=ModelStatus.ACCEPTED,
        actor="reviewer",
        reason="metrics ok",
        now=now,
    )

    assert event.model_id == "model-1"
    assert event.from_status == ModelStatus.STAGING
    assert event.to_status == ModelStatus.ACCEPTED
    assert event.actor == "reviewer"
    assert event.reason == "metrics ok"
    assert event.created_at == now
    assert registry.get("model-1").status == ModelStatus.ACCEPTED

    models_lines = (tmp_path / "models.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(models_lines) == 1
    stored = json.loads(models_lines[0])
    assert stored["status"] == ModelStatus.STAGING.value


def test_staging_to_rolled_back_forbidden(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))

    with pytest.raises(ValueError, match="Недопустимый переход"):
        registry.transition(
            "model-1",
            to_status=ModelStatus.ROLLED_BACK,
            actor="reviewer",
            reason="nope",
            now=datetime(2026, 1, 2, tzinfo=UTC),
        )

    assert registry.get("model-1").status == ModelStatus.STAGING
    assert registry.events("model-1") == []


def test_accepted_to_rolled_back_allowed(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    registry.transition(
        "model-1",
        to_status=ModelStatus.ACCEPTED,
        actor="reviewer",
        reason="ok",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )

    event = registry.transition(
        "model-1",
        to_status=ModelStatus.ROLLED_BACK,
        actor="owner",
        reason="regression",
        now=datetime(2026, 1, 3, tzinfo=UTC),
    )

    assert event.from_status == ModelStatus.ACCEPTED
    assert event.to_status == ModelStatus.ROLLED_BACK
    assert registry.get("model-1").status == ModelStatus.ROLLED_BACK


def test_events_in_append_order(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    first = registry.transition(
        "model-1",
        to_status=ModelStatus.ACCEPTED,
        actor="reviewer",
        reason="ok",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )
    second = registry.transition(
        "model-1",
        to_status=ModelStatus.ROLLED_BACK,
        actor="owner",
        reason="regression",
        now=datetime(2026, 1, 3, tzinfo=UTC),
    )

    events = registry.events("model-1")

    assert events == [first, second]
    assert [event.to_status for event in events] == [
        ModelStatus.ACCEPTED,
        ModelStatus.ROLLED_BACK,
    ]


def test_production_model_returns_accepted(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    registry.register(_record(model_id="model-2", base_model="other"))
    registry.transition(
        "model-1",
        to_status=ModelStatus.REJECTED,
        actor="reviewer",
        reason="bad",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )
    registry.transition(
        "model-2",
        to_status=ModelStatus.ACCEPTED,
        actor="reviewer",
        reason="good",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )

    production = registry.production_model()

    assert production is not None
    assert production.model_id == "model-2"
    assert production.status == ModelStatus.ACCEPTED


def test_two_accepted_production_model_raises(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    registry.register(_record(model_id="model-2"))
    now = datetime(2026, 1, 2, tzinfo=UTC)
    registry.transition("model-1", to_status=ModelStatus.ACCEPTED, actor="r", reason="ok", now=now)
    registry.transition("model-2", to_status=ModelStatus.ACCEPTED, actor="r", reason="ok", now=now)

    with pytest.raises(ValueError, match="Неоднозначность"):
        registry.production_model()


def test_rollback_equivalent_to_rolled_back_transition(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    registry.transition(
        "model-1",
        to_status=ModelStatus.ACCEPTED,
        actor="reviewer",
        reason="ok",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )

    event = registry.rollback(
        "model-1",
        actor="owner",
        reason="incident",
        now=datetime(2026, 1, 3, tzinfo=UTC),
    )

    assert isinstance(event, ModelEvent)
    assert event.from_status == ModelStatus.ACCEPTED
    assert event.to_status == ModelStatus.ROLLED_BACK
    assert registry.get("model-1").status == ModelStatus.ROLLED_BACK


def test_list_by_status_filters(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    registry.register(_record(model_id="model-1"))
    registry.register(_record(model_id="model-2"))
    registry.register(_record(model_id="model-3"))
    registry.transition(
        "model-2",
        to_status=ModelStatus.ACCEPTED,
        actor="reviewer",
        reason="ok",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )
    registry.transition(
        "model-3",
        to_status=ModelStatus.REJECTED,
        actor="reviewer",
        reason="bad",
        now=datetime(2026, 1, 2, tzinfo=UTC),
    )

    staging = registry.list_by_status(ModelStatus.STAGING)
    accepted = registry.list_by_status(ModelStatus.ACCEPTED)
    rejected = registry.list_by_status(ModelStatus.REJECTED)

    assert [item.model_id for item in staging] == ["model-1"]
    assert [item.model_id for item in accepted] == ["model-2"]
    assert [item.model_id for item in rejected] == ["model-3"]


def test_can_transition_and_allowed_map_cover_terminal_statuses() -> None:
    assert can_transition(ModelStatus.STAGING, ModelStatus.ACCEPTED) is True
    assert can_transition(ModelStatus.STAGING, ModelStatus.REJECTED) is True
    assert can_transition(ModelStatus.STAGING, ModelStatus.ROLLED_BACK) is False
    assert can_transition(ModelStatus.ACCEPTED, ModelStatus.ROLLED_BACK) is True
    assert can_transition(ModelStatus.REJECTED, ModelStatus.ACCEPTED) is False
    assert ALLOWED_MODEL_TRANSITIONS[ModelStatus.REJECTED] == frozenset()
    assert ALLOWED_MODEL_TRANSITIONS[ModelStatus.ROLLED_BACK] == frozenset()
