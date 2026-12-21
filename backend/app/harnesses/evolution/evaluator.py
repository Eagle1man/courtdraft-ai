"""Candidate evaluation wrapper (offline scaffold).

Delegates to hard-gate evaluation; does not promote candidates.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.harnesses.evaluation import RunArtifacts, compare_abc

from . import EvolutionPolicyError


def evaluate_candidates(
    runs: list[RunArtifacts],
    *,
    quality_weights: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    if not runs:
        raise EvolutionPolicyError("no runs provided for evaluation")
    verdicts = compare_abc(runs, quality_weights=quality_weights)
    promotable = [rid for rid, v in verdicts.items() if v.safety_passed and v.comparable]
    return {
        "verdicts": verdicts,
        "promotion_candidates_after_safety": promotable,
        "auto_promotion": False,
        "note": "human review and frozen artifact required before any production use",
    }
