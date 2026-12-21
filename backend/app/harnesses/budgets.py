"""Measured token budgets and evidence selection.

Budgets are computed with the target model's tokenizer, never from character
counts or an advertised context window. If a counter is unavailable the caller
must fail closed rather than guess.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol


class TokenCounter(Protocol):
    def count_tokens(self, text: str) -> int: ...


class BudgetError(ValueError):
    pass


class BudgetMeasurementError(BudgetError):
    pass


class BudgetExceededError(BudgetError):
    pass


@dataclass(frozen=True, slots=True)
class TokenBudget:
    max_context_tokens: int
    max_output_tokens: int
    system_tokens: int = 0
    instruction_tokens: int = 0
    schema_tokens: int = 0
    safety_margin_tokens: int = 0

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.max_context_tokens <= 0:
            errors.append("max_context_tokens must be > 0")
        if self.max_output_tokens <= 0:
            errors.append("max_output_tokens must be > 0")
        if self.max_output_tokens >= self.max_context_tokens:
            errors.append("max_output_tokens must be < max_context_tokens")
        if min(
            self.system_tokens,
            self.instruction_tokens,
            self.schema_tokens,
            self.safety_margin_tokens,
        ) < 0:
            errors.append("reserved token counts cannot be negative")
        return errors

    @property
    def available_input_tokens(self) -> int:
        return (
            self.max_context_tokens
            - self.max_output_tokens
            - self.system_tokens
            - self.instruction_tokens
            - self.schema_tokens
            - self.safety_margin_tokens
        )

    @property
    def reserved_tokens(self) -> int:
        return self.max_context_tokens - self.available_input_tokens

    def assert_fits(self, input_tokens: int) -> None:
        if input_tokens < 0:
            raise BudgetError("input_tokens cannot be negative")
        if input_tokens > self.available_input_tokens:
            raise BudgetExceededError(
                f"input needs {input_tokens} tokens, budget allows "
                f"{self.available_input_tokens}"
            )

    def plan(
        self,
        items: Sequence[BudgetItem],
        *,
        separator_tokens: int = 0,
    ) -> BudgetPlan:
        """Select evidence items without silently dropping the rest."""

        if separator_tokens < 0:
            raise BudgetError("separator_tokens cannot be negative")
        remaining = self.available_input_tokens
        selected: list[BudgetItem] = []
        dropped: list[BudgetItem] = []

        # Must-include items are placed first and fail loudly if they do not fit.
        ordered = sorted(
            enumerate(items),
            key=lambda pair: (not pair[1].must_include, -pair[1].score, pair[0]),
        )
        for _, item in ordered:
            cost = item.tokens + (separator_tokens if selected else 0)
            if item.tokens < 0:
                raise BudgetError(f"item {item.item_id!r} has negative token count")
            if cost <= remaining:
                selected.append(item)
                remaining -= cost
            elif item.must_include:
                raise BudgetExceededError(
                    f"must-include evidence {item.item_id!r} needs {cost} tokens, "
                    f"only {remaining} remain"
                )
            else:
                dropped.append(item)

        # Keep the caller's evidence order stable after selection.
        order = {item.item_id: idx for idx, item in enumerate(items)}
        selected.sort(key=lambda item: order.get(item.item_id, 0))
        used = sum(item.tokens for item in selected) + separator_tokens * max(
            0, len(selected) - 1
        )
        return BudgetPlan(
            selected=selected,
            dropped=dropped,
            used_tokens=used,
            remaining_tokens=self.available_input_tokens - used,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_context_tokens": self.max_context_tokens,
            "max_output_tokens": self.max_output_tokens,
            "system_tokens": self.system_tokens,
            "instruction_tokens": self.instruction_tokens,
            "schema_tokens": self.schema_tokens,
            "safety_margin_tokens": self.safety_margin_tokens,
            "available_input_tokens": self.available_input_tokens,
        }


@dataclass(frozen=True, slots=True)
class BudgetItem:
    item_id: str
    text: str
    tokens: int
    score: float = 0.0
    must_include: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class BudgetPlan:
    selected: list[BudgetItem]
    dropped: list[BudgetItem]
    used_tokens: int
    remaining_tokens: int

    @property
    def dropped_ids(self) -> list[str]:
        return [item.item_id for item in self.dropped]

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected": [item.item_id for item in self.selected],
            "dropped": [item.item_id for item in self.dropped],
            "used_tokens": self.used_tokens,
            "remaining_tokens": self.remaining_tokens,
        }


def measure_token_budget(
    counter: TokenCounter,
    *,
    max_context_tokens: int,
    max_output_tokens: int,
    system_prompt: str = "",
    instructions: str = "",
    schema: str = "",
    safety_margin_ratio: float = 0.1,
) -> TokenBudget:
    """Measure every reservation with the model tokenizer.

    The context window is not the working budget. System prompt, instructions,
    schema, expected output and a safety margin are subtracted first.
    """

    if max_context_tokens <= 0:
        raise BudgetMeasurementError("max_context_tokens must be measured and > 0")
    if max_output_tokens <= 0:
        raise BudgetMeasurementError("max_output_tokens must be measured and > 0")
    if max_output_tokens >= max_context_tokens:
        raise BudgetMeasurementError("max_output_tokens must be < max_context_tokens")
    if not 0.0 <= safety_margin_ratio < 1.0:
        raise BudgetMeasurementError("safety_margin_ratio must be within [0, 1)")

    system_tokens = _count(counter, system_prompt, "system_prompt")
    instruction_tokens = _count(counter, instructions, "instructions")
    schema_tokens = _count(counter, schema, "schema")
    safety_margin_tokens = math.ceil(max_context_tokens * safety_margin_ratio)

    budget = TokenBudget(
        max_context_tokens=max_context_tokens,
        max_output_tokens=max_output_tokens,
        system_tokens=system_tokens,
        instruction_tokens=instruction_tokens,
        schema_tokens=schema_tokens,
        safety_margin_tokens=safety_margin_tokens,
    )
    errors = budget.validate()
    if errors:
        raise BudgetMeasurementError("; ".join(errors))
    if budget.available_input_tokens <= 0:
        raise BudgetMeasurementError(
            "no input budget after reserving output/system/instructions/schema/margin: "
            f"{budget.to_dict()}"
        )
    return budget


def make_budget_items(
    counter: TokenCounter,
    passages: Sequence[dict[str, Any]],
    *,
    id_key: str = "evidence_ref_id",
    text_key: str = "text",
    score_key: str = "score",
    must_include_ids: Sequence[str] = (),
) -> list[BudgetItem]:
    must = set(must_include_ids)
    items: list[BudgetItem] = []
    for idx, passage in enumerate(passages):
        item_id = str(passage.get(id_key) or f"passage-{idx}")
        text = str(passage.get(text_key) or "")
        items.append(
            BudgetItem(
                item_id=item_id,
                text=text,
                tokens=_count(counter, text, f"passage:{item_id}"),
                score=float(passage.get(score_key) or 0.0),
                must_include=item_id in must,
                metadata={k: v for k, v in passage.items() if k not in {text_key}},
            )
        )
    return items


def build_cache_key(
    *,
    document_hash: str,
    model_revision: str,
    harness_version: str,
    capability_version: str,
    input_hash: str,
) -> str:
    raw = "|".join(
        [
            document_hash,
            model_revision,
            harness_version,
            capability_version,
            input_hash,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _count(counter: TokenCounter, text: str, label: str) -> int:
    if not hasattr(counter, "count_tokens"):
        raise BudgetMeasurementError(
            f"tokenizer counter is unavailable for {label}; refusing to estimate by chars"
        )
    try:
        value = int(counter.count_tokens(text or ""))
    except Exception as exc:  # noqa: BLE001
        raise BudgetMeasurementError(f"tokenizer failed on {label}: {exc}") from exc
    if value < 0:
        raise BudgetMeasurementError(f"tokenizer returned negative count for {label}")
    if value == 0 and (text or "").strip():
        raise BudgetMeasurementError(
            f"tokenizer returned 0 for non-empty {label}; measurement is not trustworthy"
        )
    return value
