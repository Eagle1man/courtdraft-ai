"""Тесты дополнительного shadow-пути: RAG + CKB merge, без production замены."""

from __future__ import annotations

import pytest

from app.services.ckb.shadow_merge import (
    ShadowCandidate,
    ShadowMergeError,
    merge_shadow_candidates,
)

CASE = "case-1"


def _rag(span: str, quote: str = "quote", score: float = 1.0) -> ShadowCandidate:
    return ShadowCandidate(
        case_id=CASE,
        source="rag",
        quote=quote,
        score=score,
        source_span_id=span,
        document_id="doc-1",
    )


def _ckb(span: str, quote: str = "quote", score: float = 1.0) -> ShadowCandidate:
    return ShadowCandidate(
        case_id=CASE,
        source="ckb",
        quote=quote,
        score=score,
        source_span_id=span,
        document_id="doc-1",
        metadata={"assertion_id": "as-1"},
    )


def test_empty_inputs_return_empty_result() -> None:
    result = merge_shadow_candidates(case_id=CASE)
    assert result.candidates == ()
    assert result.total_rag == 0
    assert result.total_ckb == 0
    assert result.production_eligible is False


def test_rag_only_is_preserved() -> None:
    result = merge_shadow_candidates(case_id=CASE, rag=[_rag("span-1")])
    assert len(result.candidates) == 1
    assert result.candidates[0].source == "rag"
    assert result.candidates[0].sources == ("rag",)


def test_same_span_is_deduplicated_and_keeps_both_sources() -> None:
    result = merge_shadow_candidates(
        case_id=CASE,
        rag=[_rag("span-1", score=0.4)],
        ckb=[_ckb("span-1", score=0.9)],
    )
    assert len(result.candidates) == 1
    hit = result.candidates[0]
    assert hit.source == "merged"
    assert hit.sources == ("ckb", "rag")
    assert hit.score == 0.9
    assert hit.metadata["assertion_id"] == "as-1"
    assert result.duplicates_removed == 1


def test_same_quote_on_different_spans_is_not_merged() -> None:
    result = merge_shadow_candidates(
        case_id=CASE,
        rag=[_rag("span-1", quote="same")],
        ckb=[_ckb("span-2", quote="same")],
    )
    assert len(result.candidates) == 2
    assert result.duplicates_removed == 0


def test_quote_fallback_key_merges_identical_document_quote() -> None:
    rag = ShadowCandidate(
        case_id=CASE,
        source="rag",
        quote="  Same   text ",
        score=0.5,
        document_id="doc-1",
    )
    ckb = ShadowCandidate(
        case_id=CASE,
        source="ckb",
        quote="same text",
        score=0.8,
        document_id="doc-1",
    )
    with pytest.warns(DeprecationWarning, match="legacy quote fallback"):
        result = merge_shadow_candidates(case_id=CASE, rag=[rag], ckb=[ckb], strict=False)
    assert len(result.candidates) == 1
    assert result.candidates[0].source == "merged"


def test_version_conflict_is_recorded_and_merge_continues() -> None:
    # Решение владельца: конфликт версий не fail-closed, а явная запись;
    # deterministic winner сохраняется, конфликт виден в metadata.
    rag = ShadowCandidate(
        case_id=CASE,
        source="rag",
        quote="quote",
        score=0.4,
        source_span_id="span-1",
        document_id="doc-1",
        version_id="v1",
    )
    ckb = ShadowCandidate(
        case_id=CASE,
        source="ckb",
        quote="quote",
        score=0.9,
        source_span_id="span-1",
        document_id="doc-1",
        version_id="v2",
    )
    result = merge_shadow_candidates(case_id=CASE, rag=[rag], ckb=[ckb])
    assert len(result.candidates) == 1
    hit = result.candidates[0]
    assert hit.version_id == "v2"
    assert hit.metadata["merge_conflicts"]["version_id"] == ["v1", "v2"]


def test_cross_case_candidate_is_rejected() -> None:
    bad = ShadowCandidate(
        case_id="other-case",
        source="rag",
        quote="q",
        score=1.0,
        source_span_id="span-1",
    )
    with pytest.raises(ShadowMergeError, match="cross-case"):
        merge_shadow_candidates(case_id=CASE, rag=[bad])


def test_candidate_without_span_or_document_quote_is_rejected() -> None:
    bad = ShadowCandidate(case_id=CASE, source="rag", quote="q", score=1.0)
    with pytest.raises(ShadowMergeError, match="source_span_id"):
        merge_shadow_candidates(case_id=CASE, rag=[bad])


def test_empty_quote_and_negative_score_are_rejected() -> None:
    with pytest.raises(ShadowMergeError, match="quote"):
        merge_shadow_candidates(
            case_id=CASE,
            rag=[ShadowCandidate(case_id=CASE, source="rag", quote=" ", score=1.0, source_span_id="s")],
        )
    with pytest.raises(ShadowMergeError, match="score"):
        merge_shadow_candidates(
            case_id=CASE,
            rag=[ShadowCandidate(case_id=CASE, source="rag", quote="q", score=-1.0, source_span_id="s")],
        )


@pytest.mark.parametrize("bad_score", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_score_is_rejected(bad_score: float) -> None:
    with pytest.raises(ShadowMergeError, match="finite"):
        merge_shadow_candidates(case_id=CASE, rag=[_rag("span-1", score=bad_score)])


def test_strict_span_id_whitespace_is_normalized_for_dedupe() -> None:
    rag = ShadowCandidate(
        case_id=CASE,
        source="rag",
        quote="quote",
        score=0.9,
        source_span_id=" span-1 ",
        document_id="doc-1",
        question_id="q-1",
    )
    ckb = ShadowCandidate(
        case_id=CASE,
        source="ckb",
        quote="quote",
        score=0.4,
        source_span_id="span-1",
        document_id="doc-1",
        question_id="q-1",
    )
    result = merge_shadow_candidates(
        case_id=CASE, question_id="q-1", strict=True, rag=[rag], ckb=[ckb]
    )
    assert len(result.candidates) == 1
    assert result.candidates[0].source_span_id == "span-1"
    assert result.candidates[0].sources == ("ckb", "rag")


def test_question_id_whitespace_is_normalized_for_validation_and_collision() -> None:
    first = ShadowCandidate(
        case_id=CASE,
        source="rag",
        quote="quote",
        score=0.5,
        source_span_id="span-1",
        document_id="doc-1",
        question_id=" q-1 ",
    )
    second = ShadowCandidate(
        case_id=CASE,
        source="ckb",
        quote="quote",
        score=0.9,
        source_span_id="span-1",
        document_id="doc-1",
        question_id="q-1",
    )
    result = merge_shadow_candidates(case_id=CASE, question_id="q-1", rag=[first], ckb=[second])
    assert len(result.candidates) == 1
    assert result.candidates[0].question_id == "q-1"


def test_question_id_case_is_significant() -> None:
    bad = ShadowCandidate(
        case_id=CASE,
        source="rag",
        quote="quote",
        score=1.0,
        source_span_id="span-1",
        document_id="doc-1",
        question_id="Q-1",
    )
    with pytest.raises(ShadowMergeError, match="cross-question"):
        merge_shadow_candidates(case_id=CASE, question_id="q-1", rag=[bad])


def test_order_is_deterministic_by_score_then_ids() -> None:
    result = merge_shadow_candidates(
        case_id=CASE,
        rag=[_rag("span-b", score=0.5), _rag("span-a", score=0.5)],
        ckb=[_ckb("span-c", score=0.9)],
    )
    assert [item.source_span_id for item in result.candidates] == [
        "span-c",
        "span-a",
        "span-b",
    ]


def test_result_is_not_production_eligible() -> None:
    result = merge_shadow_candidates(case_id=CASE, rag=[_rag("span-1")])
    assert result.production_eligible is False
