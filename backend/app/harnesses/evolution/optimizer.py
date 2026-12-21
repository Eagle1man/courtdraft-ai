"""Harness evolution loop scaffold (offline only).

This module does not run in production, does not call external optimizers by
default, and does not auto-promote candidates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import EvolutionPolicyError, assert_evolution_offline


@dataclass(slots=True)
class EvolutionCyclePlan:
    capability_id: str
    model_profile: str
    baseline_harness_id: str
    steps: list[str] = field(default_factory=lambda: [
        "select capability/profile",
        "run champion on dev set",
        "collect traces and errors",
        "group root causes",
        "form one controlled hypothesis",
        "build candidate in sandbox",
        "run tests/benchmarks",
        "compare champion vs candidate",
        "apply hard safety gates",
        "require human review for promotion or rollback",
        "record metrics/cost/latency/memory/decision",
    ])


def plan_cycle(
    settings: Any,
    capability_id: str,
    model_profile: str,
    baseline_harness_id: str,
) -> EvolutionCyclePlan:
    assert_evolution_offline(settings)
    return EvolutionCyclePlan(
        capability_id=capability_id,
        model_profile=model_profile,
        baseline_harness_id=baseline_harness_id,
    )


def run_cycle(*args: Any, **kwargs: Any) -> None:
    raise EvolutionPolicyError(
        "automated evolution cycle is not enabled; "
        "use offline planning/evaluation with human review"
    )
