from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.drafting.claim_model import ClaimModel
    from app.ingestion.passport import CasePassport

FIX = Path(__file__).resolve().parent / "fixtures" / "case_2-101-2025"


def _render() -> tuple[ClaimModel, str, CasePassport]:
    from app.drafting.claim_model import ClaimModel
    from app.drafting.claim_render import render_claim
    from app.ingestion.passport import CasePassport

    passport = CasePassport.model_validate(
        json.loads((FIX / "00-ПАСПОРТ-ДЕЛА.json").read_text(encoding="utf-8"))
    )
    model = ClaimModel.from_passport(passport.as_dict())
    return model, render_claim(model).text, passport


def test_golden_has_no_p0() -> None:
    from app.verification.claim_model_checks import REQUIRED_CHECKS, verify_claim_model

    model, text, passport = _render()
    result = verify_claim_model(model, text, passport=passport)
    assert result.p0_count == 0, [f.reason for f in result.findings if f.severity == "P0"]
    assert set(result.executed) == set(REQUIRED_CHECKS)


def test_price_29_is_blocked() -> None:
    from app.verification.claim_model_checks import verify_claim_model
    from app.verification.engine import VerificationStatus

    model, text, passport = _render()
    broken = text.replace("100 263 (Сто тысяч двести шестьдесят три) рубля 29 копеек", "29")
    result = verify_claim_model(model, broken, passport=passport)
    assert result.p0_count > 0
    assert result.to_report().status is VerificationStatus.BLOCKED


def test_broken_number_is_p0() -> None:
    from app.verification.claim_model_checks import verify_claim_model

    model, text, passport = _render()
    result = verify_claim_model(model, text.replace("90 000,00", "9 0 000,00"), passport=passport)
    assert any(f.code == "X12" and f.severity == "P0" for f in result.findings)


def test_final_mode_blocks_missing_addresses() -> None:
    from app.verification.claim_model_checks import verify_claim_model

    model, text, passport = _render()
    result = verify_claim_model(model, text, passport=passport, mode="final")
    assert any(f.code == "X13" and f.severity == "P0" for f in result.findings)


def test_merge_law_not_found_dedupes_same_norm() -> None:
    from app.verification.claim_model_checks import merge_law_not_found
    from app.verification.engine import (
        Issue,
        IssueType,
        Severity,
        VerificationReport,
        VerificationStatus,
    )

    report = VerificationReport(status=VerificationStatus.PASS)
    same_norm = [
        Issue(
            type=IssueType.LAW_NOT_FOUND,
            severity=Severity.HIGH,
            text=f"упоминание {i}: ст. 333 ГК РФ",
            reason="Ссылка на ст. 333 ГК РФ не подтверждена: статья отсутствует в банке законодательства",
            section=f"section_{i % 3}",
        )
        for i in range(6)
    ]

    merged = merge_law_not_found(report, same_norm)

    law_issues = [i for i in merged.issues if i.type is IssueType.LAW_NOT_FOUND]
    assert len(law_issues) == 1
    assert merged.claim_proof_summary["law_not_found_count"] == 1
    assert merged.status is VerificationStatus.BLOCKED


def test_merge_law_not_found_keeps_different_norms() -> None:
    from app.verification.claim_model_checks import merge_law_not_found
    from app.verification.engine import (
        Issue,
        IssueType,
        Severity,
        VerificationReport,
        VerificationStatus,
    )

    report = VerificationReport(status=VerificationStatus.PASS)
    issues = [
        Issue(
            type=IssueType.LAW_NOT_FOUND,
            severity=Severity.HIGH,
            text="фрагмент 1",
            reason="Ссылка на ст. 333 ГК РФ не подтверждена: статья отсутствует в банке законодательства",
        ),
        Issue(
            type=IssueType.LAW_NOT_FOUND,
            severity=Severity.HIGH,
            text="фрагмент 2",
            reason="Ссылка на ст. 404 ГК РФ не подтверждена: статья отсутствует в банке законодательства",
        ),
    ]

    merged = merge_law_not_found(report, [issues[0]] * 6 + [issues[1]])

    law_issues = [i for i in merged.issues if i.type is IssueType.LAW_NOT_FOUND]
    assert len(law_issues) == 2
    assert merged.claim_proof_summary["law_not_found_count"] == 2
