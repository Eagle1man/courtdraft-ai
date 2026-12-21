from __future__ import annotations

import pytest

from app.services.ckb.budget import (
    BudgetExhausted,
    BudgetKind,
    BudgetOutcome,
    CkbBudget,
    ExhaustionSeverity,
)


def test_consume_under_limit_tracks_total_and_remaining() -> None:
    budget = CkbBudget(limits={BudgetKind.DOCS: 3, BudgetKind.PAGES: 10})

    used_docs = budget.consume(BudgetKind.DOCS, 2, stage="build")
    used_pages = budget.consume(BudgetKind.PAGES, 4, stage="build")

    assert used_docs == 2
    assert used_pages == 4
    assert budget.consumed(BudgetKind.DOCS) == 2
    assert budget.consumed(BudgetKind.DOCS, stage="build") == 2
    assert budget.remaining(BudgetKind.DOCS) == 1
    assert budget.remaining(BudgetKind.PAGES) == 6


@pytest.mark.parametrize(
    ("kind", "limit", "first", "second"),
    [
        (BudgetKind.DOCS, 2, 2, 1),
        (BudgetKind.PAGES, 10, 10, 1),
        (BudgetKind.CHARS, 100, 60, 41),
        (BudgetKind.LLM_CALLS, 1, 1, 1),
        (BudgetKind.TOKENS, 256, 200, 57),
        (BudgetKind.RESOLVER_ITERATIONS, 3, 3, 1),
        (BudgetKind.WALL_CLOCK_MS, 1500.0, 1000.0, 501.0),
        (BudgetKind.OUTPUT_BYTES, 4096, 4096, 1),
    ],
)
def test_each_limit_raises_machine_readable_exhaustion(
    kind: BudgetKind,
    limit: int | float,
    first: int | float,
    second: int | float,
) -> None:
    budget = CkbBudget(limits={kind: limit})

    budget.consume(kind, first, stage="build")

    with pytest.raises(BudgetExhausted) as exc_info:
        budget.consume(kind, second, stage="build")

    err = exc_info.value
    assert err.kind == kind
    assert err.limit == limit
    assert err.actual == first + second
    assert err.stage == "build"
    assert err.severity == ExhaustionSeverity.HARD
    assert err.outcome == BudgetOutcome.FAILED
    assert err.hard is True
    assert err.to_dict() == {
        "kind": kind.value,
        "limit": limit,
        "actual": first + second,
        "stage": "build",
        "severity": "hard",
        "outcome": "FAILED",
        "hard": True,
    }
    # failed consume must not mutate counters
    assert budget.consumed(kind) == first
    assert budget.consumed(kind, stage="build") == first


def test_soft_exhaustion_maps_to_partial() -> None:
    budget = CkbBudget(
        limits={BudgetKind.LLM_CALLS: 2, BudgetKind.TOKENS: 100},
        soft_kinds={BudgetKind.LLM_CALLS},
    )

    budget.consume(BudgetKind.LLM_CALLS, 2, stage="query")

    with pytest.raises(BudgetExhausted) as exc_info:
        budget.consume(BudgetKind.LLM_CALLS, 1, stage="query")

    err = exc_info.value
    assert err.severity == ExhaustionSeverity.SOFT
    assert err.soft is True
    assert err.hard is False
    assert err.outcome == BudgetOutcome.PARTIAL
    assert err.to_dict()["outcome"] == "PARTIAL"
    assert err.to_dict()["hard"] is False

    # hard limit remains hard
    budget.consume(BudgetKind.TOKENS, 100)
    with pytest.raises(BudgetExhausted) as hard_info:
        budget.consume(BudgetKind.TOKENS, 1)
    assert hard_info.value.outcome == BudgetOutcome.FAILED


def test_stage_limits_are_independent_and_stage_aware() -> None:
    budget = CkbBudget(
        limits={BudgetKind.DOCS: 10},
        stage_limits={
            "build": {BudgetKind.DOCS: 2},
            "query": {BudgetKind.DOCS: 3},
        },
        soft_stage_kinds={"query": {BudgetKind.DOCS}},
    )

    budget.consume(BudgetKind.DOCS, 2, stage="build")
    assert budget.consumed(BudgetKind.DOCS, stage="build") == 2
    assert budget.consumed(BudgetKind.DOCS, stage="query") == 0
    assert budget.consumed(BudgetKind.DOCS) == 2

    with pytest.raises(BudgetExhausted) as build_err:
        budget.consume(BudgetKind.DOCS, 1, stage="build")
    assert build_err.value.stage == "build"
    assert build_err.value.outcome == BudgetOutcome.FAILED

    # query has its own limit and soft severity
    budget.consume(BudgetKind.DOCS, 3, stage="query")
    with pytest.raises(BudgetExhausted) as query_err:
        budget.consume(BudgetKind.DOCS, 1, stage="query")
    assert query_err.value.stage == "query"
    assert query_err.value.outcome == BudgetOutcome.PARTIAL
    assert budget.consumed(BudgetKind.DOCS) == 5


def test_global_limit_applies_across_stages() -> None:
    budget = CkbBudget(
        limits={BudgetKind.LLM_CALLS: 3},
        stage_limits={
            "build": {BudgetKind.LLM_CALLS: 3},
            "query": {BudgetKind.LLM_CALLS: 3},
        },
    )

    budget.consume(BudgetKind.LLM_CALLS, 2, stage="build")
    budget.consume(BudgetKind.LLM_CALLS, 1, stage="query")

    with pytest.raises(BudgetExhausted) as err:
        budget.consume(BudgetKind.LLM_CALLS, 1, stage="query")

    # stage limit would allow (2nd call in query is within stage limit 3), but global is exhausted
    assert err.value.stage == "query"
    assert err.value.limit == 3
    assert err.value.actual == 4


def test_reset_all_clears_usage_and_stages() -> None:
    budget = CkbBudget(limits={BudgetKind.CHARS: 100})
    budget.consume(BudgetKind.CHARS, 40, stage="build")
    budget.consume(BudgetKind.CHARS, 10, stage="query")

    budget.reset()

    assert budget.consumed(BudgetKind.CHARS) == 0
    assert budget.consumed(BudgetKind.CHARS, stage="build") == 0
    assert budget.consumed(BudgetKind.CHARS, stage="query") == 0
    assert budget.remaining(BudgetKind.CHARS) == 100
    # counters can be used again after reset
    budget.consume(BudgetKind.CHARS, 100, stage="build")
    assert budget.remaining(BudgetKind.CHARS) == 0


def test_reset_stage_only_recomputes_global_total() -> None:
    budget = CkbBudget(limits={BudgetKind.TOKENS: 100})
    budget.consume(BudgetKind.TOKENS, 30, stage="build")
    budget.consume(BudgetKind.TOKENS, 50, stage="query")

    budget.reset(stage="build")

    assert budget.consumed(BudgetKind.TOKENS, stage="build") == 0
    assert budget.consumed(BudgetKind.TOKENS, stage="query") == 50
    assert budget.consumed(BudgetKind.TOKENS) == 50
    assert budget.remaining(BudgetKind.TOKENS) == 50


def test_would_exceed_and_check_do_not_mutate_state() -> None:
    budget = CkbBudget(limits={BudgetKind.OUTPUT_BYTES: 10})

    budget.consume(BudgetKind.OUTPUT_BYTES, 8)
    breach = budget.would_exceed(BudgetKind.OUTPUT_BYTES, 3, stage="verify")

    assert isinstance(breach, BudgetExhausted)
    assert breach.actual == 11
    assert budget.consumed(BudgetKind.OUTPUT_BYTES) == 8

    with pytest.raises(BudgetExhausted):
        budget.check(BudgetKind.OUTPUT_BYTES, 3, stage="verify")
    assert budget.consumed(BudgetKind.OUTPUT_BYTES) == 8


def test_snapshot_is_deterministic_and_machine_readable() -> None:
    budget = CkbBudget(
        limits={BudgetKind.DOCS: 5, BudgetKind.PAGES: 20},
        soft_kinds={BudgetKind.PAGES},
        stage_limits={"build": {BudgetKind.DOCS: 2}},
        soft_stage_kinds={"build": {BudgetKind.DOCS}},
    )
    budget.consume(BudgetKind.DOCS, 1, stage="build")
    budget.consume(BudgetKind.PAGES, 3, stage="build")

    snap1 = budget.snapshot()
    snap2 = budget.snapshot()

    assert snap1 == snap2
    assert snap1 == {
        "limits": {"docs": 5, "pages": 20},
        "soft_kinds": ["pages"],
        "stage_limits": {"build": {"docs": 2}},
        "soft_stage_kinds": {"build": ["docs"]},
        "consumed": {"docs": 1, "pages": 3},
        "stages": {"build": {"docs": 1, "pages": 3}},
    }


def test_unlimited_kind_is_not_enforced() -> None:
    budget = CkbBudget(limits={BudgetKind.DOCS: 1})

    budget.consume(BudgetKind.CHARS, 999999, stage="index")
    budget.consume(BudgetKind.CHARS, 1, stage="index")

    assert budget.remaining(BudgetKind.CHARS) is None
    assert budget.consumed(BudgetKind.CHARS) == 1000000


def test_invalid_amounts_are_rejected_without_side_effects() -> None:
    budget = CkbBudget(limits={BudgetKind.DOCS: 2})

    with pytest.raises(ValueError):
        budget.consume(BudgetKind.DOCS, -1)
    with pytest.raises(ValueError):
        budget.consume(BudgetKind.DOCS, 1.5)
    bad_bool: int | float = True  # bool is an int subtype; runtime guard must reject it
    with pytest.raises(TypeError):
        budget.consume(BudgetKind.DOCS, bad_bool)

    assert budget.consumed(BudgetKind.DOCS) == 0
