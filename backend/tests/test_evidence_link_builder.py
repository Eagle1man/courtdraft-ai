from __future__ import annotations

from app.services.evidence_link_builder import (
    EvidenceCandidate,
    FactLinkCandidate,
    build_links,
)


def test_exact_quote_match_builds_supports_link() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-1",
        case_id="case-1",
        source_quote="Сумма долга 1000 рублей",
        evidence_candidates=(
            EvidenceCandidate(
                id="ev-1",
                quote="Сумма долга 1000 рублей",
                char_start=10,
                char_end=34,
                status="extracted",
                confidence=0.8,
                case_id="case-1",
            ),
        ),
    )

    result = build_links(fact)

    assert result.reason == "links_planned"
    assert len(result.links) == 1
    link = result.links[0]
    assert link.fact_id == "fact-1"
    assert link.evidence_span_id == "ev-1"
    assert link.link_role == "supports"
    assert link.quote_match_status == "exact"
    assert link.confidence == 0.8
    assert link.reason == "exact_quote_match"


def test_normalized_quote_match_builds_supports_normalized_link() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-2",
        case_id="case-1",
        source_quote='"Договор   заключен"',
        evidence_candidates=(
            EvidenceCandidate(
                id="ev-2",
                quote="«Договор заключен»",
                status="verified",
                case_id="case-1",
            ),
        ),
    )

    result = build_links(fact)

    assert len(result.links) == 1
    link = result.links[0]
    assert link.link_role == "supports"
    assert link.quote_match_status == "normalized"
    assert link.confidence == 0.9
    assert link.reason == "normalized_quote_match"


def test_no_candidate_returns_empty_list_with_reason() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-3",
        case_id="case-1",
        source_quote="любой текст",
        evidence_candidates=(),
    )

    result = build_links(fact)

    assert result.links == ()
    assert result.reason == "no_evidence_candidates"


def test_rejected_and_source_unavailable_are_not_linked() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-4",
        case_id="case-1",
        source_quote="Оплата получена",
        evidence_candidates=(
            EvidenceCandidate(id="ev-r", quote="Оплата получена", status="REJECTED", case_id="case-1"),
            EvidenceCandidate(
                id="ev-s",
                quote="Оплата получена",
                status="source_unavailable",
                case_id="case-1",
            ),
        ),
    )

    result = build_links(fact)

    assert result.links == ()
    assert result.reason == "no_linkable_evidence_status"


def test_review_required_candidate_can_link_as_context() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-5",
        case_id="case-1",
        source_quote="Акт подписан сторонами",
        evidence_candidates=(
            EvidenceCandidate(
                id="ev-review",
                quote="Акт подписан сторонами",
                status="review_required",
                confidence=0.7,
                case_id="case-1",
            ),
        ),
    )

    result = build_links(fact)

    assert len(result.links) == 1
    link = result.links[0]
    assert link.link_role == "context"
    assert link.quote_match_status == "exact"
    assert link.reason == "review_required_evidence"
    assert link.confidence == 0.7


def test_duplicate_candidates_are_deduplicated() -> None:
    candidate = EvidenceCandidate(
        id="ev-dup",
        quote="Платеж 500",
        status="extracted",
        case_id="case-1",
    )
    fact = FactLinkCandidate(
        fact_id="fact-6",
        case_id="case-1",
        source_quote="Платеж 500",
        evidence_candidates=(candidate, candidate),
    )

    result = build_links(fact)

    assert len(result.links) == 1
    assert result.links[0].evidence_span_id == "ev-dup"


def test_multiple_candidates_produce_multiple_links() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-7",
        case_id="case-1",
        source_quote="Срок оплаты 10 дней",
        evidence_candidates=(
            EvidenceCandidate(id="ev-a", quote="Срок оплаты 10 дней", status="extracted", case_id="case-1"),
            EvidenceCandidate(
                id="ev-b",
                quote="Срок   оплаты 10 дней",
                status="verified",
                case_id="case-1",
            ),
        ),
    )

    result = build_links(fact)

    assert result.reason == "links_planned"
    assert [link.evidence_span_id for link in result.links] == ["ev-a", "ev-b"]
    assert [link.quote_match_status for link in result.links] == ["exact", "normalized"]
    assert all(link.link_role == "supports" for link in result.links)


def test_different_case_is_not_linked() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-8",
        case_id="case-1",
        source_quote="Ответчик не явился",
        evidence_candidates=(
            EvidenceCandidate(
                id="ev-other-case",
                quote="Ответчик не явился",
                status="extracted",
                case_id="case-2",
            ),
        ),
    )

    result = build_links(fact)

    assert result.links == ()
    assert result.reason == "case_mismatch"


def test_contradictory_relation_builds_contradicts_link() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-9",
        case_id="case-1",
        source_quote="Долг погашен",
        evidence_candidates=(
            EvidenceCandidate(
                id="ev-contra",
                quote="Долг не погашен",
                status="extracted",
                case_id="case-1",
                relation="contradicts",
            ),
        ),
    )

    result = build_links(fact)

    assert len(result.links) == 1
    link = result.links[0]
    assert link.link_role == "contradicts"
    assert link.quote_match_status == "unverified"
    assert link.reason == "contradictory_relation"


def test_no_quote_match_returns_empty_result() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-10",
        case_id="case-1",
        source_quote="Уникальная фраза",
        evidence_candidates=(
            EvidenceCandidate(
                id="ev-no-match",
                quote="Совсем другой текст",
                status="extracted",
                case_id="case-1",
            ),
        ),
    )

    result = build_links(fact)

    assert result.links == ()
    assert result.reason == "no_quote_match"


def test_empty_evidence_id_is_not_linked() -> None:
    fact = FactLinkCandidate(
        fact_id="fact-11",
        case_id="case-1",
        source_quote="Текст",
        evidence_candidates=(
            EvidenceCandidate(id="", quote="Текст", status="extracted", case_id="case-1"),
        ),
    )

    result = build_links(fact)

    assert result.links == ()
    assert result.reason == "no_linkable_candidates"
