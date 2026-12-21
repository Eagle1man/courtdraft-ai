"""Тесты гейта human-gold при вердикте «УТОЧНИТЬ» (CLARIFY).

Фокус: поведение build_human_gold/validate_verdicts при наличии CLARIFY.
Существующий test_gold_adjudicate.py уже покрывает часть сценариев через CLI
(confirm+complete, confirm+CLARIFY, no-confirm без CLARIFY). Здесь дополняем:
- прямой вызов функций (не CLI);
- явная проверка coverage при CLARIFY;
- CLARIFY без confirm (тот же набор, confirm=False).
"""

from __future__ import annotations

from scripts.gold_adjudicate import (
    VERDICT_CLARIFY,
    VERDICT_NO,
    VERDICT_YES,
    CanonicalDefect,
    VerdictRecord,
    build_human_gold,
    validate_verdicts,
)


def _defects() -> list[CanonicalDefect]:
    # Минимальный набор дефектов; doc_index/код/вид не влияют на гейт.
    return [
        CanonicalDefect(defect_id="d-01", index=1, doc_index=16, expected_code="AMOUNT_CONFLICT", kind="amount_conflict"),
        CanonicalDefect(defect_id="d-02", index=2, doc_index=4, expected_code="PROTOCOL_SIGNATURE", kind="protocol_signature"),
        CanonicalDefect(defect_id="d-03", index=3, doc_index=5, expected_code="EVIDENCE_NO_COUNSEL", kind="evidence_no_counsel"),
    ]


def _verdicts(*items: tuple[str, str], comment: str = "") -> list[VerdictRecord]:
    return [
        VerdictRecord(defect_id=defect_id, verdict=verdict, comment=comment, source="test")
        for defect_id, verdict in items
    ]


def _full_yes(defects: list[CanonicalDefect]) -> list[VerdictRecord]:
    return [VerdictRecord(defect_id=d.defect_id, verdict=VERDICT_YES, comment="ok", source="test") for d in defects]


def test_full_set_confirmed_without_clarify_is_complete_and_allowed() -> None:
    """Полный набор без УТОЧНИТЬ + confirm=True -> complete, claims_allowed=True."""
    defects = _defects()
    verdicts = _full_yes(defects)

    assert validate_verdicts(verdicts, defects=defects) == []

    result = build_human_gold(
        defects=defects,
        verdicts=verdicts,
        case_id="case-1-247-2026",
        reviewer="lawyer-1",
        reviewed_at="2026-12-11T10:00:00Z",
        confirm=True,
    )

    assert result["status"] == "complete"
    assert result["claims_allowed"] is True
    assert result["coverage"] == {"marked": 3, "total": 3}


def test_clarify_with_confirm_is_incomplete_and_gate_closed() -> None:
    """Один УТОЧНИТЬ + confirm=True -> incomplete, claims_allowed=False (гейт закрыт)."""
    defects = _defects()
    verdicts = _verdicts(
        ("d-01", VERDICT_YES),
        ("d-02", VERDICT_CLARIFY),
        ("d-03", VERDICT_NO),
        comment="нужна проверка",
    )

    # Набор валиден по составу (CLARIFY — допустимый вердикт, а не ошибка валидации).
    assert validate_verdicts(verdicts, defects=defects) == []

    result = build_human_gold(
        defects=defects,
        verdicts=verdicts,
        case_id="case-1-247-2026",
        reviewer="lawyer-1",
        reviewed_at="2026-12-11T10:00:00Z",
        confirm=True,
    )

    assert result["status"] == "incomplete"
    assert result["claims_allowed"] is False
    # Даже при confirm гейт не должен открыться, пока есть CLARIFY.
    assert result["claims_allowed"] is not True


def test_clarify_without_confirm_is_incomplete_and_gate_closed() -> None:
    """Тот же набор с УТОЧНИТЬ, но без confirm -> incomplete, claims_allowed=False."""
    defects = _defects()
    verdicts = _verdicts(
        ("d-01", VERDICT_YES),
        ("d-02", VERDICT_CLARIFY),
        ("d-03", VERDICT_NO),
    )

    result = build_human_gold(
        defects=defects,
        verdicts=verdicts,
        case_id="case-1-247-2026",
        reviewer="lawyer-1",
        reviewed_at="2026-12-11T10:00:00Z",
        confirm=False,
    )

    assert result["status"] == "incomplete"
    assert result["claims_allowed"] is False


def test_clarify_does_not_break_coverage_count() -> None:
    """Coverage отражает факт разметки: marked == total даже при наличии УТОЧНИТЬ."""
    defects = _defects()
    verdicts = _verdicts(
        ("d-01", VERDICT_CLARIFY),
        ("d-02", VERDICT_YES),
        ("d-03", VERDICT_CLARIFY),
    )

    assert validate_verdicts(verdicts, defects=defects) == []

    result = build_human_gold(
        defects=defects,
        verdicts=verdicts,
        case_id="case-1-247-2026",
        reviewer="lawyer-1",
        reviewed_at="2026-12-11T10:00:00Z",
        confirm=True,
    )

    assert result["coverage"] == {"marked": 3, "total": 3}
    assert result["coverage"]["marked"] == result["coverage"]["total"]
    # Покрытие полное, но гейт всё равно закрыт из-за CLARIFY.
    assert result["status"] == "incomplete"
    assert result["claims_allowed"] is False
