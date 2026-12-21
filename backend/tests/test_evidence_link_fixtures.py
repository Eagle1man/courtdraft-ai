from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "evidence_links" / "cases.json"
ALLOWED_OUTCOMES = {
    "linked_exact",
    "linked_normalized",
    "no_candidate",
    "rejected_blocked",
    "conflict_needs_review",
    "multi_candidate_needs_review",
    "cross_case_blocked",
    "duplicate_ignored",
}
ALLOWED_REASONS = {
    "exact_quote_match",
    "normalized_quote_match",
    "no_matching_evidence",
    "no_eligible_evidence",
    "conflicting_evidence",
    "multiple_candidates",
    "cross_case_candidate",
}
ELIGIBLE_STATUSES = {"available"}
INELIGIBLE_STATUSES = {"rejected", "unavailable"}


def load_fixture() -> dict[str, Any]:
    # utf-8-sig устойчив к BOM, если файл был сохранён редактором/PowerShell.
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8-sig"))


def normalize_text(value: str) -> str:
    """Детерминированная нормализация для сравнения цитат (без внешних зависимостей)."""
    normalized = value.replace("ё", "е").replace("Ё", "Е").casefold()
    normalized = normalized.replace("\u00a0", " ")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def unique_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Убирает точные дубли кандидатов по ключевым полям идентичности."""
    seen: set[tuple[Any, ...]] = set()
    result: list[dict[str, Any]] = []
    for candidate in candidates:
        key = (
            candidate.get("evidence_id"),
            candidate.get("case_id"),
            candidate.get("quote"),
            candidate.get("status"),
            candidate.get("source_ref"),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    return result


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    """Эталонная логика привязки Fact↔Evidence для контрактных фикстур."""
    fact = case["fact"]
    fact_case_id = fact["case_id"]
    fact_quote = fact["quote"]
    candidates = unique_candidates(case["evidence_candidates"])

    same_case = [c for c in candidates if c.get("case_id") == fact_case_id]
    foreign = [c for c in candidates if c.get("case_id") != fact_case_id]

    eligible = [c for c in same_case if c.get("status") in ELIGIBLE_STATUSES]
    ineligible_same_case = [c for c in same_case if c.get("status") not in ELIGIBLE_STATUSES]

    exact_matches = [c for c in eligible if c.get("quote") == fact_quote]
    normalized_matches = [
        c
        for c in eligible
        if c.get("quote") != fact_quote and normalize_text(c.get("quote", "")) == normalize_text(fact_quote)
    ]
    matches = exact_matches or normalized_matches

    if not same_case and foreign:
        return {"linked_evidence_ids": [], "reason": "cross_case_candidate"}

    if not matches:
        if ineligible_same_case and not eligible:
            return {"linked_evidence_ids": [], "reason": "no_eligible_evidence"}
        if foreign and not eligible:
            return {"linked_evidence_ids": [], "reason": "cross_case_candidate"}
        return {"linked_evidence_ids": [], "reason": "no_matching_evidence"}

    extracted_values = {
        c.get("extracted_value")
        for c in matches
        if c.get("extracted_value") is not None
    }
    if len(extracted_values) > 1:
        return {"linked_evidence_ids": [], "reason": "conflicting_evidence"}

    if len(matches) > 1:
        return {"linked_evidence_ids": [], "reason": "multiple_candidates"}

    reason = "exact_quote_match" if exact_matches else "normalized_quote_match"
    return {"linked_evidence_ids": [matches[0]["evidence_id"]], "reason": reason}


@pytest.fixture(scope="module")
def fixture() -> dict[str, Any]:
    data = load_fixture()
    assert isinstance(data, dict)
    assert "cases" in data
    assert isinstance(data["cases"], list)
    return data


@pytest.fixture(scope="module")
def cases(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    return fixture["cases"]


def test_fixture_has_expected_case_coverage(cases: list[dict[str, Any]]) -> None:
    assert 6 <= len(cases) <= 8
    outcomes = {case["expected_outcome"] for case in cases}
    assert outcomes == ALLOWED_OUTCOMES


def test_case_ids_are_unique(cases: list[dict[str, Any]]) -> None:
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case_index", list(range(8)))
def test_case_structure_and_invariants(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    assert set(case.keys()) >= {"id", "description", "expected_outcome", "fact", "evidence_candidates", "expected"}
    assert case["expected_outcome"] in ALLOWED_OUTCOMES

    fact = case["fact"]
    for key in ("fact_id", "case_id", "quote", "fact_type"):
        assert isinstance(fact[key], str)
        assert fact[key].strip()

    candidates = case["evidence_candidates"]
    assert isinstance(candidates, list)
    assert candidates, "each case must have evidence candidates to test selection rules"

    candidate_ids: set[str] = set()
    for candidate in candidates:
        for key in ("evidence_id", "case_id", "quote", "status", "confidence"):
            assert key in candidate
        assert isinstance(candidate["evidence_id"], str) and candidate["evidence_id"].strip()
        assert isinstance(candidate["case_id"], str) and candidate["case_id"].strip()
        assert isinstance(candidate["quote"], str) and candidate["quote"].strip()
        assert candidate["status"] in ELIGIBLE_STATUSES | INELIGIBLE_STATUSES
        assert isinstance(candidate["confidence"], (int, float))
        assert 0.0 <= float(candidate["confidence"]) <= 1.0
        candidate_ids.add(candidate["evidence_id"])

    expected = case["expected"]
    assert set(expected.keys()) >= {"linked_evidence_ids", "reason"}
    assert expected["reason"] in ALLOWED_REASONS
    assert isinstance(expected["linked_evidence_ids"], list)
    assert isinstance(expected.get("must_not_link_evidence_ids", []), list)

    # No invented IDs: every expected link must point to an existing candidate.
    for evidence_id in expected["linked_evidence_ids"]:
        assert evidence_id in candidate_ids
    for evidence_id in expected.get("must_not_link_evidence_ids", []):
        assert evidence_id in candidate_ids

    # No duplicate links in expected result.
    assert len(expected["linked_evidence_ids"]) == len(set(expected["linked_evidence_ids"]))


@pytest.mark.parametrize("case_index", list(range(8)))
def test_expected_links_respect_case_and_status_rules(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    fact = case["fact"]
    candidates_by_id: dict[str, dict[str, Any]] = {}
    for candidate in case["evidence_candidates"]:
        # If duplicates exist, keep the first copy; duplicate identity is checked separately.
        candidates_by_id.setdefault(candidate["evidence_id"], candidate)

    for evidence_id in case["expected"]["linked_evidence_ids"]:
        candidate = candidates_by_id[evidence_id]
        # One case only: linked evidence must belong to the fact's case.
        assert candidate["case_id"] == fact["case_id"]
        # Rejected/unavailable evidence must never be linked.
        assert candidate["status"] not in {"rejected", "unavailable"}
        assert candidate["status"] == "available"

    # Explicitly forbidden IDs must not appear in links.
    forbidden = set(case["expected"].get("must_not_link_evidence_ids", []))
    linked = set(case["expected"]["linked_evidence_ids"])
    assert forbidden.isdisjoint(linked)

    # Cross-case candidates must never be linked.
    for evidence_id in linked:
        assert candidates_by_id[evidence_id]["case_id"] == fact["case_id"]


@pytest.mark.parametrize("case_index", list(range(8)))
def test_reference_resolution_matches_expected(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    result = evaluate_case(case)
    assert result["reason"] == case["expected"]["reason"]
    assert result["linked_evidence_ids"] == case["expected"]["linked_evidence_ids"]


def test_duplicate_case_has_actual_duplicate_candidate(cases: list[dict[str, Any]]) -> None:
    duplicate_case = next(case for case in cases if case["id"] == "duplicate_evidence_candidates_ignored")
    candidates = duplicate_case["evidence_candidates"]
    fingerprints = [
        (c["evidence_id"], c["case_id"], c["quote"], c["status"], c["source_ref"])
        for c in candidates
    ]
    assert len(fingerprints) == 2
    assert len(set(fingerprints)) == 1
    # Duplicate input must not produce duplicate links.
    result = evaluate_case(duplicate_case)
    assert result["linked_evidence_ids"] == ["ev-c9-001"]


def test_cross_case_case_has_no_same_case_candidates(cases: list[dict[str, Any]]) -> None:
    cross_case = next(case for case in cases if case["id"] == "cross_case_must_not_link")
    fact_case = cross_case["fact"]["case_id"]
    assert all(candidate["case_id"] != fact_case for candidate in cross_case["evidence_candidates"])
    assert cross_case["expected"]["linked_evidence_ids"] == []
