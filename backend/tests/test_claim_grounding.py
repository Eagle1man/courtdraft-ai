"""Тесты для claim_grounding: извлечение и grounding-проверка claims."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.drafting.citation_contract import CitationStatus
from app.drafting.claim_grounding import (
    GroundingResult,
    extract_claims,
    ground_claims,
    normalize_quote,
    quote_matches_source,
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

SOURCE_TEXT = (
    "Договор займа от 10.01.2024 подтверждает передачу суммы 100 000 рублей. "
    "Возврат не произведён в установленный срок."
)


def _maps() -> tuple[dict[str, _Fact], dict[str, _Evidence], dict[str, _Doc], dict[str, str]]:
    facts = {str(FACT_ID): _Fact(id=FACT_ID, case_id=CASE_ID, primary_evidence_span_id=EVIDENCE_ID)}
    evidence = {
        str(EVIDENCE_ID): _Evidence(
            id=EVIDENCE_ID,
            case_id=CASE_ID,
            document_id=DOC_ID,
            quote_text="передачу суммы 100 000 рублей",
            page_start=1,
            page_end=1,
            char_start=40,
            char_end=69,
        )
    }
    documents = {str(DOC_ID): _Doc(id=DOC_ID, case_id=CASE_ID)}
    sources = {str(EVIDENCE_ID): SOURCE_TEXT}
    return facts, evidence, documents, sources


def _supported_claim() -> dict[str, Any]:
    return {
        "claim_id": "C-1",
        "text": "Сумма займа передана.",
        "fact_ids": [str(FACT_ID)],
        "evidence_ids": [str(EVIDENCE_ID)],
        "citation_status": "SUPPORTED",
        "needs_review": False,
        "refs": [
            {
                "fact_id": str(FACT_ID),
                "evidence_id": str(EVIDENCE_ID),
                "document_id": str(DOC_ID),
                "quote": "передачу суммы 100 000 рублей",
                "page_start": 1,
                "page_end": 1,
                "char_start": 40,
                "char_end": 69,
            }
        ],
    }


def test_extract_claims_from_top_level_and_sections() -> None:
    answer = {
        "claims": [_supported_claim()],
        "sections": [
            {
                "section_id": "s1",
                "claims": [
                    {
                        "claim_id": "C-2",
                        "text": "Возврат не произведён.",
                        "fact_ids": [str(FACT_ID)],
                        "evidence_ids": [str(EVIDENCE_ID)],
                        "citation_status": "UNSUPPORTED",
                        "needs_review": True,
                    }
                ],
            }
        ],
    }

    claims = extract_claims(answer)

    assert [c["claim_id"] for c in claims] == ["C-1", "C-2"]
    assert claims[0]["text"] == "Сумма займа передана."
    assert claims[1]["citation_status"] == "UNSUPPORTED"


def test_extract_claims_missing_fields_are_marked_not_invented() -> None:
    answer = {"claims": [{"claim_id": "C-x"}]}

    claims = extract_claims(answer)

    assert len(claims) == 1
    claim = claims[0]
    assert claim["claim_id"] == "C-x"
    assert claim["text"] == ""
    assert claim["fact_ids"] == []
    assert claim["evidence_ids"] == []
    # Без статуса используем безопасный дефолт UNSUPPORTED, но поле помечаем.
    assert claim["citation_status"] == CitationStatus.UNSUPPORTED.value
    assert "missing_text" in claim["extraction_errors"]
    assert "missing_fact_ids" in claim["extraction_errors"]
    assert "missing_evidence_ids" in claim["extraction_errors"]


def test_extract_claims_marks_duplicate_claim_id() -> None:
    answer = {
        "claims": [
            {"claim_id": "C-dup", "text": "Первый", "fact_ids": [], "evidence_ids": []},
            {"claim_id": "C-dup", "text": "Второй", "fact_ids": [], "evidence_ids": []},
        ]
    }

    claims = extract_claims(answer)

    assert claims[0].get("duplicate_claim_id") is not True
    assert claims[1].get("duplicate_claim_id") is True
    assert "duplicate_claim_id" in claims[1]["extraction_errors"]


def test_normalize_quote_and_exact_match() -> None:
    quote = "  «Передачу   суммы 100 000 рублей»  "
    source = "Договор подтверждает передачу суммы 100 000 рублей."

    assert normalize_quote(quote) == "передачу суммы 100 000 рублей"
    assert quote_matches_source(quote, source) is True


def test_quote_normalized_mismatch_returns_false() -> None:
    quote = "передачу суммы 200 000 рублей"
    source = SOURCE_TEXT

    assert quote_matches_source(quote, source) is False


def test_quote_matches_source_with_ellipsis() -> None:
    quote = "Договор займа от 10.01.2024 ... Возврат не произведён"
    source = SOURCE_TEXT

    assert quote_matches_source(quote, source) is True


def test_ground_claims_supported_valid_claim() -> None:
    facts, evidence, documents, sources = _maps()

    result = ground_claims(
        [_supported_claim()],
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    assert isinstance(result, GroundingResult)
    assert result.ok is True
    assert result.needs_review is False
    assert result.counts[CitationStatus.SUPPORTED.value] == 1
    assert result.claims[0].status == CitationStatus.SUPPORTED.value


def test_ground_claims_invented_evidence_id_downgrades_supported() -> None:
    facts, _, documents, sources = _maps()
    claim = _supported_claim()
    claim["evidence_ids"] = ["invented-evidence"]
    claim["refs"][0]["evidence_id"] = "invented-evidence"

    result = ground_claims(
        [claim],
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id={},
        documents_by_id=documents,
    )

    assert result.ok is False
    assert result.claims[0].status != CitationStatus.SUPPORTED.value
    assert result.claims[0].needs_review is True
    assert result.claims[0].downgraded_from == CitationStatus.SUPPORTED.value
    assert any("evidence_id не найден" in e for e in result.errors)


def test_ground_claims_wrong_document_downgrades_supported() -> None:
    facts, evidence, documents, sources = _maps()
    claim = _supported_claim()
    claim["refs"][0]["document_id"] = "dddddddd-dddd-dddd-dddd-dddddddddddd"

    result = ground_claims(
        [claim],
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    assert result.claims[0].status != CitationStatus.SUPPORTED.value
    assert result.claims[0].needs_review is True
    assert any("document_id" in e for e in result.errors)


def test_ground_claims_supported_without_refs_or_sources_is_downgraded() -> None:
    claim = {
        "claim_id": "C-empty",
        "text": "Утверждение без опоры.",
        "fact_ids": [],
        "evidence_ids": [],
        "citation_status": "SUPPORTED",
        "needs_review": False,
    }

    result = ground_claims(
        [claim],
        evidence_context=None,
        sources_by_evidence_id={},
        facts_by_id={},
        evidence_by_id={},
        documents_by_id={},
    )

    assert result.ok is False
    assert result.claims[0].status in {
        CitationStatus.UNSUPPORTED.value,
        CitationStatus.UNVERIFIABLE.value,
    }
    assert result.claims[0].needs_review is True
    assert result.claims[0].downgraded_from == CitationStatus.SUPPORTED.value


def test_ground_claims_unsupported_stays_unsupported() -> None:
    claim = {
        "claim_id": "C-u",
        "text": "Факт не подтверждён.",
        "fact_ids": [],
        "evidence_ids": [],
        "citation_status": "UNSUPPORTED",
        "needs_review": True,
    }

    result = ground_claims(
        [claim],
        evidence_context=None,
        sources_by_evidence_id={},
        facts_by_id={},
        evidence_by_id={},
        documents_by_id={},
    )

    assert result.claims[0].status == CitationStatus.UNSUPPORTED.value
    assert result.claims[0].needs_review is True
    assert result.counts[CitationStatus.UNSUPPORTED.value] == 1

def test_ground_claims_supported_but_quote_not_in_source_downgrades() -> None:
    facts, evidence, documents, _ = _maps()
    claim = _supported_claim()
    # Цитата есть в evidence/ref, но в source текста этой цитаты нет.
    bad_sources = {str(EVIDENCE_ID): "Совсем другой текст без нужной фразы."}

    result = ground_claims(
        [claim],
        evidence_context=None,
        sources_by_evidence_id=bad_sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    assert result.ok is False
    assert result.claims[0].status != CitationStatus.SUPPORTED.value
    assert result.claims[0].needs_review is True
    assert any("quote не найден в source" in err for err in result.errors)


def test_ground_claims_counts_are_aggregated() -> None:
    facts, evidence, documents, sources = _maps()
    supported = _supported_claim()
    unsupported = {
        "claim_id": "C-u",
        "text": "Нет подтверждения.",
        "fact_ids": [],
        "evidence_ids": [],
        "citation_status": "UNSUPPORTED",
        "needs_review": True,
    }
    contradicted = {
        "claim_id": "C-c",
        "text": "Противоречит доказательству.",
        "fact_ids": [str(FACT_ID)],
        "evidence_ids": [str(EVIDENCE_ID)],
        "citation_status": "CONTRADICTED",
        "needs_review": True,
        "refs": [
            {
                "fact_id": str(FACT_ID),
                "evidence_id": str(EVIDENCE_ID),
                "document_id": str(DOC_ID),
                "quote": "передачу суммы 100 000 рублей",
                "page_start": 1,
                "page_end": 1,
                "char_start": 40,
                "char_end": 69,
            }
        ],
    }

    result = ground_claims(
        [supported, unsupported, contradicted],
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    assert result.counts[CitationStatus.SUPPORTED.value] == 1
    assert result.counts[CitationStatus.UNSUPPORTED.value] == 1
    assert result.counts[CitationStatus.CONTRADICTED.value] == 1
    assert result.counts[CitationStatus.UNVERIFIABLE.value] == 0
    assert result.needs_review is True


def test_ground_claims_deterministic() -> None:
    facts, evidence, documents, sources = _maps()
    claims = [_supported_claim(), {
        "claim_id": "C-2",
        "text": "Без источника.",
        "fact_ids": [],
        "evidence_ids": [],
        "citation_status": "SUPPORTED",
        "needs_review": False,
    }]

    first = ground_claims(
        claims,
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )
    second = ground_claims(
        claims,
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    assert first.to_dict() == second.to_dict()
    assert [c.to_dict() for c in first.claims] == [c.to_dict() for c in second.claims]


def test_ground_claims_to_dict_is_serializable() -> None:
    facts, evidence, documents, sources = _maps()

    result = ground_claims(
        [_supported_claim()],
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    payload = result.to_dict()

    assert payload["ok"] is True
    assert isinstance(payload["claims"], list)
    assert payload["claims"][0]["claim_id"] == "C-1"
    assert payload["counts"]["SUPPORTED"] == 1
    assert "citation_validation" in payload
    # Простая проверка сериализуемости через JSON.
    import json

    json.dumps(payload, ensure_ascii=False)


def test_duplicate_claim_id_is_downgraded_and_marked() -> None:
    facts, evidence, documents, sources = _maps()
    c1 = _supported_claim()
    c2 = _supported_claim()  # тот же claim_id
    c2["text"] = "Дубликат."

    result = ground_claims(
        [c1, c2],
        evidence_context=None,
        sources_by_evidence_id=sources,
        facts_by_id=facts,
        evidence_by_id=evidence,
        documents_by_id=documents,
    )

    assert result.claims[0].status == CitationStatus.SUPPORTED.value
    assert result.claims[1].status != CitationStatus.SUPPORTED.value
    assert result.claims[1].needs_review is True
    assert any("дублирующийся claim_id" in err for err in result.claims[1].errors)
