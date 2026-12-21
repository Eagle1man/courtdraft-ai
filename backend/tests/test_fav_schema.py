"""Контракты FAV: инварианты, которые нельзя ослабить в других модулях.

Тесты намеренно проверяют отказы, а не только успешные конструкторы:
именно запреты (Silver ≠ Gold, гипотеза ≠ подтверждение) защищают выводы
от подмены.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from app.fav import (
    AnnotationVersion,
    DateKind,
    DatePrecision,
    DecisionMethod,
    EventLink,
    EventLinkDecision,
    FactDate,
    FactMention,
    GoldLink,
    GoldMention,
    LabelSource,
    LinkStatus,
    SourceDocument,
    TextSpan,
    TextVersion,
    UniqueEvent,
    assert_gold_annotation,
    assert_gold_separation,
    can_transition,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
TEXT = "01.02.2020 поставлен товар на сумму 1 234 000 руб."


def _span() -> TextSpan:
    return TextSpan(start=0, end=10, quote=TEXT[0:10])


def _mention(**overrides: object) -> FactMention:
    data: dict[str, object] = {
        "mention_id": "m-1",
        "case_id": "c-1",
        "case_family_id": "fam-1",
        "annotation_id": "a-1",
        "source_id": "s-1",
        "text_version_id": "tv-1",
        "span": _span(),
        "fact_type": "DELIVERY",
        "created_at": NOW,
    }
    data.update(overrides)
    return FactMention.model_validate(data)


def _annotation(source: LabelSource) -> AnnotationVersion:
    return AnnotationVersion(
        annotation_id="a-1",
        case_id="c-1",
        case_family_id="fam-1",
        source=source,
        created_at=NOW,
    )


def _link(**overrides: object) -> EventLink:
    data: dict[str, object] = {
        "link_id": "l-1",
        "case_id": "c-1",
        "case_family_id": "fam-1",
        "event_id": "e-1",
        "mention_id": "m-1",
        "status": LinkStatus.LINK_PROPOSED,
        "method": DecisionMethod.PROBABILISTIC,
        "score": 0.8,
        "policy_version": "EIR-COST-1.0",
        "created_at": NOW,
    }
    data.update(overrides)
    return EventLink.model_validate(data)


def test_span_roundtrip_keeps_offsets() -> None:
    """Сериализация не должна терять смещения: по ним проверяется цитата."""
    span = TextSpan(start=3, end=11, quote=TEXT[3:11], page=0)
    restored = TextSpan.model_validate(span.model_dump())
    assert restored == span


def test_span_rejects_quote_length_mismatch() -> None:
    with pytest.raises(ValidationError):
        TextSpan(start=0, end=10, quote="коротко")


def test_fact_date_unknown_must_not_have_value() -> None:
    with pytest.raises(ValidationError):
        FactDate(raw="примерно", value=date(2020, 3, 1), precision=DatePrecision.UNKNOWN)


def test_fact_date_known_requires_value() -> None:
    with pytest.raises(ValidationError):
        FactDate(raw="01.02.2020", precision=DatePrecision.DAY, kind=DateKind.EVENT_DATE)


def test_text_version_rejects_overlapping_pages() -> None:
    with pytest.raises(ValidationError):
        TextVersion(
            version_id="tv-1",
            source_id="s-1",
            text=TEXT,
            page_offsets=[(0, 20), (10, 30)],
            created_at=NOW,
        )


def test_text_version_rejects_page_beyond_text() -> None:
    with pytest.raises(ValidationError):
        TextVersion(
            version_id="tv-1",
            source_id="s-1",
            text=TEXT,
            page_offsets=[(0, len(TEXT) + 1)],
            created_at=NOW,
        )


def test_unique_event_cannot_be_own_parent() -> None:
    with pytest.raises(ValidationError):
        UniqueEvent(
            event_id="e-1",
            case_id="c-1",
            case_family_id="fam-1",
            event_type="DELIVERY",
            mention_ids=["m-1"],
            parent_event_id="e-1",
            created_at=NOW,
        )


def test_proposed_link_requires_score() -> None:
    with pytest.raises(ValidationError):
        _link(score=None)


def test_confirmed_link_requires_decision_author() -> None:
    with pytest.raises(ValidationError):
        _link(status=LinkStatus.LINK_CONFIRMED, method=DecisionMethod.HUMAN)


def test_confirmed_link_does_not_affect_output_without_decision() -> None:
    """Гипотеза не влияет на вывод: это защита от «вероятность стала фактом»."""
    assert _link().affects_output is False


def test_probabilistic_decision_requires_approval_ref() -> None:
    with pytest.raises(ValidationError):
        EventLinkDecision(
            decision_id="d-1",
            link_id="l-1",
            from_status=LinkStatus.LINK_REQUIRES_REVIEW,
            to_status=LinkStatus.LINK_CONFIRMED,
            method=DecisionMethod.PROBABILISTIC,
            actor="model",
            decided_at=NOW,
        )


def test_terminal_status_is_not_transitionable() -> None:
    assert can_transition(LinkStatus.LINK_CONFIRMED, LinkStatus.LINK_SEPARATE) is False
    assert can_transition(LinkStatus.LINK_REQUIRES_REVIEW, LinkStatus.LINK_CONFIRMED) is True


def test_silver_cannot_be_used_as_gold() -> None:
    with pytest.raises(ValueError, match="SILVER"):
        assert_gold_annotation(_annotation(LabelSource.SILVER))


def test_gold_annotation_passes() -> None:
    assert_gold_annotation(_annotation(LabelSource.GOLD_EXTRACTION))


def test_gold_extraction_and_gold_legal_are_separate() -> None:
    extraction = GoldMention(
        gold_id="gm-1",
        annotation_id="a-extraction",
        case_id="c-1",
        fact_type="DELIVERY",
        span=_span(),
    )
    legal = GoldLink(
        gold_id="gl-1",
        annotation_id="a-extraction",
        case_id="c-1",
        mention_id="m-1",
        event_id="e-1",
        expected_status=LinkStatus.LINK_CONFIRMED,
    )
    with pytest.raises(ValueError, match="annotation_id"):
        assert_gold_separation(extraction, legal)


def test_mention_keeps_provenance() -> None:
    mention = _mention()
    assert mention.span.start == 0
    assert mention.span.quote == TEXT[0:10]
    assert mention.text_version_id == "tv-1"


def test_gold_mention_keeps_all_amounts_of_one_fact() -> None:
    """В одном предложении бывает долг, копейки и пошлина — все важны."""
    mention = GoldMention(
        gold_id="gm-1",
        annotation_id="a-1",
        case_id="c-1",
        fact_type="оплата",
        span=_span(),
        amounts=[7919.17, 0.72, 400.0],
    )
    assert mention.amount == 7919.17
    assert mention.amounts == [7919.17, 0.72, 400.0]


def test_gold_mention_single_amount_fills_list() -> None:
    mention = GoldMention(
        gold_id="gm-1",
        annotation_id="a-1",
        case_id="c-1",
        fact_type="оплата",
        span=_span(),
        amount=150.0,
    )
    assert mention.amounts == [150.0]


def test_gold_mention_keeps_raw_date_and_parties() -> None:
    mention = GoldMention(
        gold_id="gm-1",
        annotation_id="a-1",
        case_id="c-1",
        fact_type="задолженность",
        span=_span(),
        date_text="с октября по декабрь 2010 года",
        parties=["ТСЖ «Челюскинцев»"],
        negation=True,
    )
    assert mention.date_text == "с октября по декабрь 2010 года"
    assert mention.fact_date is None
    assert mention.parties == ["ТСЖ «Челюскинцев»"]
    assert mention.negation is True


def test_gold_mention_rejects_negative_amount() -> None:
    with pytest.raises(ValidationError):
        GoldMention(
            gold_id="gm-1",
            annotation_id="a-1",
            case_id="c-1",
            fact_type="оплата",
            span=_span(),
            amounts=[-1.0],
        )


def test_source_document_requires_sha_format() -> None:
    with pytest.raises(ValidationError):
        SourceDocument(
            source_id="s-1",
            case_id="c-1",
            case_family_id="fam-1",
            sha256="not-a-hash",
            added_at=NOW,
        )
