"""Tests for deterministic CKB query ranking (pure module)."""

from __future__ import annotations

from typing import Any

from app.services.ckb.query_ranking import RankResult, normalize_text, rank_records, tokenize


def _ids(result: RankResult) -> list[str]:
    return [hit.record_id for hit in result.hits]


def test_normalization_and_tokenization_preserve_numbers_and_dates() -> None:
    text = "Акт № 12/А от 05.06.2024, сумма 1500.50 руб. (договор 2023-11-01)"
    assert normalize_text("  Hello   WORLD  ") == "hello world"
    tokens = tokenize(text)

    # Numbers/dates are preserved as tokens.
    assert "12" in tokens
    assert "05.06.2024" in tokens
    assert "1500.50" in tokens
    assert "2023-11-01" in tokens
    # Words are present (casefolded).
    assert "акт" in tokens
    assert "сумма" in tokens


def test_deterministic_order_same_input_same_output() -> None:
    records = [
        {
            "record_id": "a1",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "Иванов",
            "predicate": "оплатил",
            "object": "1000 рублей 05.06.2024",
            "verification_status": "verified",
            "review_status": "accepted",
            "publication_status": "published",
            "is_current": True,
            "source_evidence_ids": ["sp1"],
        },
        {
            "record_id": "a2",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "Петров",
            "predicate": "оплатил",
            "object": "2000 рублей",
            "verification_status": "verified",
            "review_status": "pending",
            "publication_status": "published",
            "is_current": True,
            "source_evidence_ids": ["sp2"],
        },
        {
            "record_id": "a3",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "Сидоров",
            "predicate": "получил",
            "object": "товар",
            "verification_status": "verified",
            "review_status": "pending",
            "publication_status": "published",
            "is_current": True,
            "source_evidence_ids": ["sp3"],
        },
    ]
    query = "оплатил 1000 рублей 05.06.2024"

    r1 = rank_records(records, case_id="case-1", query=query)
    r2 = rank_records(list(reversed(records)), case_id="case-1", query=query)
    r3 = rank_records(records, case_id="case-1", query=query)

    assert _ids(r1) == _ids(r3)
    # Same logical ranking regardless of input order.
    assert _ids(r1) == _ids(r2)
    # Best lexical + status match is a1.
    assert _ids(r1)[0] == "a1"
    assert r1.hits[0].lexical_score > r1.hits[1].lexical_score
    assert r1.hits[0].reasons  # has reason
    assert r1.hits[0].provenance["case_id"] == "case-1"


def test_tie_break_is_stable_record_id() -> None:
    # Identical scoring signals, different IDs => deterministic by record_id.
    base = {
        "case_id": "case-1",
        "kind": "assertion",
        "subject": "сторона",
        "predicate": "подписала",
        "object": "документ",
        "verification_status": "verified",
        "review_status": "pending",
        "publication_status": "published",
        "is_current": True,
        "source_evidence_ids": ["sp1"],
    }
    records = [
        {**base, "record_id": "b-id"},
        {**base, "record_id": "a-id"},
        {**base, "record_id": "c-id"},
    ]
    result = rank_records(records, case_id="case-1", query="подписала документ")
    assert _ids(result) == ["a-id", "b-id", "c-id"]
    assert [h.rank for h in result.hits] == [1, 2, 3]


def test_numbers_and_dates_affect_ranking() -> None:
    records = [
        {
            "record_id": "inv-2023",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "Счёт",
            "predicate": "оплачен",
            "object": "номер 2023-11-01 сумма 100",
            "verification_status": "verified",
            "review_status": "accepted",
            "publication_status": "published",
            "source_evidence_ids": ["sp1"],
        },
        {
            "record_id": "inv-2024",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "Счёт",
            "predicate": "оплачен",
            "object": "номер 2024-06-05 сумма 200",
            "verification_status": "verified",
            "review_status": "accepted",
            "publication_status": "published",
            "source_evidence_ids": ["sp2"],
        },
    ]
    result = rank_records(records, case_id="case-1", query="счёт 2024-06-05 сумма 200")
    assert _ids(result)[0] == "inv-2024"
    assert result.hits[0].lexical_score > result.hits[1].lexical_score


def test_unverified_excluded() -> None:
    records: list[dict[str, Any]] = [
        {
            "record_id": "span-verified",
            "case_id": "case-1",
            "kind": "source_span",
            "validation_status": "verified",
            "quote_normalized": "договор поставки",
            "publication_status": "published",
        },
        {
            "record_id": "span-unverified",
            "case_id": "case-1",
            "kind": "source_span",
            "validation_status": "unverified",
            "quote_normalized": "договор поставки",
            "publication_status": "published",
        },
        {
            "record_id": "assertion-unverified",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "договор",
            "predicate": "подписан",
            "object": "поставки",
            "verification_status": "unverified",
            "publication_status": "published",
            "source_evidence_ids": ["span-unverified"],
        },
    ]
    result = rank_records(records, case_id="case-1", query="договор поставки")
    assert _ids(result) == ["span-verified"]
    excluded = {e["record_id"]: e["reason"] for e in result.excluded}
    assert excluded["span-unverified"] == "validation_not_verified"
    assert excluded["assertion-unverified"] == "verification_not_verified"


def test_cross_case_excluded() -> None:
    records = [
        {
            "record_id": "a-case-1",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "оплата",
            "predicate": "получена",
            "object": "100",
            "verification_status": "verified",
            "publication_status": "published",
        },
        {
            "record_id": "a-case-2",
            "case_id": "case-2",
            "kind": "assertion",
            "subject": "оплата",
            "predicate": "получена",
            "object": "100",
            "verification_status": "verified",
            "publication_status": "published",
        },
    ]
    result = rank_records(records, case_id="case-1", query="оплата получена")
    assert _ids(result) == ["a-case-1"]
    excluded = {e["record_id"]: e["reason"] for e in result.excluded}
    assert excluded["a-case-2"] == "cross_case_or_missing_case_id"


def test_conflict_and_question_surfaced_not_hidden() -> None:
    records: list[dict[str, Any]] = [
        {
            "record_id": "assertion-1",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "Ответчик",
            "predicate": "оплатил",
            "object": "5000",
            "verification_status": "verified",
            "review_status": "pending",
            "publication_status": "published",
            "source_evidence_ids": ["sp1"],
            "blocking_conflict_ids": ["conf-1"],
            "blocking_question_ids": ["q-1"],
        },
        {
            "record_id": "conf-1",
            "case_id": "case-1",
            "kind": "contradiction",
            "contradiction_type": "amount",
            "status": "open",
            "resolution_status": "unresolved",
            "publication_status": "published",
            "left_assertion_id": "assertion-1",
            "right_assertion_id": "assertion-2",
        },
        {
            "record_id": "q-1",
            "case_id": "case-1",
            "kind": "question",
            "question_type": "conflict_unresolved",
            "question_text": "Какая сумма оплаты верна: 5000 или 3000?",
            "status": "open",
            "publication_status": "published",
            "related_assertion_ids": ["assertion-1"],
        },
    ]
    result = rank_records(records, case_id="case-1", query="оплата 5000 сумма")
    by_id = {hit.record_id: hit for hit in result.hits}

    # Nothing hidden: assertion + conflict + question are all returned.
    assert set(by_id.keys()) == {"assertion-1", "conf-1", "q-1"}

    assertion_hit = by_id["assertion-1"]
    assert assertion_hit.flags["has_unresolved_conflict"] is True
    assert assertion_hit.flags["has_unresolved_question"] is True
    assert "conflict_unresolved" in assertion_hit.warnings
    assert "question_unresolved" in assertion_hit.warnings
    assert "conf-1" in assertion_hit.flags["conflict_ids"]
    assert "q-1" in assertion_hit.flags["question_ids"]

    conflict_hit = by_id["conf-1"]
    assert conflict_hit.flags["has_unresolved_conflict"] is True
    assert "conflict_record" in conflict_hit.warnings

    question_hit = by_id["q-1"]
    assert question_hit.flags["has_unresolved_question"] is True
    assert "question_record" in question_hit.warnings
    # Question is surfaced; provenance is present.
    assert question_hit.provenance["record_id"] == "q-1"
    assert question_hit.provenance["case_id"] == "case-1"


def test_published_current_and_superseded_are_hard_filtered() -> None:
    records = [
        {
            "record_id": "current",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "факт",
            "predicate": "есть",
            "object": "да",
            "verification_status": "verified",
            "publication_status": "published",
            "is_current": True,
        },
        {
            "record_id": "not-current",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "факт",
            "predicate": "есть",
            "object": "да",
            "verification_status": "verified",
            "publication_status": "published",
            "is_current": False,
        },
        {
            "record_id": "not-published",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "факт",
            "predicate": "есть",
            "object": "да",
            "verification_status": "verified",
            "publication_status": "staged",
            "is_current": False,
        },
        {
            "record_id": "superseded",
            "case_id": "case-1",
            "kind": "assertion",
            "subject": "факт",
            "predicate": "есть",
            "object": "да",
            "verification_status": "verified",
            "publication_status": "published",
            "is_current": True,
            "superseded_by_assertion_id": "current",
        },
    ]

    result = rank_records(
        records,
        case_id="case-1",
        query="факт",
        require_published=True,
        require_current=True,
    )
    assert _ids(result) == ["current"]
    reasons = {e["record_id"]: e["reason"] for e in result.excluded}
    assert reasons["not-current"] == "not_current"
    assert reasons["not-published"] == "not_published"
    assert reasons["superseded"] == "superseded"


def test_ranking_prefers_anchor_status_then_lexical_then_tiebreak() -> None:
    records = [
        {
            "record_id": "low-anchor-high-lexical",
            "case_id": "case-1",
            "kind": "source_span",
            "quote_normalized": "очень специфичная фраза номер 77",
            "validation_status": "verified",
            "publication_status": "published",
            "review_status": "pending",
        },
        {
            "record_id": "accepted-status",
            "case_id": "case-1",
            "kind": "source_span",
            "quote_normalized": "фраза номер 77",
            "validation_status": "verified",
            "publication_status": "published",
            "review_status": "accepted",
        },
        {
            "record_id": "plain",
            "case_id": "case-1",
            "kind": "source_span",
            "quote_normalized": "фраза номер 77",
            "validation_status": "verified",
            "publication_status": "published",
            "review_status": "pending",
        },
    ]
    result = rank_records(records, case_id="case-1", query="специфичная фраза номер 77")
    # Both verified anchors (same anchor quality). accepted-status should beat plain by status quality.
    ids = _ids(result)
    assert ids.index("accepted-status") < ids.index("plain")
    # lexical beats tie when status same
    assert ids.index("low-anchor-high-lexical") < ids.index("plain")
