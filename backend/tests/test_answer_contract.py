"""Контракт ответа: цитата или воздержание, STOP до генерации."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.answer_contract.contract import (
    AbstainReason,
    AnswerContract,
    AnswerContractSet,
    AssertionKind,
    ContractStatus,
)
from app.answer_contract.validation import (
    GenerationStoppedError,
    assert_can_generate,
    preflight,
)

TEXT = "Истец просит взыскать 120 000 руб. Решением от 12.03.2026 года."


def _pack(text: str = TEXT) -> EvidencePack:
    return EvidencePack(
        case_number="2-456/2025",
        documents={"claim.txt": text},
        items=[
            EvidenceItem(
                category="claim",
                text=text,
                source_document="claim.txt",
                source_type="claim",
                page=2,
                amounts=["120 000 руб"],
            )
        ],
    )


class TestContract:
    def test_assertion_without_citation_rejected(self) -> None:
        with pytest.raises(ValidationError):
            AnswerContract(
                answer_id="a1",
                profile="civil",
                assertion="сумма 120 000 руб",
                kind=AssertionKind.OPERATIVE_FACT,
            )

    def test_abstain_requires_reason(self) -> None:
        with pytest.raises(ValidationError):
            AnswerContract(
                answer_id="a1",
                profile="civil",
                assertion="сумма неизвестна",
                kind=AssertionKind.OPERATIVE_FACT,
                abstain=True,
            )

    def test_prompt_context_excludes_abstained(self) -> None:
        passed = AnswerContract(
            answer_id="a1",
            profile="civil",
            assertion="сумма 120 000 руб",
            kind=AssertionKind.OPERATIVE_FACT,
            citations=("[Файл: claim.txt, стр. 2]",),
            status=ContractStatus.PASSED,
        )
        abstained = AnswerContract(
            answer_id="a2",
            profile="civil",
            assertion="дата неизвестна",
            kind=AssertionKind.OPERATIVE_FACT,
            abstain=True,
            abstain_reasons=(AbstainReason.QUOTE_ABSENT,),
        )
        contracts = AnswerContractSet(
            run_id="r1", case_id="c1", profile="civil", contracts=[passed, abstained]
        )
        assert contracts.ready_to_generate is False
        context = contracts.prompt_context()
        assert "120 000" in context
        assert "дата неизвестна" not in context


class TestPreflight:
    def test_grounded_facts_pass(self) -> None:
        report = preflight(_pack(), case_id="case-1")
        assert report.can_generate is True
        assert report.contracts.prompt_context()
        assert_can_generate(report)

    def test_ungrounded_amount_blocks(self) -> None:
        pack = EvidencePack(
            documents={"claim.txt": "Истец просит взыскать сумму."},
            items=[
                EvidenceItem(
                    category="claim",
                    text="Истец просит взыскать 999 руб.",
                    source_document="claim.txt",
                    source_type="claim",
                    amounts=["999 руб"],
                )
            ],
        )
        report = preflight(pack, case_id="case-1")
        assert report.can_generate is False
        assert any(issue.code == "QUOTE_ABSENT" for issue in report.issues)
        with pytest.raises(GenerationStoppedError):
            assert_can_generate(report)

    def test_invalid_date_blocks(self) -> None:
        report = preflight(
            _pack("Заявление от 31.02.2026 года."), case_id="case-1"
        )
        assert any(issue.code == "DATE_INVALID" for issue in report.issues)
        assert report.can_generate is False

    def test_no_facts_blocks(self) -> None:
        report = preflight(
            EvidencePack(documents={"claim.txt": TEXT}), case_id="case-1"
        )
        assert any(issue.code == "NO_FACTS" for issue in report.issues)
        with pytest.raises(GenerationStoppedError):
            assert_can_generate(report)
