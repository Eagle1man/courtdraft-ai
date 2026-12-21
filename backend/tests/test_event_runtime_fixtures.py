from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "event_runtime" / "cases.json"

ALLOWED_DECISIONS = {"CREATE_CANDIDATE", "AUTO_MERGE", "NO_MERGE", "REVIEW"}
ALLOWED_BLOCKERS = {
    "MISSING_EVIDENCE_SPAN",
    "DATE_CONFLICT",
    "AMOUNT_CONFLICT",
    "ACTOR_CONFLICT",
    "CROSS_CASE",
    "MISSING_AMOUNT",
    "AMBIGUOUS_COUNTERPARTY",
}
ALLOWED_EVENT_STATUSES = {"candidate", "needs_review", "conflicted", "confirmed", "rejected", "merged"}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+7|8)\s*\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
PASSPORT_RE = re.compile(r"\b\d{4}\s?\d{6}\b")
SNILS_RE = re.compile(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b")


def load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def normalize_actor(actor_text: str | None) -> str:
    if not actor_text:
        return "actor:none"
    value = actor_text.strip().casefold()
    value = value.replace("ё", "е")
    value = re.sub(r"\s+", " ", value)
    mapping = {
        "сторона а": "side-a",
        "сторона б": "side-b",
        "сторона в": "side-v",
        "суд": "court",
    }
    return f"actor:{mapping.get(value, re.sub(r'[^a-z0-9а-я-]+', '-', value).strip('-'))}"


def amount_bucket(amount_minor_units: int | None, currency: str | None) -> str:
    if amount_minor_units is None:
        return "amount:none"
    curr = (currency or "UNK").strip().upper()
    return f"amount:{amount_minor_units}{curr.lower()}"


def compute_identity_key(case_id: str, event_type: str, fact: dict[str, Any], identity_version: str) -> str:
    return "|".join(
        [
            identity_version,
            case_id,
            event_type,
            str(fact.get("factual_action_date") or "date:none"),
            normalize_actor(fact.get("actor_text")),
            amount_bucket(fact.get("amount_minor_units"), fact.get("currency")),
        ]
    )


def has_span_provenance(span: dict[str, Any] | None) -> bool:
    if not span:
        return False
    quote = span.get("quote_text")
    return bool(span.get("span_id")) and bool(span.get("document_id")) and isinstance(quote, str) and bool(quote.strip())


def build_mentions(case: dict[str, Any], span_by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    mentions: list[dict[str, Any]] = []
    for index, fact in enumerate(case["facts"], start=1):
        span_id = fact.get("span_id")
        span = span_by_id.get(span_id) if isinstance(span_id, str) else None
        mentions.append(
            {
                "mention_id": f"mention-{case['id']}-{index:02d}",
                "fact_id": fact["fact_id"],
                "case_id": fact["case_id"],
                "event_type": fact["fact_type"],
                "span_id": span_id,
                "document_id": span.get("document_id") if span else None,
                "quote_text": (span.get("quote_text") if span else fact.get("statement")),
                "factual_action_date": fact.get("factual_action_date"),
                "amount_minor_units": fact.get("amount_minor_units"),
                "currency": fact.get("currency"),
            }
        )
    return mentions


def evaluate_runtime_case(case: dict[str, Any], identity_version: str) -> dict[str, Any]:
    """Детерминированный reference-runtime: fact+span -> mention/event candidate.

    Это не production-код, а контрактный evaluator для fixture-тестов Phase 3 runtime.
    Правила:
    - нет span/provenance -> mention есть, event candidate не создаётся, REVIEW.
    - cross-case в одном кейсе запрещён.
    - конфликты дат/сумм/акторов -> NO_MERGE, отдельные кандидаты (если provenance есть).
    - неоднозначность (missing amount + ambiguous counterparty) -> REVIEW, не auto-merge.
    - совместимые факты с provenance и одинаковым identity key -> один event candidate.
    """
    facts: list[dict[str, Any]] = case["facts"]
    spans: list[dict[str, Any]] = case["spans"]
    span_by_id = {span["span_id"]: span for span in spans}

    mentions = build_mentions(case, span_by_id)

    # Provenance gate.
    missing_span = False
    for fact in facts:
        span = span_by_id.get(fact.get("span_id")) if fact.get("span_id") else None
        if not has_span_provenance(span):
            missing_span = True
            break

    case_ids = {fact["case_id"] for fact in facts}
    blockers: list[str] = []
    if missing_span:
        blockers.append("MISSING_EVIDENCE_SPAN")
    if len(case_ids) != 1:
        blockers.append("CROSS_CASE")

    # Pairwise conflict detection for cases with 2+ facts.
    if len(facts) > 1:
        first = facts[0]
        for other in facts[1:]:
            if first["case_id"] != other["case_id"]:
                if "CROSS_CASE" not in blockers:
                    blockers.append("CROSS_CASE")
                continue
            if first.get("factual_action_date") != other.get("factual_action_date"):
                blockers.append("DATE_CONFLICT")
            if normalize_actor(first.get("actor_text")) != normalize_actor(other.get("actor_text")):
                blockers.append("ACTOR_CONFLICT")
            same_amount = first.get("amount_minor_units") == other.get("amount_minor_units") and first.get("currency") == other.get("currency")
            if not same_amount:
                if first.get("amount_minor_units") is not None and other.get("amount_minor_units") is not None:
                    blockers.append("AMOUNT_CONFLICT")
                else:
                    blockers.append("MISSING_AMOUNT")
            elif first.get("amount_minor_units") is None and str(first.get("fact_type")) == "payment":
                blockers.append("MISSING_AMOUNT")

            c1 = (first.get("counterparty_text") or "").strip().casefold()
            c2 = (other.get("counterparty_text") or "").strip().casefold()
            if c1 and c2 and c1 != c2 and first.get("factual_action_date") == other.get("factual_action_date") and normalize_actor(first.get("actor_text")) == normalize_actor(other.get("actor_text")):
                blockers.append("AMBIGUOUS_COUNTERPARTY")

    # Unique blockers preserving order.
    seen: set[str] = set()
    uniq_blockers: list[str] = []
    for blocker in blockers:
        if blocker not in seen:
            uniq_blockers.append(blocker)
            seen.add(blocker)
    blockers = uniq_blockers

    def make_event_candidate(event_index: int, fact_group: list[dict[str, Any]], status: str) -> dict[str, Any]:
        first_fact = fact_group[0]
        mention_ids = [m["mention_id"] for m in mentions if m["fact_id"] in {f["fact_id"] for f in fact_group}]
        fact_ids = [f["fact_id"] for f in fact_group]
        span_ids: list[str] = []
        for f in fact_group:
            sid = f.get("span_id")
            if isinstance(sid, str) and sid not in span_ids:
                span_ids.append(sid)
        return {
            "event_id": f"event-{case['id']}-{event_index:02d}",
            "case_id": first_fact["case_id"],
            "event_type": first_fact["fact_type"],
            "status": status,
            "primary_date": first_fact.get("factual_action_date"),
            "primary_amount_minor_units": first_fact.get("amount_minor_units"),
            "primary_currency": first_fact.get("currency"),
            "identity_key": compute_identity_key(first_fact["case_id"], first_fact["fact_type"], first_fact, identity_version),
            "mention_ids": mention_ids,
            "fact_ids": fact_ids,
            "span_ids": span_ids,
        }

    hard_conflicts = {"DATE_CONFLICT", "AMOUNT_CONFLICT", "ACTOR_CONFLICT", "CROSS_CASE"}
    review_only = {"MISSING_AMOUNT", "AMBIGUOUS_COUNTERPARTY", "MISSING_EVIDENCE_SPAN"}

    if "MISSING_EVIDENCE_SPAN" in blockers and not hard_conflicts.intersection(blockers) and len(facts) == 1:
        return {
            "mentions": mentions,
            "event_candidate": None,
            "event_candidates": [],
            "decision": "REVIEW",
            "blockers": blockers,
            "review_required": True,
            "deterministic": True,
        }

    if hard_conflicts.intersection(blockers):
        # Separate candidates per fact when provenance exists, else no candidates.
        event_candidates: list[dict[str, Any]] = []
        if not missing_span:
            for idx, fact in enumerate(facts, start=1):
                event_candidates.append(make_event_candidate(idx, [fact], "candidate"))
        return {
            "mentions": mentions,
            "event_candidate": None,
            "event_candidates": event_candidates,
            "decision": "NO_MERGE",
            "blockers": blockers,
            "review_required": "AMOUNT_CONFLICT" in blockers or "MISSING_EVIDENCE_SPAN" in blockers,
            "deterministic": True,
        }

    if review_only.intersection(blockers):
        event_candidates = []
        if not missing_span:
            for idx, fact in enumerate(facts, start=1):
                event_candidates.append(make_event_candidate(idx, [fact], "needs_review"))
        return {
            "mentions": mentions,
            "event_candidate": None,
            "event_candidates": event_candidates,
            "decision": "REVIEW",
            "blockers": blockers,
            "review_required": True,
            "deterministic": True,
        }

    # Mergeable: same case, no blockers.
    if len(facts) == 1:
        candidate = make_event_candidate(1, facts, "candidate")
        return {
            "mentions": mentions,
            "event_candidate": candidate,
            "event_candidates": [candidate],
            "decision": "CREATE_CANDIDATE",
            "blockers": [],
            "review_required": False,
            "deterministic": True,
        }

    # Multiple facts, compatible -> aggregate.
    candidate = make_event_candidate(1, facts, "candidate")
    # Normalized mention/event IDs for deterministic aggregate case.
    candidate["event_id"] = f"event-{case['id']}-01"
    candidate["mention_ids"] = [m["mention_id"] for m in mentions]
    candidate["fact_ids"] = [f["fact_id"] for f in facts]
    span_ids: list[str] = []
    for f in facts:
        sid = f.get("span_id")
        if isinstance(sid, str) and sid not in span_ids:
            span_ids.append(sid)
    candidate["span_ids"] = span_ids
    return {
        "mentions": mentions,
        "event_candidate": candidate,
        "event_candidates": [candidate],
        "decision": "AUTO_MERGE",
        "blockers": [],
        "review_required": False,
        "deterministic": True,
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


@pytest.fixture(scope="module")
def identity_version(fixture: dict[str, Any]) -> str:
    version = fixture["identity_version"]
    assert isinstance(version, str) and version
    return version


def _expected_event_candidates(expected: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = expected.get("event_candidates")
    if isinstance(candidates, list):
        return candidates
    single = expected.get("event_candidate")
    if single is None:
        return []
    assert isinstance(single, dict)
    return [single]


def _actual_event_candidates(actual: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = actual.get("event_candidates")
    if isinstance(candidates, list):
        return candidates
    single = actual.get("event_candidate")
    if single is None:
        return []
    return [single]


def test_fixture_shape_and_coverage(cases: list[dict[str, Any]]) -> None:
    assert 6 <= len(cases) <= 8
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    assert {
        "fact_span_creates_event_candidate",
        "missing_span_blocks_event_creation",
        "date_conflict_prevents_auto_merge",
        "amount_conflict_prevents_auto_merge",
        "cross_case_blocked",
        "merge_split_review_candidate",
        "deterministic_repeat_run",
    }.issubset(set(ids))


@pytest.mark.parametrize("case_index", list(range(8)))
def test_case_structure(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    assert {"id", "description", "facts", "spans", "expected"}.issubset(case.keys())
    assert isinstance(case["facts"], list) and case["facts"]
    assert isinstance(case["spans"], list)
    expected = case["expected"]
    assert {"mentions", "decision", "blockers", "review_required"}.issubset(expected.keys())
    assert expected["decision"] in ALLOWED_DECISIONS
    assert isinstance(expected["blockers"], list)
    assert isinstance(expected["review_required"], bool)
    for blocker in expected["blockers"]:
        assert blocker in ALLOWED_BLOCKERS

    fact_ids = [fact["fact_id"] for fact in case["facts"]]
    span_ids = [span["span_id"] for span in case["spans"]]
    assert len(fact_ids) == len(set(fact_ids))
    assert len(span_ids) == len(set(span_ids))

    span_by_id = {span["span_id"]: span for span in case["spans"]}
    for fact in case["facts"]:
        assert {"fact_id", "case_id", "fact_type", "statement", "factual_action_date", "span_id"}.issubset(fact.keys())
        if fact["span_id"] is not None:
            assert fact["span_id"] in span_by_id
            assert span_by_id[fact["span_id"]]["case_id"] == fact["case_id"]

    for span in case["spans"]:
        assert {"span_id", "case_id", "document_id", "source_ref", "quote_text", "status"}.issubset(span.keys())
        assert span["status"] in {"available", "unavailable", "rejected"}


@pytest.mark.parametrize("case_index", list(range(8)))
def test_reference_runtime_matches_expected(cases: list[dict[str, Any]], identity_version: str, case_index: int) -> None:
    case = cases[case_index]
    actual = evaluate_runtime_case(case, identity_version)
    expected = case["expected"]

    assert actual["decision"] == expected["decision"]
    assert actual["blockers"] == expected["blockers"]
    assert actual["review_required"] == expected["review_required"]
    assert actual["deterministic"] is True

    # Compare mentions by key fields (fixture may include explicit IDs; evaluator uses deterministic IDs).
    assert len(actual["mentions"]) == len(expected["mentions"])
    for actual_m, expected_m in zip(
        actual["mentions"], expected["mentions"], strict=True
    ):
        for key in ("fact_id", "case_id", "event_type", "span_id", "document_id", "factual_action_date", "amount_minor_units", "currency"):
            assert actual_m.get(key) == expected_m.get(key)
        # Quote must come from span when span exists, else from fact statement.
        assert actual_m["quote_text"] == expected_m["quote_text"]

    actual_candidates = _actual_event_candidates(actual)
    expected_candidates = _expected_event_candidates(expected)
    assert len(actual_candidates) == len(expected_candidates)
    for actual_c, expected_c in zip(
        actual_candidates, expected_candidates, strict=True
    ):
        for key in ("case_id", "event_type", "status", "primary_date", "primary_amount_minor_units", "primary_currency", "identity_key", "fact_ids", "span_ids"):
            assert actual_c.get(key) == expected_c.get(key)
        # mention_ids must reference same number of mentions and same fact coverage.
        assert len(actual_c["mention_ids"]) == len(expected_c["mention_ids"])


def test_no_event_without_provenance(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        mentions_by_id = {m["mention_id"]: m for m in case["expected"]["mentions"]}
        spans_by_id = {s["span_id"]: s for s in case["spans"]}
        for candidate in _expected_event_candidates(case["expected"]):
            assert candidate["status"] in ALLOWED_EVENT_STATUSES
            # No event candidate without provenance anchors.
            assert candidate["mention_ids"]
            assert candidate["span_ids"]
            for mention_id in candidate["mention_ids"]:
                mention = mentions_by_id[mention_id]
                span_id = mention["span_id"]
                assert isinstance(span_id, str) and span_id
                assert span_id in spans_by_id
                span = spans_by_id[span_id]
                assert span["case_id"] == mention["case_id"] == candidate["case_id"]
                assert span["document_id"] == mention["document_id"]
                assert isinstance(span["quote_text"], str) and span["quote_text"].strip()
                assert isinstance(mention["quote_text"], str) and mention["quote_text"].strip()

        # Missing span case must not create event candidate.
        if case["id"] == "missing_span_blocks_event_creation":
            assert case["expected"]["event_candidate"] is None
            assert case["expected"]["review_required"] is True
            assert "MISSING_EVIDENCE_SPAN" in case["expected"]["blockers"]
            assert case["expected"]["mentions"][0]["span_id"] is None


def test_no_cross_case_merge(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        for candidate in _expected_event_candidates(case["expected"]):
            mention_case_ids = {m["case_id"] for m in case["expected"]["mentions"] if m["mention_id"] in set(candidate["mention_ids"])}
            fact_case_ids = {f["case_id"] for f in case["facts"] if f["fact_id"] in set(candidate["fact_ids"])}
            span_case_ids = {s["case_id"] for s in case["spans"] if s["span_id"] in set(candidate["span_ids"])}
            assert mention_case_ids == {candidate["case_id"]}
            assert fact_case_ids == {candidate["case_id"]}
            assert span_case_ids == {candidate["case_id"]}

    cross_case = next(case for case in cases if case["id"] == "cross_case_blocked")
    assert cross_case["expected"]["decision"] == "NO_MERGE"
    assert "CROSS_CASE" in cross_case["expected"]["blockers"]
    candidates = _expected_event_candidates(cross_case["expected"])
    assert len(candidates) == 2
    assert {c["case_id"] for c in candidates} == {"case-rt-005-a", "case-rt-005-b"}


def test_conflicts_are_not_auto_merged(cases: list[dict[str, Any]]) -> None:
    by_id = {case["id"]: case for case in cases}

    date_conflict = by_id["date_conflict_prevents_auto_merge"]["expected"]
    assert date_conflict["decision"] == "NO_MERGE"
    assert "DATE_CONFLICT" in date_conflict["blockers"]
    assert date_conflict["review_required"] is False
    assert len(_expected_event_candidates(date_conflict)) == 2

    amount_conflict = by_id["amount_conflict_prevents_auto_merge"]["expected"]
    assert amount_conflict["decision"] == "NO_MERGE"
    assert "AMOUNT_CONFLICT" in amount_conflict["blockers"]
    assert amount_conflict["review_required"] is True
    assert len(_expected_event_candidates(amount_conflict)) == 2

    for case in cases:
        expected = case["expected"]
        if {"DATE_CONFLICT", "AMOUNT_CONFLICT", "CROSS_CASE", "ACTOR_CONFLICT"}.intersection(expected["blockers"]):
            assert expected["decision"] != "AUTO_MERGE"
            assert expected["decision"] != "CREATE_CANDIDATE" or not expected["blockers"]


def test_deterministic_runtime(cases: list[dict[str, Any]], identity_version: str) -> None:
    for case in cases:
        first = evaluate_runtime_case(case, identity_version)
        second = evaluate_runtime_case(case, identity_version)
        assert first == second
        assert case["expected"]["deterministic"] is True

    deterministic_case = next(case for case in cases if case["id"] == "deterministic_repeat_run")
    runs = [evaluate_runtime_case(deterministic_case, identity_version) for _ in range(deterministic_case["expected"].get("repeat_runs", 2))]
    assert runs[0] == runs[1]


def test_no_invented_ids(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        fact_ids = {fact["fact_id"] for fact in case["facts"]}
        span_ids = {span["span_id"] for span in case["spans"]}
        mention_ids = {mention["mention_id"] for mention in case["expected"]["mentions"]}
        document_ids = {span["document_id"] for span in case["spans"]}

        for mention in case["expected"]["mentions"]:
            assert mention["fact_id"] in fact_ids
            assert mention["case_id"] in {fact["case_id"] for fact in case["facts"]}
            if mention["span_id"] is not None:
                assert mention["span_id"] in span_ids
            if mention["document_id"] is not None:
                assert mention["document_id"] in document_ids

        for candidate in _expected_event_candidates(case["expected"]):
            for mention_id in candidate["mention_ids"]:
                assert mention_id in mention_ids
            for fact_id in candidate["fact_ids"]:
                assert fact_id in fact_ids
            for span_id in candidate["span_ids"]:
                assert span_id in span_ids
            assert candidate["case_id"] in {fact["case_id"] for fact in case["facts"]}

        # No hidden/event-only IDs outside declared fixture IDs.
        declared_ids = fact_ids | span_ids | mention_ids | {c["event_id"] for c in _expected_event_candidates(case["expected"])} | document_ids
        for candidate in _expected_event_candidates(case["expected"]):
            assert candidate["event_id"] in declared_ids
        for mention in case["expected"]["mentions"]:
            assert mention["mention_id"] in declared_ids


def test_pii_safe_fixture(cases: list[dict[str, Any]]) -> None:
    raw = FIXTURE_PATH.read_text(encoding="utf-8")
    assert not EMAIL_RE.search(raw)
    assert not PHONE_RE.search(raw)
    assert not PASSPORT_RE.search(raw)
    assert not SNILS_RE.search(raw)

    lowered = raw.casefold()
    for token in ["иванов", "петров", "сидоров", "ул.", "улица", "д.", "дом", "паспорт", "снилс", "@"]:
        assert token not in lowered

    allowed_actors = {"сторона а", "сторона б", "сторона в", "суд", ""}
    for case in cases:
        for fact in case["facts"]:
            assert (fact.get("actor_text") or "").casefold() in allowed_actors
            counterparty = (fact.get("counterparty_text") or "").casefold()
            assert counterparty in {"", "сторона а", "сторона б", "сторона в"}
