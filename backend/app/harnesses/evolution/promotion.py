"""Promotion gate (human-reviewed, no auto-promotion)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import EvolutionPolicyError, assert_not_runtime_promotion


def require_human_promotion_decision(decision: Mapping[str, Any] | None) -> None:
    if not decision or not bool(decision.get("approved")):
        raise EvolutionPolicyError("promotion requires explicit human approval")
    if not str(decision.get("reviewed_by") or "").strip():
        raise EvolutionPolicyError("promotion requires reviewer identity")
    if not str(decision.get("artifact_sha256") or "").strip():
        raise EvolutionPolicyError("promotion requires frozen artifact hash")


def promote(*, decision: Mapping[str, Any] | None = None, target: str = "production") -> None:
    assert_not_runtime_promotion(target)
    require_human_promotion_decision(decision)
    # Intentionally unreachable for runtime auto-promotion; kept as explicit gate.
    raise EvolutionPolicyError(
        "promotion workflow not automated; apply reviewed frozen artifact manually"
    )
