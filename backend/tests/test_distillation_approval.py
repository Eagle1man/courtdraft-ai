"""Тесты разрешений владельца на отправку батча учителю."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.distillation.approval import (
    ApprovalRequiredError,
    ApprovalStore,
    TeacherApproval,
    assert_approved,
)
from app.distillation.schema import SourceMode


def _approval(**overrides: object) -> TeacherApproval:
    data: dict[str, object] = {
        "approval_id": "apr-1",
        "approved_by": "owner",
        "role": "admin",
        "source_modes": [SourceMode.SYNTHETIC],
        "max_tasks": 10,
        "max_tokens": 1000,
        "approved_at": datetime(2026, 1, 1, tzinfo=UTC),
        "decision_reference": "DEC-1",
        "note": "",
    }
    data.update(overrides)
    return TeacherApproval.model_validate(data)


def test_covers_allows_matching_mode_and_limits() -> None:
    approval = _approval()

    assert approval.covers(SourceMode.SYNTHETIC, tasks=10, tokens=1000) is True


def test_covers_rejects_foreign_mode() -> None:
    approval = _approval(source_modes=[SourceMode.SYNTHETIC])

    assert approval.covers(SourceMode.PUBLIC, tasks=1, tokens=1) is False


def test_covers_rejects_tasks_over_limit() -> None:
    approval = _approval(max_tasks=5)

    assert approval.covers(SourceMode.SYNTHETIC, tasks=6, tokens=10) is False


def test_covers_rejects_tokens_over_limit() -> None:
    approval = _approval(max_tokens=100)

    assert approval.covers(SourceMode.SYNTHETIC, tasks=1, tokens=101) is False


def test_covers_zero_max_tokens_means_unlimited() -> None:
    approval = _approval(max_tokens=0)

    assert approval.covers(SourceMode.SYNTHETIC, tasks=1, tokens=999_999) is True


def test_append_all_find_round_trip(tmp_path: Path) -> None:
    store = ApprovalStore(tmp_path)
    first = _approval(approval_id="apr-1")
    second = _approval(
        approval_id="apr-2",
        source_modes=[SourceMode.PUBLIC, SourceMode.APPROVED_ANONYMIZED],
        max_tasks=2,
    )

    store.append(first)
    store.append(second)

    assert store.all() == [first, second]
    assert store.find("apr-1") == first
    assert store.find("apr-2") == second
    assert store.find("missing") is None


def test_append_duplicate_approval_id_raises(tmp_path: Path) -> None:
    store = ApprovalStore(tmp_path)
    store.append(_approval(approval_id="apr-dup"))

    with pytest.raises(ValueError, match="approval_id"):
        store.append(_approval(approval_id="apr-dup"))


def test_assert_approved_none_raises() -> None:
    with pytest.raises(ApprovalRequiredError, match="нет разрешения владельца"):
        assert_approved(
            None,
            source_mode=SourceMode.SYNTHETIC,
            tasks=1,
            tokens=10,
        )


def test_assert_approved_reports_reason() -> None:
    approval = _approval(
        source_modes=[SourceMode.SYNTHETIC],
        max_tasks=2,
        max_tokens=100,
    )

    with pytest.raises(ApprovalRequiredError) as exc_info:
        assert_approved(
            approval,
            source_mode=SourceMode.PUBLIC,
            tasks=3,
            tokens=150,
        )

    message = str(exc_info.value)
    assert "режим" in message
    assert "задачи" in message
    assert "токены" in message


def test_active_respects_expires_at(tmp_path: Path) -> None:
    now = datetime(2026, 1, 10, tzinfo=UTC)
    store = ApprovalStore(tmp_path)
    expired = _approval(
        approval_id="apr-expired",
        expires_at=now - timedelta(seconds=1),
    )
    active = _approval(
        approval_id="apr-active",
        expires_at=now + timedelta(days=1),
    )
    perpetual = _approval(approval_id="apr-perpetual", expires_at=None)

    store.append(expired)
    store.append(active)
    store.append(perpetual)

    assert store.active(now) == [active, perpetual]
