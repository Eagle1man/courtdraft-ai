from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "contradictions" / "cases.json"

ALLOWED_OUTCOMES = {
    "CONTRADICTION",
    "NO_CONTRADICTION",
    "REJECTED_MISSING_ANCHOR",
    "REJECTED_CROSS_CASE",
}
ALLOWED_RELATION_TYPES = {"CONTRADICTS", "PARTIALLY_SUPPORTS", "NONE"}
ALLOWED_STATUSES = {"open", "confirmed", "rejected", "resolved", "needs_context", "not_detected"}
ALLOWED_DETECTION_METHODS = {
    "rule_amount",
    "rule_date",
    "rule_status",
    "rule_reference",
    "rule_actor",
    "llm_semantic",
    "manual",
    "hybrid",
}
ALLOWED_SEVERITIES = {"low", "medium", "high", "critical", "none"}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+7|8)\s*\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
PASSPORT_RE = re.compile(r"\b\d{4}\s?\d{6}\b")
SNILS_RE = re.compile(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b")


def load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def normalize_text(value: str) -> str:
    normalized = value.replace("ё", "е").replace("Ё", "Е").casefold()
    normalized = normalized.replace("\u00a0", " ")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def collect_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            result.extend(collect_strings(item))
        return result
    if isinstance(value, dict):
        result: list[str] = []
        for item in value.values():
            result.extend(collect_strings(item))
        return result
    return []


def has_two_anchors(case: dict[str, Any]) -> bool:
    links = case.get("links", [])
    spans = case.get("evidence_spans", [])
    facts = case.get("facts", [])
    events = case.get("events", [])

    span_ids = {span["span_id"] for span in spans}
    fact_ids = {fact["fact_id"] for fact in facts}
    event_ids = {event["event_id"] for event in events}

    fact_anchors: set[str] = set()
    event_anchors: set[str] = set()
    for link in links:
        span_id = link.get("span_id")
        if span_id not in span_ids:
            continue
        fact_id = link.get("fact_id")
        event_id = link.get("event_id")
        if isinstance(fact_id, str) and fact_id in fact_ids:
            fact_anchors.add(fact_id)
        if isinstance(event_id, str) and event_id in event_ids:
            event_anchors.add(event_id)

    # Two distinct anchored sides are required (fact-fact or event-event).
    return len(fact_anchors) >= 2 or len(event_anchors) >= 2


def span_by_id(case: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {span["span_id"]: span for span in case.get("evidence_spans", [])}


def side_case_ids(case: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for fact in case.get("facts", []):
        ids.add(str(fact["case_id"]))
    for event in case.get("events", []):
        ids.add(str(event["case_id"]))
    for span in case.get("evidence_spans", []):
        ids.add(str(span["case_id"]))
    return ids


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    """Детерминированный reference-evaluator для fixture-кейсов Phase 5.

    Это не production-детектор, а явная проверяемая логика контракта:
    - без двух якорей (span-linked sides) противоречие не создаётся;
    - cross-case всегда reject;
    - одинаковые нормализованные значения не дают ложного конфликта;
    - конфликтующие значения при двух валидных якорях дают CONTRADICTS + review.
    """
    case_id = case["case_id"]
    facts = case.get("facts", [])
    events = case.get("events", [])

    # Cross-case guard.
    if side_case_ids(case) != {case_id}:
        return {
            "contradiction_type": "NONE",
            "status": "rejected",
            "review_required": True,
            "reason": "cross_case",
        }

    # Two-source anchor guard.
    if not has_two_anchors(case):
        return {
            "contradiction_type": "NONE",
            "status": "rejected",
            "review_required": True,
            "reason": "missing_anchor",
        }

    # Event status conflict.
    if len(events) >= 2:
        e1, e2 = events[0], events[1]
        same_event = (
            e1["event_type"] == e2["event_type"]
            and e1.get("event_date") == e2.get("event_date")
            and normalize_text(str(e1.get("actor_text", ""))) == normalize_text(str(e2.get("actor_text", "")))
        )
        if same_event and e1.get("status_asserted") != e2.get("status_asserted"):
            return {
                "contradiction_type": "CONTRADICTS",
                "status": "open",
                "review_required": True,
                "reason": "event_status_mismatch",
            }

    # Fact conflicts.
    if len(facts) >= 2:
        f1, f2 = facts[0], facts[1]
        # Date conflict.
        if f1.get("event_date") and f2.get("event_date") and f1.get("event_date") != f2.get("event_date"):
            return {
                "contradiction_type": "CONTRADICTS",
                "status": "open",
                "review_required": True,
                "reason": "date_mismatch",
            }

        # Amount conflict / same value.
        a1 = f1.get("amount_minor_units")
        a2 = f2.get("amount_minor_units")
        c1 = f1.get("currency")
        c2 = f2.get("currency")
        if a1 is not None and a2 is not None and c1 == c2:
            if a1 == a2:
                return {
                    "contradiction_type": "NONE",
                    "status": "not_detected",
                    "review_required": False,
                    "reason": "same_value",
                }
            return {
                "contradiction_type": "CONTRADICTS",
                "status": "open",
                "review_required": True,
                "reason": "amount_mismatch",
            }

        # Actor/role conflict for same action and date.
        if (
            f1.get("action")
            and f1.get("action") == f2.get("action")
            and f1.get("event_date") == f2.get("event_date")
        ):
            a_left = normalize_text(str(f1.get("actor_text", "")))
            a_right = normalize_text(str(f2.get("actor_text", "")))
            if a_left and a_right and a_left != a_right:
                return {
                    "contradiction_type": "CONTRADICTS",
                    "status": "open",
                    "review_required": True,
                    "reason": "actor_mismatch",
                }

        # Legal reference conflict for same claim subject.
        if f1.get("claim_subject") and f1.get("claim_subject") == f2.get("claim_subject"):
            ref1 = normalize_text(str(f1.get("legal_reference", "")))
            ref2 = normalize_text(str(f2.get("legal_reference", "")))
            if ref1 and ref2 and ref1 != ref2:
                return {
                    "contradiction_type": "CONTRADICTS",
                    "status": "open",
                    "review_required": True,
                    "reason": "legal_reference_mismatch",
                }
            if ref1 and ref2 and ref1 == ref2:
                return {
                    "contradiction_type": "NONE",
                    "status": "not_detected",
                    "review_required": False,
                    "reason": "same_value",
                }

    # Fallback: no conflict detected.
    return {
        "contradiction_type": "NONE",
        "status": "not_detected",
        "review_required": False,
        "reason": "no_conflict",
    }


@pytest.fixture(scope="module")
def fixture() -> dict[str, Any]:
    data = load_fixture()
    assert isinstance(data, dict)
    assert isinstance(data.get("cases"), list)
    return data


@pytest.fixture(scope="module")
def cases(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    return list(fixture["cases"])


def test_fixture_has_expected_shape(cases: list[dict[str, Any]]) -> None:
    assert len(cases) == 8
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))

    required_case_keys = {
        "id",
        "description",
        "case_id",
        "expected_outcome",
        "facts",
        "events",
        "evidence_spans",
        "links",
        "expected",
    }
    for case in cases:
        assert required_case_keys.issubset(case.keys())
        assert isinstance(case["facts"], list)
        assert isinstance(case["events"], list)
        assert isinstance(case["evidence_spans"], list)
        assert isinstance(case["links"], list)
        assert case["expected_outcome"] in ALLOWED_OUTCOMES
        assert case["facts"] or case["events"]


def test_fixture_covers_required_cases(cases: list[dict[str, Any]]) -> None:
    by_id = {case["id"]: case for case in cases}
    assert "date_conflict_contract" in by_id
    assert "amount_conflict_payment" in by_id
    assert "role_actor_conflict_transfer" in by_id
    assert "event_conflict_payment_status" in by_id
    assert "legal_reference_conflict" in by_id
    assert "same_value_no_contradiction" in by_id
    assert "missing_anchor_second_source" in by_id
    assert "cross_case_amount_conflict_rejected" in by_id

    assert by_id["event_conflict_payment_status"]["events"]
    assert by_id["cross_case_amount_conflict_rejected"]["expected_outcome"] == "REJECTED_CROSS_CASE"


@pytest.mark.parametrize(
    "case_id",
    [
        "date_conflict_contract",
        "amount_conflict_payment",
        "role_actor_conflict_transfer",
        "event_conflict_payment_status",
        "legal_reference_conflict",
        "same_value_no_contradiction",
        "missing_anchor_second_source",
        "cross_case_amount_conflict_rejected",
    ],
)
def test_expected_schema_and_provenance(case_id: str, cases: list[dict[str, Any]]) -> None:
    case = next(case for case in cases if case["id"] == case_id)
    expected = case["expected"]

    assert expected["contradiction_type"] in ALLOWED_RELATION_TYPES
    assert expected["detection_method"] in ALLOWED_DETECTION_METHODS
    assert expected["status"] in ALLOWED_STATUSES
    assert isinstance(expected["review_required"], bool)
    assert expected["severity"] in ALLOWED_SEVERITIES
    assert isinstance(expected["reason"], str) and expected["reason"]

    # Provenance must be present on both sides for real contradiction candidates.
    if case["expected_outcome"] == "CONTRADICTION":
        assert isinstance(expected["source_a_ref"], dict)
        assert isinstance(expected["source_b_ref"], dict)
        assert expected["source_a_ref"]["span_id"] == expected["evidence_id_a"]
        assert expected["source_b_ref"]["span_id"] == expected["evidence_id_b"]
        assert expected["source_a_ref"]["case_id"] == case["case_id"]
        assert expected["source_b_ref"]["case_id"] == case["case_id"]
    elif case["expected_outcome"] == "REJECTED_MISSING_ANCHOR":
        assert isinstance(expected["source_a_ref"], dict)
        assert expected["source_b_ref"] is None
    elif case["expected_outcome"] == "REJECTED_CROSS_CASE":
        assert isinstance(expected["source_a_ref"], dict)
        assert isinstance(expected["source_b_ref"], dict)
        assert expected["source_a_ref"]["case_id"] != expected["source_b_ref"]["case_id"]


def test_no_contradiction_without_two_sources(cases: list[dict[str, Any]]) -> None:
    by_id = {case["id"]: case for case in cases}
    missing = by_id["missing_anchor_second_source"]
    result = evaluate_case(missing)

    assert result["contradiction_type"] == "NONE"
    assert result["status"] == "rejected"
    assert result["reason"] == "missing_anchor"
    assert result["review_required"] is True

    # Explicit invariant: no contradiction record should be created without two anchored sources.
    assert missing["expected"]["contradiction_type"] == "NONE"
    assert missing["expected"]["evidence_id_b"] is None
    assert missing["expected"]["source_b_ref"] is None


def test_cross_case_is_rejected(cases: list[dict[str, Any]]) -> None:
    by_id = {case["id"]: case for case in cases}
    cross_case = by_id["cross_case_amount_conflict_rejected"]
    result = evaluate_case(cross_case)

    assert result["reason"] == "cross_case"
    assert result["status"] == "rejected"
    assert result["contradiction_type"] == "NONE"
    assert cross_case["expected"]["status"] == "rejected"
    assert cross_case["expected"]["reason"] == "cross_case"


def test_no_false_positive_for_equal_values(cases: list[dict[str, Any]]) -> None:
    by_id = {case["id"]: case for case in cases}
    same_value = by_id["same_value_no_contradiction"]
    result = evaluate_case(same_value)

    assert result["contradiction_type"] == "NONE"
    assert result["status"] == "not_detected"
    assert result["reason"] == "same_value"
    assert result["review_required"] is False


@pytest.mark.parametrize("case", load_fixture()["cases"], ids=lambda case: case["id"])
def test_evaluator_matches_expected_contract(case: dict[str, Any]) -> None:
    result = evaluate_case(case)
    expected = case["expected"]

    assert result["contradiction_type"] == expected["contradiction_type"]
    assert result["status"] == expected["status"]
    assert result["review_required"] == expected["review_required"]
    assert result["reason"] == expected["reason"]

    # Determinism: same input gives same output.
    assert evaluate_case(case) == result


def test_all_referenced_ids_exist_and_are_case_consistent(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        case_id = case["case_id"]
        fact_ids = {fact["fact_id"] for fact in case.get("facts", [])}
        event_ids = {event["event_id"] for event in case.get("events", [])}
        span_ids = {span["span_id"] for span in case.get("evidence_spans", [])}

        assert len(fact_ids) == len(case.get("facts", []))
        assert len(event_ids) == len(case.get("events", []))
        assert len(span_ids) == len(case.get("evidence_spans", []))

        for span in case["evidence_spans"]:
            assert span["case_id"]
            assert span["document_id"]
            assert isinstance(span["quote_text"], str) and span["quote_text"].strip()
            assert isinstance(span["page_number"], int) and span["page_number"] >= 1
            assert isinstance(span["char_start"], int) and span["char_start"] >= 0
            assert isinstance(span["char_end"], int) and span["char_end"] > span["char_start"]
            assert span["quote_text"] == span["quote_text"].strip()

        for link in case["links"]:
            span_id = link.get("span_id")
            assert span_id in span_ids
            if "fact_id" in link:
                assert link["fact_id"] in fact_ids
            if "event_id" in link:
                assert link["event_id"] in event_ids

        expected = case["expected"]
        # Referenced IDs must exist in fixture (no invented IDs).
        if expected.get("fact_id_a") is not None:
            assert expected["fact_id_a"] in fact_ids
        if expected.get("fact_id_b") is not None:
            assert expected["fact_id_b"] in fact_ids
        if expected.get("event_id_a") is not None:
            assert expected["event_id_a"] in event_ids
        if expected.get("event_id_b") is not None:
            assert expected["event_id_b"] in event_ids
        if expected.get("evidence_id_a") is not None:
            assert expected["evidence_id_a"] in span_ids
        if expected.get("evidence_id_b") is not None:
            assert expected["evidence_id_b"] in span_ids

        # Source refs must point to known spans/docs when present.
        for ref_key, expected_span_key in (("source_a_ref", "evidence_id_a"), ("source_b_ref", "evidence_id_b")):
            ref = expected.get(ref_key)
            if ref is None:
                continue
            assert ref["span_id"] == expected[expected_span_key]
            assert ref["span_id"] in span_ids
            span = next(s for s in case["evidence_spans"] if s["span_id"] == ref["span_id"])
            assert ref["document_id"] == span["document_id"]
            assert ref["page_number"] == span["page_number"]
            assert ref["char_start"] == span["char_start"]
            assert ref["char_end"] == span["char_end"]
            assert isinstance(ref["quote_hash"], str) and len(ref["quote_hash"]) == 64

        # Non-cross-case fixtures must be internally consistent.
        if case["expected_outcome"] != "REJECTED_CROSS_CASE":
            for fact in case.get("facts", []):
                assert fact["case_id"] == case_id
            for event in case.get("events", []):
                assert event["case_id"] == case_id
            for span in case["evidence_spans"]:
                assert span["case_id"] == case_id


def test_fixture_is_pii_safe(cases: list[dict[str, Any]]) -> None:
    banned_tokens = ["@", "паспорт", "снилс", "ул.", "г.", "тел.", "email"]
    for case in cases:
        for text in collect_strings(case):
            assert EMAIL_RE.search(text) is None
            assert PHONE_RE.search(text) is None
            assert PASSPORT_RE.search(text) is None
            assert SNILS_RE.search(text) is None
            lowered = text.casefold()
            for token in banned_tokens:
                # Allow neutral "г." not present; this is a cheap guardrail.
                assert token not in lowered


def test_contradiction_cases_require_review_and_have_two_sides(cases: list[dict[str, Any]]) -> None:
    contradiction_cases = [case for case in cases if case["expected_outcome"] == "CONTRADICTION"]
    assert len(contradiction_cases) == 5

    for case in contradiction_cases:
        expected = case["expected"]
        assert expected["contradiction_type"] == "CONTRADICTS"
        assert expected["status"] == "open"
        assert expected["review_required"] is True
        assert expected["source_a_ref"] is not None
        assert expected["source_b_ref"] is not None

        left = expected.get("fact_id_a") or expected.get("event_id_a")
        right = expected.get("fact_id_b") or expected.get("event_id_b")
        assert left is not None
        assert right is not None
        assert left != right
        assert expected["evidence_id_a"] != expected["evidence_id_b"]
