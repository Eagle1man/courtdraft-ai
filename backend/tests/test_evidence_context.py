"""Тесты для evidence_context: детерминированная сборка контекста и проверка citations."""

from __future__ import annotations

import json

import pytest

from app.drafting.draft_output_schema import DraftCitation, DraftClaim
from app.drafting.evidence_context import (
    EvidenceContextItem,
    SourceSpan,
    build_evidence_context,
    context_allows_citation,
)


def _item(
    *,
    fact_id: str = "fact-1",
    evidence_id: str = "ev-1",
    document_id: str = "doc-1",
    page: int | None = 2,
    quote: str = "Оплата произведена по счёту",
    span: tuple[int | None, int | None] = (10, 36),
    text: str = "Факт оплаты по счёту",
    case_id: str = "case-1",
) -> EvidenceContextItem:
    return EvidenceContextItem(
        fact_id=fact_id,
        evidence_id=evidence_id,
        document_id=document_id,
        page=page,
        quote=quote,
        source_span=SourceSpan(start=span[0], end=span[1]),
        text=text,
        case_id=case_id,
    )


def test_build_pack_collects_allowed_ids() -> None:
    pack = build_evidence_context(
        [
            _item(fact_id="fact-1", evidence_id="ev-1", document_id="doc-1"),
            _item(fact_id="fact-2", evidence_id="ev-2", document_id="doc-2", span=(0, 5)),
        ],
        case_id="case-1",
    )

    assert pack.case_id == "case-1"
    assert len(pack.items) == 2
    assert pack.allowed_fact_ids == {"fact-1", "fact-2"}
    assert pack.allowed_evidence_ids == {"ev-1", "ev-2"}
    assert pack.allowed_document_ids == {"doc-1", "doc-2"}
    assert pack.warnings == ()


def test_build_pack_dedup_preserves_first_occurrence() -> None:
    first = _item(quote="Первая цитата")
    duplicate = _item(quote="Первая цитата")
    different_quote = _item(quote="Другая цитата")

    pack = build_evidence_context([first, duplicate, different_quote], case_id="case-1")

    assert len(pack.items) == 2
    assert pack.items[0].quote == "Первая цитата"
    assert pack.items[1].quote == "Другая цитата"
    assert len(pack.warnings) == 1
    assert "дубликат" in pack.warnings[0]


def test_build_pack_rejects_mixed_case_id() -> None:
    with pytest.raises(ValueError, match="не соответствует ожидаемому"):
        build_evidence_context(
            [_item(case_id="case-1"), _item(case_id="case-2", fact_id="fact-2")],
            case_id="case-1",
        )


def test_build_pack_empty_ids_become_warnings() -> None:
    pack = build_evidence_context(
        [
            _item(fact_id=""),
            _item(evidence_id=""),
            _item(document_id=""),
            _item(fact_id="fact-ok", evidence_id="ev-ok", document_id="doc-ok"),
        ],
        case_id="case-1",
    )

    assert [item.fact_id for item in pack.items] == ["fact-ok"]
    assert len(pack.warnings) == 3
    assert all("пустые поля" in warning for warning in pack.warnings)


def test_prompt_block_contains_all_ids_and_markers() -> None:
    pack = build_evidence_context(
        [
            _item(fact_id="fact-A", evidence_id="ev-A", document_id="doc-A", page=7),
            _item(
                fact_id="fact-B",
                evidence_id="ev-B",
                document_id="doc-B",
                page=None,
                span=(None, None),
                quote="Другая цитата",
                text="Другой факт",
            ),
        ],
        case_id="case-1",
    )

    block = pack.to_prompt_block()

    for token in ["fact-A", "ev-A", "doc-A", "fact-B", "ev-B", "doc-B"]:
        assert token in block
    assert "page=7" in block
    assert "span=нет" in block
    assert "Запрещено ссылаться на ID" in block


def test_context_allows_citation_true_for_known_ids() -> None:
    pack = build_evidence_context([_item(fact_id="fact-1", evidence_id="ev-1")], case_id="case-1")
    claim = DraftClaim(
        claim_id="c1",
        text="Оплата подтверждена.",
        fact_ids=["fact-1"],
        evidence_ids=["ev-1"],
        citation_status="SUPPORTED",
    )

    ok, errors = context_allows_citation(pack, claim)

    assert ok is True
    assert errors == []


def test_context_allows_citation_false_for_unknown_fact_and_evidence() -> None:
    pack = build_evidence_context([_item(fact_id="fact-1", evidence_id="ev-1")], case_id="case-1")
    claim = DraftClaim(
        claim_id="c2",
        text="Оплата подтверждена.",
        fact_ids=["fact-999"],
        evidence_ids=["ev-999"],
        citation_status="SUPPORTED",
    )

    ok, errors = context_allows_citation(pack, claim)

    assert ok is False
    assert any("fact_id вне контекста: fact-999" in err for err in errors)
    assert any("evidence_id вне контекста: ev-999" in err for err in errors)


def test_context_allows_citation_rejects_supported_without_refs() -> None:
    pack = build_evidence_context([_item()], case_id="case-1")
    claim = DraftClaim(
        claim_id="c3",
        text="Без источника.",
        fact_ids=[],
        evidence_ids=[],
        citation_status="SUPPORTED",
    )

    ok, errors = context_allows_citation(pack, claim)

    assert ok is False
    assert errors == ["citation_status=SUPPORTED запрещён без ссылок на fact/evidence/document"]


def test_context_allows_citation_rejects_document_outside_pack() -> None:
    pack = build_evidence_context([_item(document_id="doc-1")], case_id="case-1")
    claim = {
        "claim_id": "c4",
        "text": "Ссылка на чужой документ.",
        "fact_ids": ["fact-1"],
        "evidence_ids": ["ev-1"],
        "citation_status": "SUPPORTED",
        "citations": [{"document_id": "doc-FOREIGN", "quote": "цитата"}],
    }

    ok, errors = context_allows_citation(pack, claim)

    assert ok is False
    assert "document_id вне контекста: doc-FOREIGN" in errors


def test_context_allows_citation_accepts_document_inside_pack() -> None:
    pack = build_evidence_context([_item(document_id="doc-1")], case_id="case-1")
    claim = {
        "claim_id": "c5",
        "text": "Ссылка на известный документ.",
        "fact_ids": ["fact-1"],
        "evidence_ids": ["ev-1"],
        "citation_status": "SUPPORTED",
        "citations": [DraftCitation(document_id="doc-1", quote="Оплата произведена")],
    }

    ok, errors = context_allows_citation(pack, claim)

    assert ok is True
    assert errors == []


def test_build_evidence_context_is_deterministic() -> None:
    items = [
        _item(fact_id="fact-1", evidence_id="ev-1", document_id="doc-1"),
        _item(fact_id="fact-2", evidence_id="ev-2", document_id="doc-2", quote="Иная цитата"),
    ]

    pack_a = build_evidence_context(items, case_id="case-1")
    pack_b = build_evidence_context(items, case_id="case-1")

    assert pack_a.to_dict() == pack_b.to_dict()
    assert pack_a.to_prompt_block() == pack_b.to_prompt_block()
    assert pack_a.allowed_fact_ids == pack_b.allowed_fact_ids


def test_to_dict_is_json_serializable() -> None:
    pack = build_evidence_context([_item()], case_id="case-1")

    payload = pack.to_dict()
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    decoded = json.loads(encoded)

    assert decoded["case_id"] == "case-1"
    assert decoded["allowed_fact_ids"] == ["fact-1"]
    assert decoded["items"][0]["source_span"] == {"start": 10, "end": 36}
    # Убеждаемся, что собственный helper тоже даёт валидный JSON.
    assert json.loads(pack.to_json()) == decoded


def test_build_pack_rejects_empty_case_id() -> None:
    with pytest.raises(ValueError, match="case_id не может быть пустым"):
        build_evidence_context([_item()], case_id="  ")
