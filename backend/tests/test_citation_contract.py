"""Тесты для citation contract: ссылки claim -> fact/evidence/document."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.drafting.citation_contract import (
    CitationRef,
    CitationStatus,
    CitationValidation,
    ClaimCitation,
    validate_claim_citations,
)


@dataclass
class _Doc:
    id: UUID
    case_id: UUID


@dataclass
class _Fact:
    id: UUID
    case_id: UUID
    primary_evidence_span_id: UUID | None = None


@dataclass
class _Evidence:
    id: UUID
    case_id: UUID
    document_id: UUID
    quote_text: str
    page_start: int | None = None
    page_end: int | None = None
    char_start: int | None = None
    char_end: int | None = None


CASE_ID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_CASE_ID = UUID("22222222-2222-2222-2222-222222222222")
DOC_ID = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
FACT_ID = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
EVIDENCE_ID = UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")


def _base_maps() -> tuple[dict[str, _Fact], dict[str, _Evidence], dict[str, _Doc]]:
    documents = {str(DOC_ID): _Doc(id=DOC_ID, case_id=CASE_ID)}
    facts = {
        str(FACT_ID): _Fact(
            id=FACT_ID,
            case_id=CASE_ID,
            primary_evidence_span_id=EVIDENCE_ID,
        )
    }
    evidence = {
        str(EVIDENCE_ID): _Evidence(
            id=EVIDENCE_ID,
            case_id=CASE_ID,
            document_id=DOC_ID,
            quote_text="Договор займа от 10.01.2024 на сумму 100 000 рублей.",
            page_start=2,
            page_end=2,
            char_start=10,
            char_end=63,
        )
    }
    return facts, evidence, documents


def _valid_claim() -> ClaimCitation:
    return ClaimCitation(
        claim_id="C-001",
        text="Стороны заключили договор займа на 100 000 рублей.",
        fact_ids=(str(FACT_ID),),
        evidence_ids=(str(EVIDENCE_ID),),
        citation_status=CitationStatus.SUPPORTED.value,
        needs_review=False,
        refs=(
            CitationRef(
                fact_id=str(FACT_ID),
                evidence_id=str(EVIDENCE_ID),
                document_id=str(DOC_ID),
                quote="договор займа от 10.01.2024 на сумму 100 000 рублей",
                page_start=2,
                page_end=2,
                char_start=10,
                char_end=63,
            ),
        ),
    )


def test_valid_claim_passes() -> None:
    facts, evidence, documents = _base_maps()

    result = validate_claim_citations([_valid_claim()], facts, evidence, documents)

    assert isinstance(result, CitationValidation)
    assert result.ok is True
    assert result.errors == ()
    assert result.claims[0].ok is True


def test_missing_fact_and_evidence_reported() -> None:
    _, _, documents = _base_maps()
    claim = ClaimCitation(
        claim_id="C-002",
        text="Факт без источников.",
        fact_ids=("missing-fact",),
        evidence_ids=("missing-evidence",),
        citation_status=CitationStatus.SUPPORTED.value,
        needs_review=False,
    )

    result = validate_claim_citations([claim], {}, {}, documents)

    assert result.ok is False
    joined = "\n".join(result.errors)
    assert "fact_id не найден: missing-fact" in joined
    assert "evidence_id не найден: missing-evidence" in joined
    # SUPPORTED без валидных источников тоже должен ловиться через проверки.
    assert "SUPPORTED claim должен иметь fact_ids и evidence_ids" not in joined


def test_cross_case_evidence_rejected() -> None:
    facts, evidence, documents = _base_maps()
    evidence[str(EVIDENCE_ID)] = _Evidence(
        id=EVIDENCE_ID,
        case_id=OTHER_CASE_ID,
        document_id=DOC_ID,
        quote_text="Договор займа от 10.01.2024 на сумму 100 000 рублей.",
        page_start=2,
        page_end=2,
        char_start=10,
        char_end=63,
    )
    # факт оставляем в текущем кейсе, чтобы поймать рассогласование
    claim = _valid_claim()

    result = validate_claim_citations([claim], facts, evidence, documents)

    assert result.ok is False
    joined = "\n".join(result.errors)
    assert "принадлежит другому case" in joined or "принадлежат разным case" in joined


def test_quote_mismatch_rejected() -> None:
    facts, evidence, documents = _base_maps()
    claim = ClaimCitation(
        claim_id="C-003",
        text="Сумма займа 200 000 рублей.",
        fact_ids=(str(FACT_ID),),
        evidence_ids=(str(EVIDENCE_ID),),
        citation_status=CitationStatus.SUPPORTED.value,
        needs_review=False,
        refs=(
            CitationRef(
                fact_id=str(FACT_ID),
                evidence_id=str(EVIDENCE_ID),
                quote="сумма 200 000 рублей",
                page_start=2,
                page_end=2,
                char_start=10,
                char_end=63,
            ),
        ),
    )

    result = validate_claim_citations([claim], facts, evidence, documents)

    assert result.ok is False
    assert any("quote не согласована" in err for err in result.errors)


def test_unsupported_without_review_rejected() -> None:
    claim = ClaimCitation(
        claim_id="C-004",
        text="Недостаточно данных.",
        fact_ids=(),
        evidence_ids=(),
        citation_status=CitationStatus.UNSUPPORTED.value,
        needs_review=False,
    )

    result = validate_claim_citations([claim], {}, {}, {})

    assert result.ok is False
    assert any("needs_review=true" in err for err in result.errors)


def test_unverifiable_with_review_is_allowed() -> None:
    claim = ClaimCitation(
        claim_id="C-005",
        text="Требуется проверка специалистом.",
        fact_ids=(),
        evidence_ids=(),
        citation_status=CitationStatus.UNVERIFIABLE.value,
        needs_review=True,
    )

    result = validate_claim_citations([claim], {}, {}, {})

    assert result.ok is True
    assert result.errors == ()


def test_deterministic_output() -> None:
    facts, evidence, documents = _base_maps()
    claims: list[ClaimCitation | dict[str, object]] = [
        _valid_claim(),
        {
            "claim_id": "C-006",
            "text": "Плохая ссылка.",
            "fact_ids": [str(FACT_ID)],
            "evidence_ids": [str(EVIDENCE_ID)],
            "citation_status": "SUPPORTED",
            "needs_review": False,
            "refs": [
                {
                    "fact_id": str(FACT_ID),
                    "evidence_id": str(EVIDENCE_ID),
                    "quote": "не та цитата",
                    "page_start": 2,
                }
            ],
        },
    ]

    first = validate_claim_citations(claims, facts, evidence, documents)
    second = validate_claim_citations(claims, facts, evidence, documents)

    assert first == second
    assert first.to_dict() == second.to_dict()


def test_page_and_offset_mismatch_rejected() -> None:
    facts, evidence, documents = _base_maps()
    claim = ClaimCitation(
        claim_id="C-007",
        text="Ссылка с неверными координатами.",
        fact_ids=(str(FACT_ID),),
        evidence_ids=(str(EVIDENCE_ID),),
        citation_status=CitationStatus.SUPPORTED.value,
        refs=(
            CitationRef(
                fact_id=str(FACT_ID),
                evidence_id=str(EVIDENCE_ID),
                quote="Договор займа от 10.01.2024",
                page_start=3,
                char_start=999,
                char_end=1005,
            ),
        ),
    )

    result = validate_claim_citations([claim], facts, evidence, documents)

    assert result.ok is False
    joined = "\n".join(result.errors)
    assert "page_start не совпадает" in joined
    assert "char_start не совпадает" in joined
