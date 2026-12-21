"""Проверки стража политики данных перед отправкой учителю."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.config import TeacherDataPolicy
from app.distillation.policy import (
    DataPolicyViolation,
    as_anonymized_copy,
    assert_sendable,
    audit_line,
)
from app.distillation.schema import SourceMode, TaskRecord, TaskType


def _task(
    *,
    source_mode: SourceMode = SourceMode.SYNTHETIC,
    task_id: str = "task-1",
    task_type: TaskType = TaskType.FACT_EXTRACTION,
    input_data: dict[str, object] | None = None,
) -> TaskRecord:
    return TaskRecord(
        task_id=task_id,
        task_type=task_type,
        source_mode=source_mode,
        input={} if input_data is None else input_data,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_synthetic_allowed_by_synthetic_policy() -> None:
    task = _task(source_mode=SourceMode.SYNTHETIC)
    policy = TeacherDataPolicy(mode=SourceMode.SYNTHETIC)

    assert_sendable(task, policy)


def test_public_forbidden_under_synthetic_policy() -> None:
    task = _task(source_mode=SourceMode.PUBLIC)
    policy = TeacherDataPolicy(mode=SourceMode.SYNTHETIC)

    with pytest.raises(DataPolicyViolation) as exc_info:
        assert_sendable(task, policy)

    message = str(exc_info.value)
    assert "PUBLIC" in message
    assert "SYNTHETIC" in message


def test_public_allowed_when_policy_permits() -> None:
    task = _task(source_mode=SourceMode.PUBLIC)
    policy = TeacherDataPolicy(
        mode=SourceMode.PUBLIC,
        allow_public_data=True,
    )

    assert_sendable(task, policy)


def test_public_forbidden_when_public_flag_disabled() -> None:
    task = _task(source_mode=SourceMode.PUBLIC)
    policy = TeacherDataPolicy(
        mode=SourceMode.PUBLIC,
        allow_public_data=False,
    )

    with pytest.raises(DataPolicyViolation):
        assert_sendable(task, policy)


def test_anonymized_without_approval_forbidden() -> None:
    task = _task(source_mode=SourceMode.APPROVED_ANONYMIZED)
    policy = TeacherDataPolicy(
        mode=SourceMode.APPROVED_ANONYMIZED,
        allow_anonymized_case_data=True,
        require_explicit_approval=True,
    )

    with pytest.raises(DataPolicyViolation):
        assert_sendable(task, policy, has_approval=False)


def test_anonymized_with_approval_allowed() -> None:
    task = _task(source_mode=SourceMode.APPROVED_ANONYMIZED)
    policy = TeacherDataPolicy(
        mode=SourceMode.APPROVED_ANONYMIZED,
        allow_anonymized_case_data=True,
        require_explicit_approval=True,
    )

    assert_sendable(task, policy, has_approval=True)


def test_real_case_data_always_forbidden() -> None:
    task = _task(source_mode=SourceMode.SYNTHETIC)
    policy = TeacherDataPolicy(allow_real_case_data=True)

    with pytest.raises(DataPolicyViolation) as exc_info:
        assert_sendable(task, policy)

    assert "реальные материалы дела не отправляются" in str(exc_info.value)


def test_anonymized_copy_sets_synthetic_and_preserves_identity() -> None:
    task = _task(
        task_id="task-42",
        task_type=TaskType.DATE_EXTRACTION,
        source_mode=SourceMode.PUBLIC,
        input_data={"text": "исходный текст"},
    )
    policy = TeacherDataPolicy(mode=SourceMode.PUBLIC, allow_public_data=True)

    redacted = as_anonymized_copy(task, policy, anonymized=True)

    assert redacted.source_mode is SourceMode.SYNTHETIC
    assert redacted.task_id == "task-42"
    assert redacted.task_type is TaskType.DATE_EXTRACTION
    assert redacted.input["policy_mode"] == "PUBLIC"
    assert redacted.input["text"] == "исходный текст"
    assert task.source_mode is SourceMode.PUBLIC


def test_anonymized_copy_requires_confirmation() -> None:
    """Перемаркировка без подтверждения обезличивания — обход политики."""
    task = _task(
        task_id="task-43",
        task_type=TaskType.DATE_EXTRACTION,
        source_mode=SourceMode.APPROVED_ANONYMIZED,
        input_data={"text": "материал"},
    )
    policy = TeacherDataPolicy(
        mode=SourceMode.APPROVED_ANONYMIZED,
        allow_anonymized_case_data=True,
    )

    with pytest.raises(DataPolicyViolation):
        as_anonymized_copy(task, policy, anonymized=False)


def test_audit_line_does_not_contain_input_content() -> None:
    secret = "СЕКРЕТ_МАТЕРИАЛА_ДЕЛА"
    task = _task(
        task_id="task-audit",
        source_mode=SourceMode.PUBLIC,
        input_data={"text": secret, "nested": {"value": secret}},
    )
    policy = TeacherDataPolicy(mode=SourceMode.PUBLIC, allow_public_data=True)

    line = audit_line(task, policy, allowed=True)

    assert secret not in line
    assert "task_id=task-audit" in line
    assert "task_type=FACT_EXTRACTION" in line
    assert "source_mode=PUBLIC" in line
    assert "allowed=true" in line


def test_data_policy_violation_is_permission_error() -> None:
    assert issubclass(DataPolicyViolation, PermissionError)
