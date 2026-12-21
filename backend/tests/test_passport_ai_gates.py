"""Гейты паспорта: совместимость с генератором иска и список пробелов."""

from __future__ import annotations

from app.passport_ai.service import gaps_of
from app.passport_ai.validators import claim_model_findings


def test_claim_model_gate_flags_incomplete_draft() -> None:
    findings = claim_model_findings({"schema": "case-passport/3.1"})
    assert findings
    assert findings[0]["code"] == "CLAIM_MODEL"
    assert findings[0]["level"] == "error"


def test_gaps_of_lists_required_empty_fields() -> None:
    fields = [
        {"role": "loan", "required": True, "value": None},
        {"role": "repaid", "required": False, "value": None},
        {"role": "court", "required": True, "value": "Суд"},
    ]
    gaps = gaps_of(fields, [])
    assert gaps == ["не заполнено: loan"]


def test_gaps_of_includes_required_empty_validation_messages() -> None:
    validation = [
        {"level": "error", "code": "REQUIRED_EMPTY", "message": "пусто: due_date"},
        {"level": "warning", "code": "OTHER", "message": "не важно"},
    ]
    gaps = gaps_of([], validation)
    assert gaps == ["пусто: due_date"]
