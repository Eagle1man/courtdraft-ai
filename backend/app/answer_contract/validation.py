"""Детерминированный preflight до вызова модели.

Правило простое: в промпт попадают только факты, у которых есть цитата в
исходном документе и которые прошли арифметическую/календарную проверку.
остальные получают abstain и блокируют генерацию.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.agents.evidence_pack import EvidencePack

from .contract import (
    AbstainReason,
    AnswerContract,
    AnswerContractSet,
    AssertionKind,
    ContractStatus,
)
from .facts import ExtractedFact, FactKind, from_pack

_AMOUNT_DIGITS = re.compile(r"[^\d,]")


class PreflightIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    fact_id: str = ""
    blocking: bool = True


class PreflightReport(BaseModel):
    run_id: str
    case_id: str
    issues: list[PreflightIssue] = Field(default_factory=list)
    contracts: AnswerContractSet
    can_generate: bool = True


class GenerationStoppedError(Exception):
    """Факты не прошли проверку: генерация запрещена."""

    def __init__(self, report: PreflightReport) -> None:
        blocking = sum(1 for item in report.issues if item.blocking)
        super().__init__(f"answer contract STOP: {blocking} blocking")
        self.report = report

    @property
    def blocking(self) -> list[PreflightIssue]:
        return [item for item in self.report.issues if item.blocking]


def _valid_amount(value: str) -> bool:
    raw = _AMOUNT_DIGITS.sub("", value).replace(",", ".")
    try:
        return float(raw) > 0
    except ValueError:
        return False


def _valid_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%d.%m.%Y")  # noqa: DTZ007
    except ValueError:
        return False
    return True


def _contract(fact: ExtractedFact, reasons: list[AbstainReason]) -> AnswerContract:
    if reasons:
        return AnswerContract(
            answer_id=fact.fact_id,
            profile="civil",
            assertion=fact.assertion,
            kind=AssertionKind.OPERATIVE_FACT,
            abstain=True,
            abstain_reasons=tuple(reasons),
            status=ContractStatus.ABSTAINED,
        )
    return AnswerContract(
        answer_id=fact.fact_id,
        profile="civil",
        assertion=fact.assertion,
        kind=AssertionKind.OPERATIVE_FACT,
        citations=(f"[Файл: {fact.source_document}]",),
        status=ContractStatus.PASSED,
    )


def preflight(
    pack: EvidencePack,
    *,
    case_id: str,
    run_id: str = "",
) -> PreflightReport:
    """Проверить извлечённые факты до генерации."""
    extracted = from_pack(pack, case_id=case_id)
    issues: list[PreflightIssue] = []
    contracts: list[AnswerContract] = []

    for fact in extracted.facts:
        reasons: list[AbstainReason] = []
        if not fact.grounded:
            reasons.append(AbstainReason.QUOTE_ABSENT)
            issues.append(
                PreflightIssue(
                    code="QUOTE_ABSENT",
                    message=f"цитата факта {fact.fact_id} не найдена в источнике",
                    fact_id=fact.fact_id,
                )
            )
        if fact.kind is FactKind.AMOUNT and not _valid_amount(fact.value):
            reasons.append(AbstainReason.AMOUNT_INVALID)
            issues.append(
                PreflightIssue(
                    code="AMOUNT_INVALID",
                    message=f"сумма факта {fact.fact_id} не разбирается",
                    fact_id=fact.fact_id,
                )
            )
        if fact.kind is FactKind.DATE and not _valid_date(fact.value):
            reasons.append(AbstainReason.DATE_INVALID)
            issues.append(
                PreflightIssue(
                    code="DATE_INVALID",
                    message=f"дата факта {fact.fact_id} невалидна",
                    fact_id=fact.fact_id,
                )
            )
        contracts.append(_contract(fact, reasons))

    if not extracted.facts:
        issues.append(
            PreflightIssue(
                code="NO_FACTS",
                message="в пакете нет фактов с цитатами — генерировать не из чего",
            )
        )
    for gap in extracted.gaps:
        issues.append(PreflightIssue(code="GAP", message=gap, blocking=False))

    digest = hashlib.sha256(
        "|".join(item.fact_id for item in extracted.facts).encode("utf-8")
    ).hexdigest()[:12]
    effective_run_id = run_id or f"ac-{case_id[:8]}-{digest}"
    contract_set = AnswerContractSet(
        run_id=effective_run_id,
        case_id=case_id,
        profile="civil",
        contracts=contracts,
    )
    can_generate = not any(item.blocking for item in issues)
    return PreflightReport(
        run_id=effective_run_id,
        case_id=case_id,
        issues=issues,
        contracts=contract_set,
        can_generate=can_generate,
    )


def assert_can_generate(report: PreflightReport) -> None:
    """STOP до generate, если есть блокирующие замечания."""
    if not report.can_generate:
        raise GenerationStoppedError(report)
