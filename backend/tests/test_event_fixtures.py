from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "events" / "cases.json"

ALLOWED_DECISIONS = {"AUTO_MERGE", "NO_MERGE", "REVIEW", "SPLIT"}
ALLOWED_BLOCKERS = {
    "DATE_CONFLICT",
    "AMOUNT_CONFLICT",
    "ACTOR_CONFLICT",
    "MISSING_EVIDENCE_SPAN",
    "CROSS_CASE",
    "AMBIGUOUS_COUNTERPARTY",
    "MISSING_AMOUNT",
}
ALLOWED_EVENT_STATUSES = {"candidate", "confirmed", "conflicted", "needs_review", "rejected", "merged", None}

# PII guard: в fixtures запрещены реальные-looking персональные данные.
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+7|8)\s*\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
PASSPORT_RE = re.compile(r"\b\d{4}\s?\d{6}\b")
SNILS_RE = re.compile(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b")


def load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def normalize_actor(actor_text: str | None) -> str:
    """Детерминированная нормализация актора для identity key (без PII/внешних данных)."""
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


def compute_identity_key(mention: dict[str, Any], identity_version: str) -> str:
    return "|".join(
        [
            identity_version,
            str(mention["case_id"]),
            str(mention["event_type"]),
            str(mention.get("factual_action_date") or "date:none"),
            normalize_actor(mention.get("actor_text")),
            amount_bucket(mention.get("amount_minor_units"), mention.get("currency")),
        ]
    )


def has_provenance(mention: dict[str, Any]) -> bool:
    quote = mention.get("quote_text")
    span_id = mention.get("evidence_span_id")
    doc_id = mention.get("document_id")
    # Минимальный provenance-контракт: есть evidence span/id и непустая цитата и привязка к документу.
    # Offsets могут быть null только если span уже материализован внешне; в этом фикстуре
    # для подтверждаемого пути проверяем span_id + quote + document_id.
    return bool(span_id) and isinstance(quote, str) and bool(quote.strip()) and bool(doc_id)


def evaluate_case(case: dict[str, Any], identity_version: str) -> dict[str, Any]:
    """Референсная детерминированная оценка identity/merge для fixture-кейсов.

    Это не production-алгоритм, а прозрачный контракт для тестов:
    - cross-case никогда не merge;
    - конфликт даты/суммы/актора -> NO_MERGE (+blocker);
    - отсутствие provenance -> REVIEW (не confirmed);
    - неполная идентичность (ambiguous counterparty/missing amount) -> REVIEW;
    - иначе все mentions одного события -> AUTO_MERGE.
    """
    mentions: list[dict[str, Any]] = case["mentions"]
    if len(mentions) == 1:
        mention = mentions[0]
        blockers: list[str] = []
        if not has_provenance(mention):
            blockers.append("MISSING_EVIDENCE_SPAN")
        if blockers:
            return {
                "decision": "REVIEW",
                "blockers": blockers,
                "identity_key": compute_identity_key(mention, identity_version),
                "deterministic": True,
                "same_event": False,
                "resulting_event_status": "needs_review",
                "event_count": 1,
                "requires_review": True,
            }
        return {
            "decision": "AUTO_MERGE",
            "blockers": [],
            "identity_key": compute_identity_key(mention, identity_version),
            "deterministic": True,
            "same_event": True,
            "resulting_event_status": "candidate",
            "event_count": 1,
            "requires_review": False,
        }

    first = mentions[0]
    blockers: list[str] = []
    case_ids = {m["case_id"] for m in mentions}
    if len(case_ids) != 1:
        blockers.append("CROSS_CASE")

    # Сравниваем все mentions с первым (для fixture достаточно).
    for other in mentions[1:]:
        if first["case_id"] != other["case_id"]:
            # уже помечено CROSS_CASE; всё равно фиксируем явность
            if "CROSS_CASE" not in blockers:
                blockers.append("CROSS_CASE")
            continue
        if first["event_type"] != other["event_type"]:
            blockers.append("DATE_CONFLICT")  # типизированный конфликт идентичности
        if first.get("factual_action_date") != other.get("factual_action_date"):
            blockers.append("DATE_CONFLICT")
        if normalize_actor(first.get("actor_text")) != normalize_actor(other.get("actor_text")):
            blockers.append("ACTOR_CONFLICT")
        if first.get("amount_minor_units") != other.get("amount_minor_units") or first.get("currency") != other.get("currency"):
            # Разные суммы при том же ключевом событии оплаты - конфликт.
            if first.get("amount_minor_units") is not None and other.get("amount_minor_units") is not None:
                blockers.append("AMOUNT_CONFLICT")
            else:
                blockers.append("MISSING_AMOUNT")
        elif (
            first.get("amount_minor_units") is None
            and other.get("amount_minor_units") is None
            and str(first.get("event_type")) == "payment"
        ):
            # Для платежа отсутствие суммы у обоих - неполнота идентичности (не конфликт значений).
            blockers.append("MISSING_AMOUNT")
        # Ambiguous counterparty: оба заданы, но различаются при совпадающем остальном контексте.
        c1 = (first.get("counterparty_text") or "").strip().casefold()
        c2 = (other.get("counterparty_text") or "").strip().casefold()
        if c1 and c2 and c1 != c2 and first.get("factual_action_date") == other.get("factual_action_date") and normalize_actor(first.get("actor_text")) == normalize_actor(other.get("actor_text")):
            blockers.append("AMBIGUOUS_COUNTERPARTY")

    # Provenance blockers (не дают confirmed/auto merge).
    for mention in mentions:
        if not has_provenance(mention):
            blockers.append("MISSING_EVIDENCE_SPAN")

    # Убираем дубли blockers, сохраняя порядок.
    seen: set[str] = set()
    uniq_blockers: list[str] = []
    for blocker in blockers:
        if blocker not in seen:
            seen.add(blocker)
            uniq_blockers.append(blocker)
    blockers = uniq_blockers

    hard_conflicts = {"DATE_CONFLICT", "AMOUNT_CONFLICT", "ACTOR_CONFLICT", "CROSS_CASE"}
    if hard_conflicts.intersection(blockers):
        return {
            "decision": "NO_MERGE",
            "blockers": blockers,
            "identity_key": None,
            "deterministic": True,
            "same_event": False,
            "resulting_event_status": None,
            "event_count": len(mentions),
            "requires_review": "AMOUNT_CONFLICT" in blockers,
        }

    if blockers:
        # Мягкие блокеры (ambiguity/missing) -> review, не auto-merge.
        return {
            "decision": "REVIEW",
            "blockers": blockers,
            "identity_key": compute_identity_key(first, identity_version),
            "deterministic": True,
            "same_event": False,
            "resulting_event_status": "needs_review",
            "event_count": len(mentions),
            "requires_review": True,
        }

    return {
        "decision": "AUTO_MERGE",
        "blockers": [],
        "identity_key": compute_identity_key(first, identity_version),
        "deterministic": True,
        "same_event": True,
        "resulting_event_status": "candidate",
        "event_count": 1,
        "requires_review": False,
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


def test_fixture_has_expected_shape_and_coverage(cases: list[dict[str, Any]]) -> None:
    assert len(cases) == 8
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))

    expected_ids = {
        "exact_identity_same_event",
        "date_conflict_different_factual_dates",
        "amount_conflict_same_payment",
        "actor_conflict_same_date_amount",
        "missing_evidence_span_blocks_confirmation",
        "cross_case_same_details_must_not_merge",
        "mention_vs_event_aggregation",
        "merge_split_candidate_needs_review",
    }
    assert set(ids) == expected_ids


@pytest.mark.parametrize("case_index", list(range(8)))
def test_case_structure_and_invariants(cases: list[dict[str, Any]], case_index: int) -> None:
    case = cases[case_index]
    assert {"id", "description", "mentions", "expected"}.issubset(case.keys())
    assert isinstance(case["id"], str) and case["id"]
    assert isinstance(case["description"], str) and case["description"]

    mentions = case["mentions"]
    assert isinstance(mentions, list) and mentions
    mention_ids: set[str] = set()
    for mention in mentions:
        for key in (
            "mention_id",
            "case_id",
            "event_type",
            "mention_text",
            "quote_text",
            "actor_text",
            "factual_action_date",
            "evidence_span_id",
            "document_id",
        ):
            assert key in mention
        mid = mention["mention_id"]
        assert isinstance(mid, str) and mid
        assert mid not in mention_ids, "mention_id must be unique within case fixture"
        mention_ids.add(mid)
        assert isinstance(mention["case_id"], str) and mention["case_id"]
        assert isinstance(mention["event_type"], str) and mention["event_type"]
        assert isinstance(mention["mention_text"], str) and mention["mention_text"].strip()

    expected = case["expected"]
    assert expected["decision"] in ALLOWED_DECISIONS
    assert isinstance(expected["blockers"], list)
    for blocker in expected["blockers"]:
        assert blocker in ALLOWED_BLOCKERS
    assert isinstance(expected["deterministic"], bool)
    assert expected["deterministic"] is True
    assert isinstance(expected["same_event"], bool)
    assert expected["resulting_event_status"] in ALLOWED_EVENT_STATUSES
    assert isinstance(expected["event_count"], int) and expected["event_count"] >= 1
    assert isinstance(expected["requires_review"], bool)
    if expected["identity_key"] is not None:
        assert isinstance(expected["identity_key"], str)
        assert expected["identity_key"].startswith("v1|")


@pytest.mark.parametrize("case_index", list(range(8)))
def test_reference_evaluator_matches_expected(cases: list[dict[str, Any]], identity_version: str, case_index: int) -> None:
    case = cases[case_index]
    actual = evaluate_case(case, identity_version)
    expected = case["expected"]

    assert actual["decision"] == expected["decision"]
    assert actual["blockers"] == expected["blockers"]
    assert actual["identity_key"] == expected["identity_key"]
    assert actual["deterministic"] is True
    assert actual["same_event"] == expected["same_event"]
    assert actual["resulting_event_status"] == expected["resulting_event_status"]
    assert actual["event_count"] == expected["event_count"]
    assert actual["requires_review"] == expected["requires_review"]


@pytest.mark.parametrize("case_index", list(range(8)))
def test_identity_key_is_deterministic(cases: list[dict[str, Any]], identity_version: str, case_index: int) -> None:
    case = cases[case_index]
    first = evaluate_case(case, identity_version)
    second = evaluate_case(case, identity_version)
    assert first == second
    # Повторная нормализация актора/суммы даёт тот же ключ.
    for mention in case["mentions"]:
        key1 = compute_identity_key(mention, identity_version)
        key2 = compute_identity_key(mention, identity_version)
        assert key1 == key2


def test_event_is_not_mention(cases: list[dict[str, Any]]) -> None:
    # Контракт модели: mention — факт упоминания в источнике; event — агрегированная сущность.
    # Даже при merge mention записи не исчезают.
    aggregated = next(case for case in cases if case["id"] == "mention_vs_event_aggregation")
    mentions = aggregated["mentions"]
    expected = aggregated["expected"]

    assert len(mentions) == 3
    assert expected["mention_count"] == 3
    assert expected["event_count"] == 1
    assert expected["same_event"] is True

    # У каждого mention есть собственный provenance (документ/цитата/span).
    mention_ids = {m["mention_id"] for m in mentions}
    doc_ids = {m["document_id"] for m in mentions}
    span_ids = {m["evidence_span_id"] for m in mentions}
    assert len(mention_ids) == 3
    assert len(doc_ids) == 3
    assert len(span_ids) == 3

    # Event identity key один, но mention provenance различается.
    identity_keys = {compute_identity_key(m, "v1") for m in mentions}
    assert len(identity_keys) == 1


def test_provenance_required_for_confirmed_or_auto_merge(cases: list[dict[str, Any]], identity_version: str) -> None:
    # Правило: подтверждённый/авто-сливаемый путь не должен опираться на mention без provenance.
    for case in cases:
        result = evaluate_case(case, identity_version)
        expected_status = case["expected"]["resulting_event_status"]
        if result["decision"] == "AUTO_MERGE" or expected_status == "confirmed":
            for mention in case["mentions"]:
                assert has_provenance(mention), (
                    f"case {case['id']}: AUTO_MERGE/confirmed requires provenance for every mention"
                )
                assert mention.get("quote_text")
                assert mention.get("document_id")

    # Негативный контроль: кейс с отсутствующим span не подтверждается.
    missing = next(case for case in cases if case["id"] == "missing_evidence_span_blocks_confirmation")
    missing_result = evaluate_case(missing, identity_version)
    assert missing_result["decision"] == "REVIEW"
    assert "MISSING_EVIDENCE_SPAN" in missing_result["blockers"]
    assert missing_result["resulting_event_status"] == "needs_review"
    assert missing_result["resulting_event_status"] != "confirmed"


def test_cross_case_never_merges(cases: list[dict[str, Any]], identity_version: str) -> None:
    cross_case = next(case for case in cases if case["id"] == "cross_case_same_details_must_not_merge")
    result = evaluate_case(cross_case, identity_version)

    assert result["decision"] == "NO_MERGE"
    assert "CROSS_CASE" in result["blockers"]
    assert result["same_event"] is False
    assert result["event_count"] == 2

    case_ids = {m["case_id"] for m in cross_case["mentions"]}
    assert len(case_ids) == 2

    # Даже при одинаковом "смысловом" ключе без case_id merge запрещён.
    first, second = cross_case["mentions"]
    assert first["event_type"] == second["event_type"]
    assert first["factual_action_date"] == second["factual_action_date"]
    assert first["amount_minor_units"] == second["amount_minor_units"]
    assert first["quote_text"] == second["quote_text"]


def test_blockers_cover_conflicts_and_missing_data(cases: list[dict[str, Any]], identity_version: str) -> None:
    by_id = {case["id"]: case for case in cases}

    date_conflict = evaluate_case(by_id["date_conflict_different_factual_dates"], identity_version)
    assert date_conflict["decision"] == "NO_MERGE"
    assert date_conflict["blockers"] == ["DATE_CONFLICT"]

    amount_conflict = evaluate_case(by_id["amount_conflict_same_payment"], identity_version)
    assert amount_conflict["decision"] == "NO_MERGE"
    assert amount_conflict["blockers"] == ["AMOUNT_CONFLICT"]
    assert amount_conflict["requires_review"] is True

    actor_conflict = evaluate_case(by_id["actor_conflict_same_date_amount"], identity_version)
    assert actor_conflict["decision"] == "NO_MERGE"
    assert actor_conflict["blockers"] == ["ACTOR_CONFLICT"]

    merge_split = evaluate_case(by_id["merge_split_candidate_needs_review"], identity_version)
    assert merge_split["decision"] == "REVIEW"
    assert "AMBIGUOUS_COUNTERPARTY" in merge_split["blockers"]
    assert "MISSING_AMOUNT" in merge_split["blockers"]
    assert by_id["merge_split_candidate_needs_review"]["expected"]["merge_split_candidate"] is True


def test_no_invented_ids_and_no_unknown_references(cases: list[dict[str, Any]]) -> None:
    # В fixture нет ссылок на "результирующие" event IDs: только входные mentions/spans/docs.
    # Это предотвращает скрытое изобретение сущностей в ожиданиях.
    for case in cases:
        mentions = case["mentions"]
        mention_ids = {m["mention_id"] for m in mentions}
        span_ids = {m["evidence_span_id"] for m in mentions if m.get("evidence_span_id")}
        doc_ids = {m["document_id"] for m in mentions if m.get("document_id")}

        assert len(mention_ids) == len(mentions)
        for mention in mentions:
            if mention.get("evidence_span_id") is not None:
                assert mention["evidence_span_id"] in span_ids
            if mention.get("document_id") is not None:
                assert mention["document_id"] in doc_ids

        expected = case["expected"]
        # Ожидание не должно содержать invented event_id/result ids.
        forbidden_keys = {"event_id", "result_event_id", "merged_into_event_id", "linked_event_id"}
        assert forbidden_keys.isdisjoint(expected.keys())

        # identity_key должен быть построен из известных компонентов case/mention, а не из случайного ID.
        identity_key = expected.get("identity_key")
        if identity_key is not None:
            parts = identity_key.split("|")
            assert parts[0] == "v1"
            assert parts[1] in {m["case_id"] for m in mentions}
            assert parts[2] in {m["event_type"] for m in mentions}


def test_pii_safe_fixture(cases: list[dict[str, Any]]) -> None:
    # Проверяем сырой JSON-текст и значения полей на типичные PII-паттерны.
    raw = FIXTURE_PATH.read_text(encoding="utf-8")
    assert not EMAIL_RE.search(raw)
    assert not PHONE_RE.search(raw)
    assert not PASSPORT_RE.search(raw)
    assert not SNILS_RE.search(raw)

    forbidden_tokens = [
        "иванов",
        "петров",
        "сидоров",
        "ул.",
        "улица",
        "г. ",
        "паспорт",
        "снилс",
        "тел.",
        "@",
    ]
    lowered = raw.casefold()
    for token in forbidden_tokens:
        assert token not in lowered

    # Роли обезличены.
    allowed_actor_markers = {"сторона а", "сторона б", "сторона в", "суд", "none", "null"}
    for case in cases:
        for mention in case["mentions"]:
            actor = (mention.get("actor_text") or "").casefold()
            counterparty = (mention.get("counterparty_text") or "").casefold()
            if actor:
                assert actor in allowed_actor_markers
            if counterparty:
                assert counterparty in {"сторона а", "сторона б", "сторона в"}
