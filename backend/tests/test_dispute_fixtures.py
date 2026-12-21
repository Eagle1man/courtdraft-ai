from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "disputes" / "cases.json"

ALLOWED_DISPUTE_TYPES = {"factual", "legal", "evidentiary", "procedural", "mixed"}
ALLOWED_STATUSES = {
    "not_disputed_by_parties",
    "disputed",
    "partially_disputed",
    "insufficient_information",
    "conflicting_evidence",
    "requires_human_review",
    "resolved_by_court",
}
# Статусы, которые означают реальный спор/конфликт и требуют двух сторон или явного конфликта.
DISPUTED_STATUSES = {"disputed", "partially_disputed", "conflicting_evidence"}

# PII guard: в fixtures запрещены реальные персональные идентификаторы.
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+7|8)\s*\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
PASSPORT_RE = re.compile(r"\b\d{4}\s?\d{6}\b")
SNILS_RE = re.compile(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b")


def load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8-sig"))


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    """Детерминированная reference-проверка инвариантов dispute-кейса.

    Это не production-логика, а проверка контрактных ожиданий fixture:
    - ссылки не выходят за пределы дела;
    - disputed-статусы не возникают без двух сторон или конфликтного основания;
    - cross-case evidence отклоняется;
    - спор не создаётся без ссылок на позиции и источник/факт/доказательство.
    """
    case_id = case["case_id"]
    positions = case["party_positions"]
    facts = case.get("facts", [])
    evidence = case.get("evidence_spans", [])
    candidate = case["dispute_candidate"]
    expected = case["expected"]

    position_ids = {p["position_id"] for p in positions}
    fact_ids = {f["fact_id"] for f in facts}
    evidence_ids = {e["span_id"] for e in evidence}
    position_sides = {p["party_role"] for p in positions if p.get("party_role")}

    errors: list[str] = []

    # Case-scope / no invented IDs
    if candidate["case_id"] != case_id:
        errors.append("candidate_case_mismatch")
    for p in positions:
        if p["case_id"] != case_id:
            errors.append("position_case_mismatch")
        if p.get("evidence_span_id") and p["evidence_span_id"] not in evidence_ids:
            errors.append("position_evidence_missing")
        if p.get("document_id"):
            known_docs = {e["document_id"] for e in evidence}
            if p["document_id"] not in known_docs:
                errors.append("position_document_missing")
        for fact_id in p.get("fact_ids", []):
            if fact_id not in fact_ids:
                errors.append("position_fact_missing")
    for fact in facts:
        if fact["case_id"] != case_id:
            errors.append("fact_case_mismatch")
        for span_id in fact.get("evidence_span_ids", []):
            if span_id not in evidence_ids:
                errors.append("fact_evidence_missing")
    for span in evidence:
        if span["case_id"] != case_id:
            errors.append("evidence_case_mismatch")

    for pid in candidate.get("position_ids", []):
        if pid not in position_ids:
            errors.append("dispute_position_link_invalid")
    for fid in candidate.get("fact_ids", []):
        if fid not in fact_ids:
            errors.append("dispute_fact_link_invalid")
    for eid in candidate.get("evidence_span_ids", []):
        if eid not in evidence_ids:
            errors.append("dispute_evidence_link_invalid")

    # Cross-case reject
    cross_candidate = case.get("cross_case_evidence_candidate")
    rejected_cross: list[str] = []
    for eid in candidate.get("cross_case_evidence_span_ids", []):
        if cross_candidate and eid == cross_candidate.get("span_id"):
            if cross_candidate.get("case_id") != case_id:
                rejected_cross.append(eid)
            else:
                errors.append("cross_case_candidate_not_cross_case")
        elif eid not in evidence_ids:
            # неизвестный/чужой ID тоже нельзя silently принять
            rejected_cross.append(eid)
            errors.append("cross_case_or_unknown_evidence_not_rejected_explicitly")

    # No dispute without links / two sides / conflict
    has_position_links = len(candidate.get("position_ids", [])) > 0
    has_evidence_or_fact_links = bool(candidate.get("fact_ids")) or bool(candidate.get("evidence_span_ids"))
    has_two_sides = len(position_sides) >= 2
    has_conflict_basis = bool(candidate.get("contradiction_ids")) or candidate.get("status") == "conflicting_evidence"

    if not has_position_links or not has_evidence_or_fact_links:
        errors.append("dispute_missing_required_links")

    status = candidate["status"]
    if status in DISPUTED_STATUSES and not (has_two_sides or has_conflict_basis):
        errors.append("disputed_without_two_sides_or_conflict")

    # One-sided case cannot be marked as disputed.
    if (
        expected.get("must_not_be_marked_disputed_without_two_sides")
        and status in DISPUTED_STATUSES
        and not has_two_sides
    ):
        errors.append("one_sided_marked_as_disputed")

    # Expected contract
    if candidate["dispute_type"] != expected["dispute_type"]:
        errors.append("dispute_type_mismatch")
    if status != expected["status"]:
        errors.append("status_mismatch")
    if bool(expected["review_required"]) is not True:
        # В этой модели review по умолчанию обязателен; fixture фиксирует это явно.
        errors.append("review_required_must_be_true")
    if sorted(candidate.get("position_ids", [])) != sorted(expected["required_position_links"]):
        errors.append("position_links_mismatch")
    if sorted(candidate.get("fact_ids", [])) != sorted(expected["required_fact_links"]):
        errors.append("fact_links_mismatch")
    if sorted(candidate.get("evidence_span_ids", [])) != sorted(expected["required_evidence_links"]):
        errors.append("evidence_links_mismatch")
    if sorted(candidate.get("contradiction_ids", [])) != sorted(expected.get("required_contradiction_links", [])):
        errors.append("contradiction_links_mismatch")
    if sorted(rejected_cross) != sorted(expected.get("rejected_cross_case_evidence_span_ids", [])):
        errors.append("cross_case_reject_mismatch")
    if len(position_sides) != expected["sides_count"]:
        errors.append("sides_count_mismatch")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "has_dispute": expected["has_dispute"] and not expected.get("must_not_create_dispute", False),
        "dispute_type": candidate["dispute_type"],
        "status": status,
        "review_required": bool(expected["review_required"]),
        "rejected_cross_case_evidence_span_ids": rejected_cross,
        "sides_count": len(position_sides),
    }


@pytest.fixture(scope="module")
def fixture() -> dict[str, Any]:
    data = load_fixture()
    assert isinstance(data, dict)
    assert isinstance(data.get("cases"), list)
    return data


@pytest.fixture(scope="module")
def cases(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    return fixture["cases"]


def test_fixture_has_eight_expected_categories(cases: list[dict[str, Any]]) -> None:
    assert len(cases) == 8
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    assert set(ids) == {
        "factual_amount_conflict",
        "legal_norm_interpretation",
        "evidentiary_authenticity_dispute",
        "procedural_deadline_dispute",
        "mixed_fact_and_procedure",
        "one_sided_not_disputed",
        "missing_evidence_insufficient_information",
        "conflicting_evidence_cross_case_rejected",
    }

    types = {case["expected"]["dispute_type"] for case in cases}
    assert {"factual", "legal", "evidentiary", "procedural", "mixed"}.issubset(types)

    statuses = {case["expected"]["status"] for case in cases}
    assert "not_disputed_by_parties" in statuses
    assert "insufficient_information" in statuses
    assert "conflicting_evidence" in statuses


@pytest.mark.parametrize("case_index", list(range(8)))
def test_case_structure_and_allowed_values(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    assert {"id", "description", "case_id", "party_positions", "facts", "evidence_spans", "dispute_candidate", "expected"}.issubset(case.keys())
    assert isinstance(case["id"], str) and case["id"]
    assert isinstance(case["case_id"], str) and case["case_id"]

    positions = case["party_positions"]
    facts = case["facts"]
    evidence = case["evidence_spans"]
    assert isinstance(positions, list) and positions
    assert isinstance(facts, list)
    assert isinstance(evidence, list) and evidence

    position_ids: set[str] = set()
    for position in positions:
        for key in ("position_id", "case_id", "party_role", "position_kind", "text", "document_id", "evidence_span_id", "fact_ids"):
            assert key in position
        assert position["position_id"] not in position_ids
        position_ids.add(position["position_id"])
        assert isinstance(position["text"], str) and position["text"].strip()
        assert position["case_id"] == case["case_id"]

    fact_ids: set[str] = set()
    for fact in facts:
        for key in ("fact_id", "case_id", "summary", "evidence_span_ids"):
            assert key in fact
        assert fact["fact_id"] not in fact_ids
        fact_ids.add(fact["fact_id"])
        assert fact["case_id"] == case["case_id"]

    span_ids: set[str] = set()
    for span in evidence:
        for key in ("span_id", "case_id", "document_id", "page_number", "quote_text"):
            assert key in span
        assert span["span_id"] not in span_ids
        span_ids.add(span["span_id"])
        assert span["case_id"] == case["case_id"]
        assert isinstance(span["quote_text"], str) and span["quote_text"].strip()

    candidate = case["dispute_candidate"]
    for key in ("dispute_id", "case_id", "dispute_type", "status", "subject_matter", "position_ids", "fact_ids", "evidence_span_ids", "contradiction_ids"):
        assert key in candidate
    assert candidate["dispute_type"] in ALLOWED_DISPUTE_TYPES
    assert candidate["status"] in ALLOWED_STATUSES
    assert isinstance(candidate["subject_matter"], str) and candidate["subject_matter"].strip()
    assert isinstance(candidate["position_ids"], list)
    assert isinstance(candidate["fact_ids"], list)
    assert isinstance(candidate["evidence_span_ids"], list)
    assert isinstance(candidate["contradiction_ids"], list)

    expected = case["expected"]
    for key in ("has_dispute", "dispute_type", "status", "review_required", "sides_count", "required_position_links", "required_fact_links", "required_evidence_links", "must_not_create_dispute"):
        assert key in expected
    assert expected["dispute_type"] in ALLOWED_DISPUTE_TYPES
    assert expected["status"] in ALLOWED_STATUSES
    assert isinstance(expected["review_required"], bool)
    assert isinstance(expected["sides_count"], int) and expected["sides_count"] >= 1


@pytest.mark.parametrize("case_index", list(range(8)))
def test_reference_evaluator_is_deterministic_and_matches_expected(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    first = evaluate_case(case)
    second = evaluate_case(case)

    assert first == second
    assert first["ok"] is True
    assert first["errors"] == []
    assert first["dispute_type"] == case["expected"]["dispute_type"]
    assert first["status"] == case["expected"]["status"]
    assert first["review_required"] is case["expected"]["review_required"] is True
    assert first["sides_count"] == case["expected"]["sides_count"]


def test_no_dispute_without_links_two_sides_or_conflict(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        result = evaluate_case(case)
        candidate = case["dispute_candidate"]
        positions_by_id = {p["position_id"]: p for p in case["party_positions"]}
        sides = {positions_by_id[pid]["party_role"] for pid in candidate["position_ids"]}
        has_links = bool(candidate["position_ids"]) and (bool(candidate["fact_ids"]) or bool(candidate["evidence_span_ids"]))
        has_conflict_basis = bool(candidate.get("contradiction_ids")) or candidate["status"] == "conflicting_evidence"

        assert has_links, f"{case['id']}: dispute candidate must have position + fact/evidence links"
        if candidate["status"] in DISPUTED_STATUSES:
            assert len(sides) >= 2 or has_conflict_basis, (
                f"{case['id']}: disputed status requires two sides or conflict basis"
            )
        assert result["ok"] is True


def test_one_sided_case_is_not_marked_as_disputed(cases: list[dict[str, Any]]) -> None:
    case = next(c for c in cases if c["id"] == "one_sided_not_disputed")
    result = evaluate_case(case)
    candidate = case["dispute_candidate"]

    assert len(case["party_positions"]) == 1
    assert result["sides_count"] == 1
    assert candidate["status"] == "not_disputed_by_parties"
    assert candidate["status"] not in DISPUTED_STATUSES


def test_cross_case_evidence_is_rejected(cases: list[dict[str, Any]]) -> None:
    case = next(c for c in cases if c["id"] == "conflicting_evidence_cross_case_rejected")
    result = evaluate_case(case)
    foreign = case["cross_case_evidence_candidate"]

    assert foreign["case_id"] != case["case_id"]
    assert result["rejected_cross_case_evidence_span_ids"] == ["span-d9-foreign-001"]
    assert "span-d9-foreign-001" not in case["dispute_candidate"]["evidence_span_ids"]
    # Контроль: тот же текст не делает чужое доказательство допустимым.
    same_quote = [s for s in case["evidence_spans"] if s["quote_text"] == foreign["quote_text"]]
    assert same_quote
    assert all(s["case_id"] == case["case_id"] for s in same_quote)


def test_no_invented_ids_and_no_unknown_references(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        case_id = case["case_id"]
        position_ids = {p["position_id"] for p in case["party_positions"]}
        fact_ids = {f["fact_id"] for f in case["facts"]}
        evidence_ids = {s["span_id"] for s in case["evidence_spans"]}
        doc_ids = {s["document_id"] for s in case["evidence_spans"]}
        candidate = case["dispute_candidate"]

        assert candidate["case_id"] == case_id
        assert set(candidate["position_ids"]).issubset(position_ids)
        assert set(candidate["fact_ids"]).issubset(fact_ids)
        assert set(candidate["evidence_span_ids"]).issubset(evidence_ids)

        for position in case["party_positions"]:
            assert position["case_id"] == case_id
            assert position["evidence_span_id"] in evidence_ids
            assert position["document_id"] in doc_ids
            assert set(position.get("fact_ids", [])).issubset(fact_ids)

        for fact in case["facts"]:
            assert fact["case_id"] == case_id
            assert set(fact.get("evidence_span_ids", [])).issubset(evidence_ids)

        for span in case["evidence_spans"]:
            assert span["case_id"] == case_id

        # expected не должен вводить несуществующие ID
        expected = case["expected"]
        assert set(expected["required_position_links"]).issubset(position_ids)
        assert set(expected["required_fact_links"]).issubset(fact_ids)
        assert set(expected["required_evidence_links"]).issubset(evidence_ids)
        for cid in expected.get("required_contradiction_links", []):
            assert cid in candidate.get("contradiction_ids", [])
        for eid in expected.get("rejected_cross_case_evidence_span_ids", []):
            cross = case.get("cross_case_evidence_candidate")
            assert cross is not None and eid == cross["span_id"]
            assert eid not in evidence_ids


def test_pii_safe_fixture(cases: list[dict[str, Any]]) -> None:
    raw = FIXTURE_PATH.read_text(encoding="utf-8-sig")
    assert not EMAIL_RE.search(raw)
    assert not PHONE_RE.search(raw)
    assert not PASSPORT_RE.search(raw)
    assert not SNILS_RE.search(raw)

    lowered = raw.casefold()
    forbidden_tokens = [
        "иванов",
        "петров",
        "сидоров",
        "ул.",
        "улица",
        "г.",
        "город",
        "паспорт",
        "снилс",
        "тел.",
        "@",
    ]
    for token in forbidden_tokens:
        assert token not in lowered

    allowed_roles = {"plaintiff", "defendant", "third_party", "court", "other"}
    for case in cases:
        for position in case["party_positions"]:
            assert position["party_role"] in allowed_roles
            # Текст позиции не должен содержать типичные маркеры ФИО.
            text = position["text"]
            assert not re.search(r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.[А-ЯЁ]\.\b", text)

