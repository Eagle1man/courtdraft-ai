"""Политика не становится утверждённой «по факту наличия файла».

Проверяется главное: хэш покрывает содержание политики, и подмена весов
(например, снижение стоимости ложной склейки) выключает вероятностную
линковку, а не проходит незамеченной.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.fav.approval import (
    POLICY_ID,
    ApprovalError,
    PolicyNotApprovedError,
    assert_probabilistic_allowed,
    compute_policy_sha256,
    default_approval_path,
    load_approval,
)

COST = {
    "over_merge_default": 10,
    "over_merge_payment": 20,
    "over_merge_contract": 20,
    "over_merge_obligation": 20,
    "over_merge_court": 20,
    "over_merge_delivery": 15,
    "over_merge_damage": 20,
    "under_merge_default": 1,
    "under_merge_critical": 2,
    "review_cost": 2,
}


def _payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "policy_id": POLICY_ID,
        "policy_version": "1.0",
        "approval_status": "APPROVED",
        "cost_policy": dict(COST),
        "deterministic_linking": {"enabled": True},
        "probabilistic_linking": {"enabled": True, "require_approval": True},
        "legal_risk_owner": {
            "user_id": "47ddb9f7-12da-4432-a7eb-7ce3e57c7b2e",
            "username": "Diorlov",
            "role": "LEGAL_RISK_OWNER",
        },
        "approved_by": {
            "username": "Diorlov",
            "approved_at": "2026-11-30T20:25:53+00:00",
            "decision_reference": "Явное подтверждение владельца Diorlov, 2026-11-30",
        },
    }
    payload.update(overrides)
    payload["policy_sha256"] = compute_policy_sha256(payload)
    return payload


def _write(tmp_path: Path, payload: dict[str, object]) -> Path:
    path = tmp_path / "approval.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_approved_policy_allows_probabilistic_linking(tmp_path: Path) -> None:
    approval = load_approval(_write(tmp_path, _payload()))
    assert approval.hash_verified is True
    assert approval.probabilistic_allowed() is True


def test_tampered_cost_policy_breaks_hash(tmp_path: Path) -> None:
    payload = _payload()
    cost = dict(COST)
    cost["over_merge_default"] = 0
    payload["cost_policy"] = cost
    approval = load_approval(_write(tmp_path, payload))
    assert approval.hash_verified is False
    assert approval.probabilistic_allowed() is False


def test_pending_policy_is_not_allowed(tmp_path: Path) -> None:
    approval = load_approval(_write(tmp_path, _payload(approval_status="PENDING")))
    assert approval.probabilistic_allowed() is False


def test_foreign_role_is_not_allowed(tmp_path: Path) -> None:
    owner = {"username": "someone", "role": "ASSISTANT"}
    approval = load_approval(_write(tmp_path, _payload(legal_risk_owner=owner)))
    assert approval.probabilistic_allowed() is False


def test_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ApprovalError, match="не найден"):
        load_approval(tmp_path / "absent.json")


def test_missing_hashed_key_is_an_error(tmp_path: Path) -> None:
    payload = _payload()
    del payload["cost_policy"]
    with pytest.raises(ApprovalError, match="cost_policy"):
        load_approval(_write(tmp_path, payload))


def test_negative_cost_is_rejected(tmp_path: Path) -> None:
    cost = dict(COST)
    cost["review_cost"] = -1
    with pytest.raises(ValidationError):
        load_approval(_write(tmp_path, _payload(cost_policy=cost)))


def test_decision_reference_survives(tmp_path: Path) -> None:
    approval = load_approval(_write(tmp_path, _payload()))
    assert "Diorlov" in approval.decision_reference
    assert "\ufffd" not in approval.decision_reference


def test_assert_blocks_without_policy() -> None:
    with pytest.raises(PolicyNotApprovedError):
        assert_probabilistic_allowed(None)


def test_assert_blocks_pending_policy(tmp_path: Path) -> None:
    approval = load_approval(_write(tmp_path, _payload(approval_status="PENDING")))
    with pytest.raises(PolicyNotApprovedError):
        assert_probabilistic_allowed(approval)


def test_assert_passes_for_approved_policy(tmp_path: Path) -> None:
    approval = load_approval(_write(tmp_path, _payload()))
    assert_probabilistic_allowed(approval)


def test_default_path_is_under_storage_dir(tmp_path: Path) -> None:
    path = default_approval_path(tmp_path)
    assert path.name == "EIR-COST-1.0.approval.json"
    assert path.parent.name == "eir"
