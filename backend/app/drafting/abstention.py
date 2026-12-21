"""Deterministic abstention control for draft generation (Phase 6).

The module decides when the system may produce a full draft, a partial draft
with explicit gaps, or must refuse. It deliberately does NOT encode a blanket
"never refuse" rule: refusal is allowed only for CANNOT_ANSWER cases where
required inputs/materials are missing.

No facts are invented. Decisions are derived only from caller-provided counts
and flags.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "AbstentionDecision",
    "AbstentionScenario",
    "apply_to_answer",
    "classify_case",
    "refusal_is_justified",
]


class AbstentionScenario(StrEnum):
    """Why the draft is full, partial, or refused."""

    SUFFICIENT = "SUFFICIENT"
    PARTIAL = "PARTIAL"
    UNSUPPORTED_CLAIMS = "UNSUPPORTED_CLAIMS"
    CONTRADICTORY_SOURCES = "CONTRADICTORY_SOURCES"
    MISSING_REQUIRED_DATA = "MISSING_REQUIRED_DATA"
    CANNOT_ANSWER = "CANNOT_ANSWER"


@dataclass(frozen=True, slots=True)
class AbstentionDecision:
    """Deterministic abstention outcome.

    The decision is a control signal. It never contains case facts.
    """

    scenario: AbstentionScenario
    should_generate: bool
    should_refuse: bool
    partial: bool
    needs_review: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    reason: str = ""

    def __post_init__(self) -> None:
        # Frozen dataclass: normalize mutable inputs into deterministic lists.
        object.__setattr__(self, "needs_review", _normalize_markers(self.needs_review))
        object.__setattr__(self, "gaps", _normalize_markers(self.gaps))
        object.__setattr__(self, "reason", _normalize_text(self.reason))

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario.value,
            "should_generate": self.should_generate,
            "should_refuse": self.should_refuse,
            "partial": self.partial,
            "needs_review": list(self.needs_review),
            "gaps": list(self.gaps),
            "reason": self.reason,
        }


def _normalize_text(value: str) -> str:
    return " ".join(str(value).split()).strip()


def _normalize_markers(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _normalize_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def _merge_markers(existing: Any, extra: list[str]) -> list[str]:
    base: list[str] = []
    if isinstance(existing, list):
        for item in existing:
            if isinstance(item, str):
                base.append(item)
    return _normalize_markers([*base, *extra])


def _unsupported_review_marker(count: int) -> str:
    if count > 0:
        return (
            "Есть неподтверждённые утверждения "
            f"({count}): требуется проверка специалистом."
        )
    return "Есть неподтверждённые утверждения: требуется проверка специалистом."


def _contradiction_review_marker(count: int) -> str:
    if count > 0:
        return (
            "Обнаружены противоречия в источниках "
            f"({count}): требуется проверка специалистом."
        )
    return "Обнаружены противоречия в источниках: требуется проверка специалистом."


def _missing_fields_gap(missing_fields: list[str]) -> str:
    fields = _normalize_markers(missing_fields)
    if fields:
        return "Отсутствуют обязательные данные: " + ", ".join(fields) + "."
    return "Отсутствуют обязательные данные для полной части проекта."


def classify_case(
    *,
    has_required_inputs: bool,
    evidence_count: int,
    unsupported_claims: int,
    supported_claims: int,
    contradictions: int,
    missing_fields: list[str],
) -> AbstentionDecision:
    """Classify a case into an abstention scenario.

    Rules (deterministic, priority order):
    - No required inputs or no materials -> CANNOT_ANSWER (full refusal).
    - Contradictions present -> CONTRADICTORY_SOURCES (generate, needs review).
    - Missing required fields -> MISSING_REQUIRED_DATA (partial draft).
    - Unsupported claims present with no supported claims -> UNSUPPORTED_CLAIMS.
    - Unsupported claims present with supported claims -> PARTIAL.
    - Otherwise -> SUFFICIENT.
    """
    safe_evidence = max(0, int(evidence_count))
    safe_unsupported = max(0, int(unsupported_claims))
    safe_supported = max(0, int(supported_claims))
    safe_contradictions = max(0, int(contradictions))
    normalized_missing = _normalize_markers(missing_fields)

    if not has_required_inputs or safe_evidence <= 0:
        gaps: list[str] = []
        if not has_required_inputs:
            gaps.append("Отсутствуют обязательные входные данные для формирования проекта.")
        if safe_evidence <= 0:
            gaps.append("Отсутствуют материалы дела/доказательства для подтверждения вывода.")
        if normalized_missing:
            gaps.append(_missing_fields_gap(normalized_missing))
        reason = (
            "Недостаточно обязательных данных или материалов для формирования проекта; "
            "полный отказ обоснован."
        )
        return AbstentionDecision(
            scenario=AbstentionScenario.CANNOT_ANSWER,
            should_generate=False,
            should_refuse=True,
            partial=False,
            needs_review=["Требуется проверка специалистом: недостаточно данных для проекта."],
            gaps=_normalize_markers(gaps),
            reason=reason,
        )

    if safe_contradictions > 0:
        needs_review = [_contradiction_review_marker(safe_contradictions)]
        gaps = []
        partial = False
        if normalized_missing:
            partial = True
            gaps.append(_missing_fields_gap(normalized_missing))
            needs_review.append("Проект частичный: часть данных отсутствует.")
        if safe_unsupported > 0:
            partial = True
            needs_review.append(_unsupported_review_marker(safe_unsupported))
            gaps.append("Часть утверждений не подтверждена источниками.")
        reason = (
            "Источники содержат противоречия; проект можно готовить только как черновик "
            "с явными пометками для проверки специалистом."
        )
        return AbstentionDecision(
            scenario=AbstentionScenario.CONTRADICTORY_SOURCES,
            should_generate=True,
            should_refuse=False,
            partial=partial,
            needs_review=needs_review,
            gaps=gaps,
            reason=reason,
        )

    if normalized_missing:
        gaps = [_missing_fields_gap(normalized_missing)]
        needs_review = ["Проект частичный: отсутствуют обязательные данные."]
        partial = True
        if safe_unsupported > 0:
            needs_review.append(_unsupported_review_marker(safe_unsupported))
            gaps.append("Часть утверждений не подтверждена источниками.")
        reason = (
            "Данных недостаточно для полного проекта; нужно сформировать частичный проект "
            "и явно указать пробелы."
        )
        return AbstentionDecision(
            scenario=AbstentionScenario.MISSING_REQUIRED_DATA,
            should_generate=True,
            should_refuse=False,
            partial=partial,
            needs_review=needs_review,
            gaps=gaps,
            reason=reason,
        )

    if safe_unsupported > 0:
        needs_review = [_unsupported_review_marker(safe_unsupported)]
        gaps = ["Часть утверждений не подтверждена источниками."]
        if safe_supported <= 0:
            reason = (
                "Подтверждённые утверждения отсутствуют; отказ не выполняется, "
                "но проект требует явных пометок о неподтверждённых позициях."
            )
            return AbstentionDecision(
                scenario=AbstentionScenario.UNSUPPORTED_CLAIMS,
                should_generate=True,
                should_refuse=False,
                partial=True,
                needs_review=needs_review,
                gaps=gaps,
                reason=reason,
            )
        reason = (
            "Есть неподтверждённые утверждения; проект формируется частично "
            "с пометками для проверки."
        )
        return AbstentionDecision(
            scenario=AbstentionScenario.PARTIAL,
            should_generate=True,
            should_refuse=False,
            partial=True,
            needs_review=needs_review,
            gaps=gaps,
            reason=reason,
        )

    return AbstentionDecision(
        scenario=AbstentionScenario.SUFFICIENT,
        should_generate=True,
        should_refuse=False,
        partial=False,
        needs_review=[],
        gaps=[],
        reason="Данных достаточно для формирования проекта с проверяемыми утверждениями.",
    )


def refusal_is_justified(decision: AbstentionDecision) -> bool:
    """Full refusal is justified only for CANNOT_ANSWER."""
    return decision.scenario is AbstentionScenario.CANNOT_ANSWER and decision.should_refuse


def apply_to_answer(answer: Mapping[str, Any], decision: AbstentionDecision) -> dict[str, Any]:
    """Apply abstention markers to an answer dict without rewriting content.

    - Never rewrites existing text fields and never adds facts.
    - Adds/supplements only `gaps` and `needs_review` markers.
    - On justified refusal, sets marker/reason fields but does not invent facts.
    """
    result: dict[str, Any] = dict(answer)

    result["needs_review"] = _merge_markers(result.get("needs_review"), decision.needs_review)
    result["gaps"] = _merge_markers(result.get("gaps"), decision.gaps)

    if decision.should_refuse:
        # Markers/reason only; no text rewrite, no facts.
        result["needs_review"] = _merge_markers(
            result.get("needs_review"),
            ["Полный отказ обоснован: недостаточно данных для формирования проекта."],
        )
        result["gaps"] = _merge_markers(
            result.get("gaps"),
            ["Формирование проекта невозможно без обязательных данных/материалов."],
        )
        result["abstention_scenario"] = decision.scenario.value
        result["refusal_reason"] = decision.reason
        result["should_refuse"] = True
        result["partial"] = False

    return result
