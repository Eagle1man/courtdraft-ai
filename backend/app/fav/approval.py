"""Загрузка и проверка утверждённой политики EIR (EIR-COST-1.0).

Политика — не настройка, а решение владельца юридического риска. Поэтому
файл утверждения проверяется по хэшу: если содержимое политики изменили,
хэш перестаёт совпадать, и вероятностная линковка обязана отключиться.

Принцип fail-closed: нет файла, битый JSON, несовпадение хэша, чужая роль —
всё это означает «не утверждено», а не «наверное, можно».
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

POLICY_ID = "EIR-COST-1.0"
POLICY_VERSION = "1.0"
OWNER_ROLE = "LEGAL_RISK_OWNER"
APPROVED = "APPROVED"

#: Ключи, из которых считается хэш политики. Порядок не важен (sort_keys),
#: но состав фиксирован: добавление ключа в файл обязано менять хэш.
_HASHED_KEYS = (
    "policy_id",
    "policy_version",
    "cost_policy",
    "deterministic_linking",
    "probabilistic_linking",
)


class ApprovalError(ValueError):
    """Файл утверждения отсутствует или не соответствует схеме."""


class PolicyNotApprovedError(PermissionError):
    """Вероятностная линковка запрещена: политика не утверждена."""


class CostPolicy(BaseModel):
    """Стоимость ошибок склейки и одной проверки человеком.

    Веса заданы владельцем юридического риска: ложная склейка двух событий
    дороже, чем раздельная проверка, потому что её нельзя заметить по
    тексту — оба упоминания остаются на месте, а вывод меняется.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    over_merge_default: float = Field(ge=0)
    over_merge_payment: float = Field(ge=0)
    over_merge_contract: float = Field(ge=0)
    over_merge_obligation: float = Field(ge=0)
    over_merge_court: float = Field(ge=0)
    over_merge_delivery: float = Field(ge=0)
    over_merge_damage: float = Field(ge=0)
    under_merge_default: float = Field(ge=0)
    under_merge_critical: float = Field(ge=0)
    review_cost: float = Field(ge=0)


class PolicyApproval(BaseModel):
    """Проверенная запись об утверждении политики."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    policy_id: str
    policy_version: str
    approval_status: str
    policy_sha256: str
    owner_username: str
    owner_role: str
    approved_at: str
    decision_reference: str
    cost_policy: CostPolicy
    hash_verified: bool

    def probabilistic_allowed(self) -> bool:
        """Разрешена ли вероятностная линковка по этой записи."""
        return (
            self.approval_status == APPROVED
            and self.hash_verified
            and self.owner_role == OWNER_ROLE
            and self.policy_id == POLICY_ID
        )


def policy_core(payload: dict[str, Any]) -> dict[str, Any]:
    """Выделить из файла ту часть, которая покрывается хэшем."""
    return {key: payload[key] for key in _HASHED_KEYS}


def compute_policy_sha256(payload: dict[str, Any]) -> str:
    """Посчитать хэш политики так же, как он считался при утверждении."""
    canonical = json.dumps(policy_core(payload), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_approval(path: Path) -> PolicyApproval:
    """Прочитать файл утверждения и проверить его целостность.

    Хэш несовпавший — не ошибка загрузки: запись читается, но
    ``hash_verified=False``, и вероятностная линковка остаётся выключенной.
    Это позволяет показать человеку, что политику подменили, вместо того
    чтобы молча упасть на старте.
    """
    if not path.exists():
        msg = f"файл утверждения политики не найден: {path}"
        raise ApprovalError(msg)

    try:
        payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        msg = f"файл утверждения политики не читается: {exc.msg}"
        raise ApprovalError(msg) from exc

    missing = [key for key in _HASHED_KEYS if key not in payload]
    if missing:
        msg = f"в файле утверждения нет ключей: {', '.join(missing)}"
        raise ApprovalError(msg)

    approved_by = payload.get("approved_by") or {}
    owner = payload.get("legal_risk_owner") or {}
    cost = payload.get("cost_policy") or {}

    return PolicyApproval(
        policy_id=str(payload.get("policy_id", "")),
        policy_version=str(payload.get("policy_version", "")),
        approval_status=str(payload.get("approval_status", "")),
        policy_sha256=str(payload.get("policy_sha256", "")),
        owner_username=str(owner.get("username", "")),
        owner_role=str(owner.get("role", "")),
        approved_at=str(approved_by.get("approved_at", "")),
        decision_reference=str(approved_by.get("decision_reference", "")),
        cost_policy=CostPolicy.model_validate(cost),
        hash_verified=compute_policy_sha256(payload)
        == str(payload.get("policy_sha256", "")),
    )


def default_approval_path(storage_dir: str | Path) -> Path:
    """Где лежит запись об утверждении при текущем каталоге данных."""
    return Path(storage_dir) / "eir" / f"{POLICY_ID}.approval.json"


def assert_probabilistic_allowed(approval: PolicyApproval | None) -> None:
    """Пропустить вероятностную линковку только при утверждённой политике."""
    if approval is None:
        msg = "вероятностная линковка запрещена: политика не загружена"
        raise PolicyNotApprovedError(msg)
    if not approval.probabilistic_allowed():
        msg = (
            "вероятностная линковка запрещена: "
            f"status={approval.approval_status}, "
            f"hash_verified={approval.hash_verified}, "
            f"role={approval.owner_role}"
        )
        raise PolicyNotApprovedError(msg)
