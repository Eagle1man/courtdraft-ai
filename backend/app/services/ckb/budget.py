"""Performance/resource budget enforcement for CKB build/query flows.

This module is intentionally side-effect free: no clocks, no IO, no config reads.
Callers record measured usage and decide how to handle BudgetExhausted.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class BudgetKind(StrEnum):
    """Machine-readable resource kinds constrained by CKB budgets."""

    DOCS = "docs"
    PAGES = "pages"
    CHARS = "chars"
    LLM_CALLS = "llm_calls"
    TOKENS = "tokens"
    RESOLVER_ITERATIONS = "resolver_iterations"
    WALL_CLOCK_MS = "wall_clock_ms"
    OUTPUT_BYTES = "output_bytes"


class ExhaustionSeverity(StrEnum):
    """How a budget breach should be surfaced by the caller."""

    SOFT = "soft"  # caller should degrade to PARTIAL
    HARD = "hard"  # caller should fail as FAILED


class BudgetOutcome(StrEnum):
    """Canonical outcome mapping for budget exhaustion."""

    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


_DEFAULT_HARD_KINDS: frozenset[BudgetKind] = frozenset(BudgetKind)


def _normalize_amount(kind: BudgetKind, amount: int | float) -> int | float:
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        raise TypeError(f"amount for {kind.value} must be a number, got {type(amount).__name__}")
    if amount < 0:
        raise ValueError(f"amount for {kind.value} cannot be negative: {amount!r}")
    if kind == BudgetKind.WALL_CLOCK_MS:
        return float(amount)
    if isinstance(amount, float):
        if not amount.is_integer():
            raise ValueError(f"amount for {kind.value} must be an integer, got {amount!r}")
        return int(amount)
    return int(amount)


def _normalize_limit(kind: BudgetKind, limit: int | float) -> int | float:
    normalized = _normalize_amount(kind, limit)
    return normalized


@dataclass(frozen=True, slots=True)
class BudgetLimit:
    """A single budget limit with deterministic exhaustion semantics."""

    kind: BudgetKind
    limit: int | float
    severity: ExhaustionSeverity = ExhaustionSeverity.HARD

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", BudgetKind(self.kind))
        object.__setattr__(self, "severity", ExhaustionSeverity(self.severity))
        object.__setattr__(self, "limit", _normalize_limit(self.kind, self.limit))

    @property
    def outcome(self) -> BudgetOutcome:
        return (
            BudgetOutcome.PARTIAL
            if self.severity == ExhaustionSeverity.SOFT
            else BudgetOutcome.FAILED
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "limit": self.limit,
            "severity": self.severity.value,
            "outcome": self.outcome.value,
        }


class BudgetExhausted(Exception):  # noqa: N818 - task-specified public name
    """Machine-readable budget exhaustion signal.

    The caller controls the effect: soft exhaustion maps to PARTIAL, hard to FAILED.
    """

    def __init__(
        self,
        *,
        kind: BudgetKind,
        limit: int | float,
        actual: int | float,
        stage: str | None,
        severity: ExhaustionSeverity,
    ) -> None:
        self.kind = BudgetKind(kind)
        self.limit = limit
        self.actual = actual
        self.stage = stage
        self.severity = ExhaustionSeverity(severity)
        super().__init__(self._format_message())

    @property
    def outcome(self) -> BudgetOutcome:
        return (
            BudgetOutcome.PARTIAL
            if self.severity == ExhaustionSeverity.SOFT
            else BudgetOutcome.FAILED
        )

    @property
    def hard(self) -> bool:
        return self.severity == ExhaustionSeverity.HARD

    @property
    def soft(self) -> bool:
        return self.severity == ExhaustionSeverity.SOFT

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "limit": self.limit,
            "actual": self.actual,
            "stage": self.stage,
            "severity": self.severity.value,
            "outcome": self.outcome.value,
            "hard": self.hard,
        }

    def _format_message(self) -> str:
        where = f" at stage {self.stage!r}" if self.stage else ""
        return (
            f"CKB budget exhausted{where}: {self.kind.value} actual={self.actual!r} "
            f"exceeds limit={self.limit!r} ({self.severity.value} -> {self.outcome.value})"
        )


@dataclass
class _UsageBucket:
    consumed: dict[BudgetKind, int | float] = field(default_factory=dict)

    def get(self, kind: BudgetKind) -> int | float:
        return self.consumed.get(kind, 0.0 if kind == BudgetKind.WALL_CLOCK_MS else 0)

    def add(self, kind: BudgetKind, amount: int | float) -> int | float:
        new_value = self.get(kind) + amount
        # Keep ints as ints for count-like kinds.
        new_value = float(new_value) if kind == BudgetKind.WALL_CLOCK_MS else int(new_value)
        self.consumed[kind] = new_value
        return new_value

    def set(self, kind: BudgetKind, value: int | float) -> None:
        self.consumed[kind] = float(value) if kind == BudgetKind.WALL_CLOCK_MS else int(value)

    def clear(self) -> None:
        self.consumed.clear()

    def snapshot(self) -> dict[str, int | float]:
        return {
            kind.value: self.consumed[kind]
            for kind in sorted(self.consumed, key=lambda k: k.value)
        }


def _normalize_limits(
    limits: Mapping[BudgetKind | str, int | float] | None,
) -> dict[BudgetKind, int | float]:
    normalized: dict[BudgetKind, int | float] = {}
    if not limits:
        return normalized
    for raw_kind, raw_limit in limits.items():
        kind = BudgetKind(raw_kind)
        normalized[kind] = _normalize_limit(kind, raw_limit)
    return normalized


def _normalize_soft_kinds(soft_kinds: set[BudgetKind | str] | None) -> set[BudgetKind]:
    if not soft_kinds:
        return set()
    return {BudgetKind(kind) for kind in soft_kinds}


class CkbBudget:
    """Track CKB resource consumption against deterministic limits.

    - Limits are optional per kind; omitted kinds are unlimited.
    - Consumption is tracked globally and per stage.
    - Stage-specific limits (if provided) are checked in addition to global limits.
    - No side effects: caller provides amounts (including wall-clock milliseconds).
    """

    def __init__(
        self,
        *,
        limits: Mapping[BudgetKind | str, int | float] | None = None,
        soft_kinds: set[BudgetKind | str] | None = None,
        stage_limits: Mapping[str, Mapping[BudgetKind | str, int | float]] | None = None,
        soft_stage_kinds: Mapping[str, set[BudgetKind | str]] | None = None,
    ) -> None:
        self._limits = _normalize_limits(limits)
        self._soft_kinds = _normalize_soft_kinds(soft_kinds)
        self._stage_limits: dict[str, dict[BudgetKind, int | float]] = {
            str(stage): _normalize_limits(stage_map)
            for stage, stage_map in (stage_limits or {}).items()
        }
        self._soft_stage_kinds: dict[str, set[BudgetKind]] = {
            str(stage): _normalize_soft_kinds(kinds)
            for stage, kinds in (soft_stage_kinds or {}).items()
        }
        self._total = _UsageBucket()
        self._stages: dict[str, _UsageBucket] = {}

    @property
    def limits(self) -> dict[BudgetKind, int | float]:
        return dict(self._limits)

    @property
    def stage_limits(self) -> dict[str, dict[BudgetKind, int | float]]:
        return {stage: dict(values) for stage, values in self._stage_limits.items()}

    def severity_for(self, kind: BudgetKind, *, stage: str | None = None) -> ExhaustionSeverity:
        kind = BudgetKind(kind)
        if stage is not None and kind in self._soft_stage_kinds.get(stage, set()):
            return ExhaustionSeverity.SOFT
        if kind in self._soft_kinds:
            return ExhaustionSeverity.SOFT
        return ExhaustionSeverity.HARD

    def consumed(self, kind: BudgetKind | str, *, stage: str | None = None) -> int | float:
        normalized_kind = BudgetKind(kind)
        if stage is None:
            return self._total.get(normalized_kind)
        bucket = self._stages.get(stage)
        if bucket is None:
            return 0.0 if normalized_kind == BudgetKind.WALL_CLOCK_MS else 0
        return bucket.get(normalized_kind)

    def remaining(self, kind: BudgetKind | str, *, stage: str | None = None) -> int | float | None:
        """Return remaining budget for the selected scope, or None when unlimited.

        When stage is provided, returns the most restrictive remaining value across
        the stage-specific limit (if any) and the global limit (if any).
        """
        normalized_kind = BudgetKind(kind)
        candidates: list[int | float] = []

        if stage is not None:
            stage_limit = self._stage_limits.get(stage, {}).get(normalized_kind)
            if stage_limit is not None:
                candidates.append(stage_limit - self.consumed(normalized_kind, stage=stage))

        global_limit = self._limits.get(normalized_kind)
        if global_limit is not None:
            candidates.append(global_limit - self.consumed(normalized_kind))

        if not candidates:
            return None
        # Smallest remaining is the binding constraint.
        remaining = min(candidates)
        if normalized_kind != BudgetKind.WALL_CLOCK_MS:
            return int(remaining)
        return float(remaining)

    def would_exceed(
        self,
        kind: BudgetKind | str,
        amount: int | float = 0,
        *,
        stage: str | None = None,
    ) -> BudgetExhausted | None:
        normalized_kind = BudgetKind(kind)
        normalized_amount = _normalize_amount(normalized_kind, amount)
        projected_global = self._total.get(normalized_kind) + normalized_amount

        if stage is not None:
            stage_bucket = self._stages.get(stage)
            stage_current = (
                stage_bucket.get(normalized_kind)
                if stage_bucket is not None
                else self._zero(normalized_kind)
            )
            projected_stage = stage_current + normalized_amount
            stage_limit = self._stage_limits.get(stage, {}).get(normalized_kind)
            if stage_limit is not None and projected_stage > stage_limit:
                return BudgetExhausted(
                    kind=normalized_kind,
                    limit=stage_limit,
                    actual=projected_stage,
                    stage=stage,
                    severity=self.severity_for(normalized_kind, stage=stage),
                )

        global_limit = self._limits.get(normalized_kind)
        if global_limit is not None and projected_global > global_limit:
            return BudgetExhausted(
                kind=normalized_kind,
                limit=global_limit,
                actual=projected_global,
                stage=stage,
                severity=self.severity_for(normalized_kind, stage=stage),
            )
        return None

    def check(
        self,
        kind: BudgetKind | str,
        amount: int | float = 0,
        *,
        stage: str | None = None,
    ) -> None:
        """Raise BudgetExhausted if adding amount would exceed a configured limit."""
        breach = self.would_exceed(kind, amount, stage=stage)
        if breach is not None:
            raise breach

    def consume(
        self,
        kind: BudgetKind | str,
        amount: int | float = 1,
        *,
        stage: str | None = None,
    ) -> int | float:
        """Record usage and raise BudgetExhausted before mutating state on breach.

        The check happens before any counters are updated, so a failed consume does
        not partially apply usage.
        """
        normalized_kind = BudgetKind(kind)
        normalized_amount = _normalize_amount(normalized_kind, amount)
        self.check(normalized_kind, normalized_amount, stage=stage)

        new_total = self._total.add(normalized_kind, normalized_amount)
        if stage is not None:
            bucket = self._stages.setdefault(stage, _UsageBucket())
            bucket.add(normalized_kind, normalized_amount)
        return new_total

    def snapshot(self) -> dict[str, object]:
        """Return a deterministic, JSON-friendly view of limits and usage."""
        stages = {
            stage: self._stages[stage].snapshot()
            for stage in sorted(self._stages)
        }
        return {
            "limits": {
                kind.value: self._limits[kind]
                for kind in sorted(self._limits, key=lambda k: k.value)
            },
            "soft_kinds": [
                kind.value for kind in sorted(self._soft_kinds, key=lambda k: k.value)
            ],
            "stage_limits": {
                stage: {
                    kind.value: limits[kind]
                    for kind in sorted(limits, key=lambda k: k.value)
                }
                for stage, limits in sorted(self._stage_limits.items())
            },
            "soft_stage_kinds": {
                stage: [kind.value for kind in sorted(kinds, key=lambda k: k.value)]
                for stage, kinds in sorted(self._soft_stage_kinds.items())
                if kinds
            },
            "consumed": self._total.snapshot(),
            "stages": stages,
        }

    def reset(self, *, stage: str | None = None) -> None:
        """Reset usage counters.

        - reset() clears all usage (global and all stages).
        - reset(stage="...") clears only that stage's counters and recomputes globals
          from the remaining stages.
        """
        if stage is None:
            self._total.clear()
            self._stages.clear()
            return

        self._stages.pop(stage, None)
        self._recompute_total()

    def _recompute_total(self) -> None:
        self._total.clear()
        for bucket in self._stages.values():
            for kind, value in bucket.consumed.items():
                self._total.add(kind, value)

    @staticmethod
    def _zero(kind: BudgetKind) -> int | float:
        return 0.0 if kind == BudgetKind.WALL_CLOCK_MS else 0
