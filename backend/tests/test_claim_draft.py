"""Детерминированные сценарии иска: конструктор, паспорт и повторная проверка."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.draft_agent import DraftResult
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.claim_draft import generate_claim_draft, verify_claim_draft
from app.ingestion.passport import CasePassport
from app.models.entities import DraftVersion
from app.verification.claim_model_checks import REQUIRED_CHECKS
from app.verification.engine import (
    Issue,
    IssueType,
    Severity,
    VerificationReport,
    VerificationStatus,
)
from app.verification.recheck import draft_from_version, recheck_version
from app.verification.state_fee import claim_fee

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "case_2-101-2025"


def _passport_text() -> str:
    return (FIXTURES / "00-ПАСПОРТ-ДЕЛА.json").read_text(encoding="utf-8")


def _claim_data() -> dict[str, object]:
    return {
        "court_name": "Демонстрационный районный суд",
        "plaintiff": {
            "name": "Иванов Иван Иванович",
            "address": "г. Демонстрационный, ул. Примерная, д. 1",
        },
        "defendant": {
            "name": "ООО «Пример»",
            "address": "г. Демонстрационный, ул. Образцовая, д. 2",
        },
        "demands": [
            {
                "kind": "debt",
                "amount": "150000",
                "description": "Взыскать задолженность по договору поставки",
                "basis": "договор поставки № 1",
            },
            {
                "kind": "penalty",
                "amount": "5000",
                "description": "Взыскать неустойку",
                "basis": "расчёт неустойки",
            },
        ],
        "facts": [
            {
                "date": "01.06.2026",
                "text": "Ответчик получил товар по договору поставки.",
                "source_document": "01_contract.txt",
            }
        ],
        "contract": {"number": "1", "date": "01.05.2026", "subject": "поставка товара"},
        "attachments": [{"name": "Договор поставки", "copies": 2}],
    }


def _passport_pack() -> EvidencePack:
    """Пакет с паспортом и его перечнем норм как размеченным источником."""
    passport_text = _passport_text()
    passport = CasePassport.model_validate_json(passport_text)
    legal_text = "\n".join([*passport.law.material, *passport.law.procedural])
    return EvidencePack(
        documents={"00-ПАСПОРТ-ДЕЛА.json": passport_text},
        items=[
            EvidenceItem(
                category="legal_position",
                text=legal_text,
                source_document="00-ПАСПОРТ-ДЕЛА.json",
                source_type="PASSPORT",
            )
        ],
    )


@pytest.mark.asyncio
async def test_claim_data_without_passport_builds_sections_and_calculations() -> None:
    pack = EvidencePack(case_number="CLAIM-DATA-1", court_name="Карточка дела")
    case = SimpleNamespace(court_name="Карточка дела", category="contract_work")

    first = await generate_claim_draft(pack, {}, case=case, claim_data=_claim_data())
    second = await generate_claim_draft(pack, {}, case=case, claim_data=_claim_data())

    assert first.provider == "rules"
    assert first.text == second.text
    assert "Цена иска: 155000 руб." in first.text
    assert "Итого: 155000 руб." in first.text
    assert "Взыскать задолженность по договору поставки в размере 150000 руб." in first.text
    assert "Взыскать неустойку в размере 5000 руб." in first.text
    assert "01_contract.txt" in first.text
    assert "Договор поставки" in first.text
    assert "Карточка дела" not in first.text
    fee = claim_fee(155000).amount
    assert "Государственная пошлина (расчёт," in first.text
    assert f": {fee} руб." in first.text
    assert {section.key for section in first.sections} == {
        "header",
        "parties",
        "price",
        "facts",
        "legal_basis",
        "calculation",
        "request",
        "attachments",
        "signature",
    }
    assert all(section.built_by == "rules" for section in first.sections)


@pytest.mark.asyncio
async def test_claim_data_missing_values_are_marked_not_invented() -> None:
    result = await generate_claim_draft(EvidencePack(), {}, claim_data={})

    assert "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ" in result.text
    assert "[наименование суда — ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ]" in result.text
    assert "[ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ: ФИО/наименование]" in result.text
    assert "[ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ: изложите факты" in result.text
    assert "[ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ: требование]" in result.text
    attachments = next(section for section in result.sections if section.key == "attachments")
    assert attachments.needs_review
    assert attachments.gaps
    assert "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ: перечень приложений" in attachments.text
    assert "Копии искового заявления для ответчика" not in result.text
    assert result.sections_needing_review


@pytest.mark.asyncio
async def test_decimal_amount_is_exact_in_calculation_and_request_sections() -> None:
    claim_data = _claim_data()
    claim_data["demands"] = [
        {
            "kind": "debt",
            "amount": Decimal("1234567.89"),
            "description": "Взыскать задолженность",
            "basis": "расчёт по договору",
        }
    ]

    result = await generate_claim_draft(EvidencePack(), {}, claim_data=claim_data)

    calculation = next(section.text for section in result.sections if section.key == "calculation")
    request = next(section.text for section in result.sections if section.key == "request")
    assert "- Взыскать задолженность: 1234567.89 руб." in calculation
    assert "Итого: 1234567.89 руб." in calculation
    assert "Взыскать задолженность в размере 1234567.89 руб." in request
    assert "1.23457e+06" not in calculation + request
    assert "1234567.89" in result.text


@pytest.mark.asyncio
async def test_passport_scenario_remains_golden_and_has_claim_proof_summary() -> None:
    pack = _passport_pack()

    result = await generate_claim_draft(pack, {}, claim_data={"court_name": "Чужой суд"})
    report = verify_claim_draft(result, pack)

    expected = (FIXTURES / "expected_claim.txt").read_text(encoding="utf-8").strip()
    assert result.text.strip() == expected
    assert "Чужой суд" not in result.text
    assert report.claim_proof_summary["document_kind"] == "claim"
    assert set(report.claim_proof_summary["checks_executed"]) == set(REQUIRED_CHECKS)
    assert report.claim_proof_summary["p0_count"] == 0


@pytest.mark.asyncio
async def test_initial_claim_verification_blocks_invented_article() -> None:
    pack = _passport_pack()
    result = await generate_claim_draft(pack, {})
    expected = (FIXTURES / "expected_claim.txt").read_text(encoding="utf-8").strip()
    changed = expected.replace("ст. 395", "ст. 1999")
    result.text_override = changed
    # Общий verifier читает разделы, поэтому правка тестового черновика
    # должна быть видна и ему, а не только строгому claim-verifier.
    for section in result.sections:
        section.text = section.text.replace("ст. 395", "ст. 1999")

    report = verify_claim_draft(result, pack)

    law_issues = [
        issue for issue in report.issues if issue.type is IssueType.LAW_NOT_FOUND
    ]
    assert report.status is VerificationStatus.BLOCKED
    assert len(law_issues) == 1
    assert "1999" in law_issues[0].reason
    assert report.claim_proof_summary["law_not_found_count"] == 1


def test_recheck_claim_uses_saved_text_and_strict_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.verification import recheck as recheck_module

    passport_text = _passport_text()
    passport = CasePassport.model_validate_json(passport_text)
    pack = _passport_pack()
    expected = (FIXTURES / "expected_claim.txt").read_text(encoding="utf-8")
    version = DraftVersion(
        version=1,
        text=expected,
        citations=[{"key": "header", "name": "Шапка", "text": expected}],
    )

    generic_calls: list[object] = []

    def fake_generic(*args: object, **kwargs: object) -> VerificationReport:
        generic_calls.append(args[0])
        return VerificationReport()

    monkeypatch.setattr(recheck_module, "verify_draft", fake_generic)
    draft = draft_from_version(version)
    report = recheck_version(version, pack, document_kind="claim", passport=passport)

    assert draft.text_override == expected
    assert len(generic_calls) == 1
    assert isinstance(generic_calls[0], DraftResult)
    assert generic_calls[0].text_override == expected
    assert generic_calls[0].sections[0].built_by == "model"
    assert report.claim_proof_summary["document_kind"] == "claim"
    assert set(report.claim_proof_summary["checks_executed"]) == set(REQUIRED_CHECKS)
    assert report.claim_proof_summary["p0_count"] == 0


def test_draft_from_version_restores_rule_built_sections() -> None:
    version = DraftVersion(
        version=1,
        text="Факт из материалов дела.",
        citations=[
            {
                "key": "facts",
                "name": "Обстоятельства",
                "text": "Факт из материалов дела.",
                "built_by": "rules",
            }
        ],
    )

    restored = draft_from_version(version)

    assert restored.sections[0].built_by == "rules"
    assert restored.text_override == version.text


def test_recheck_claim_detects_changed_total() -> None:
    passport_text = _passport_text()
    passport = CasePassport.model_validate_json(passport_text)
    pack = _passport_pack()
    expected = (FIXTURES / "expected_claim.txt").read_text(encoding="utf-8")
    lines = expected.splitlines()
    changed = "\n".join(
        "Всего к взысканию: 1 (Один) рубль." if line.startswith("Всего к взысканию:") else line
        for line in lines
    )
    version = DraftVersion(version=2, text=changed, citations=[])

    report = recheck_version(version, pack, document_kind="claim", passport=passport)

    assert report.status is VerificationStatus.BLOCKED
    assert any(issue.reason.startswith("X02:") for issue in report.issues)
    assert report.claim_proof_summary["p0_count"] > 0


def test_recheck_claim_merges_only_law_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.verification import recheck as recheck_module

    passport = CasePassport.model_validate_json(_passport_text())
    pack = _passport_pack()
    expected = (FIXTURES / "expected_claim.txt").read_text(encoding="utf-8")
    version = DraftVersion(version=3, text=expected, citations=[])
    generic = VerificationReport(status=VerificationStatus.REVIEW_REQUIRED)
    generic.issues.extend(
        [
            Issue(
                type=IssueType.LAW_NOT_FOUND,
                severity=Severity.HIGH,
                text="ст. 999 ГК РФ",
                reason="ссылка на ст. 999 ГК РФ не подтверждена",
                section="claim",
            ),
            Issue(
                type=IssueType.UNSUPPORTED_CLAIM,
                severity=Severity.CRITICAL,
                text="постороннее замечание",
                reason="не относится к профилю иска",
                section="operative",
            ),
        ]
    )
    monkeypatch.setattr(recheck_module, "verify_draft", lambda *args, **kwargs: generic)

    report = recheck_version(version, pack, document_kind="claim", passport=passport)

    assert report.status is VerificationStatus.BLOCKED
    assert any(issue.type is IssueType.LAW_NOT_FOUND for issue in report.issues)
    assert not any(issue.type is IssueType.UNSUPPORTED_CLAIM for issue in report.issues)
    assert all(
        issue.type is IssueType.LAW_NOT_FOUND or issue.reason.startswith("X")
        for issue in report.issues
    )
    assert report.claim_proof_summary["law_not_found_count"] == 1
    assert report.claim_proof_summary["p0_count"] == 1
    assert report.claim_proof_summary["document_status"] == "BLOCKED"


def test_recheck_claim_blocks_invented_article_395_replaced_by_1999() -> None:
    passport = CasePassport.model_validate_json(_passport_text())
    pack = _passport_pack()
    expected = (FIXTURES / "expected_claim.txt").read_text(encoding="utf-8")
    changed = expected.replace("ст. 395", "ст. 1999")
    version = DraftVersion(version=4, text=changed, citations=[])

    report = recheck_version(version, pack, document_kind="claim", passport=passport)

    law_issues = [issue for issue in report.issues if issue.type is IssueType.LAW_NOT_FOUND]
    assert report.status is VerificationStatus.BLOCKED
    assert law_issues
    assert report.claim_proof_summary["p0_count"] == len(law_issues)
    assert all("1999" in issue.reason for issue in law_issues)
    assert all(
        issue.type is IssueType.LAW_NOT_FOUND or issue.reason.startswith("X")
        for issue in report.issues
    )


def test_recheck_default_still_uses_generic_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.verification import recheck as recheck_module

    expected = VerificationReport()
    calls: list[tuple[object, ...]] = []

    def fake_verify(*args: object, **kwargs: object) -> VerificationReport:
        calls.append((args, kwargs))
        return expected

    monkeypatch.setattr(recheck_module, "verify_draft", fake_verify)
    version = DraftVersion(version=1, text="Текст проекта", citations=[])

    report = recheck_version(version, EvidencePack())

    assert report is expected
    assert len(calls) == 1


def test_claim_data_without_passport_is_blocked_with_claim_summary() -> None:
    draft = draft_from_version(DraftVersion(version=1, text="Черновик иска", citations=[]))

    report = verify_claim_draft(draft, EvidencePack(), claim_data=_claim_data())

    assert report.status is VerificationStatus.BLOCKED
    assert report.claim_proof_summary["document_kind"] == "claim"
    assert report.claim_proof_summary["p0_count"] == 1
    assert any(issue.reason.startswith("X13:") for issue in report.issues)

@pytest.mark.asyncio
async def test_claim_without_passport_and_without_claim_data_returns_clear_gap() -> None:
    pack = EvidencePack(case_number="A-1", court_name="Суд")

    result = await generate_claim_draft(pack, {}, case=None, claim_data=None)

    assert result.provider == "rules"
    assert result.sections
    assert result.sections[0].needs_review is True
    assert result.sections[0].gaps
    text = result.text
    assert "Для проекта иска нужен паспорт дела" in text
    assert "00-ПАСПОРТ-ДЕЛА.json" in text
    assert "POST /api/cases/{id}/claim" in text
    assert "PUT /api/cases/{id}/passport" in text
    assert "ClaimModelError" not in text
    # Не выдумываем данные: никаких фиктивных реквизитов/сумм.
    assert "150000" not in text
    assert "Иванов Иван" not in text

