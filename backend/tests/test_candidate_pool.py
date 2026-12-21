"""Тесты единого строителя пула выдержек."""
from __future__ import annotations

import pytest

from app.criminal.candidate_pool import (
    EXCLUDED_CONTENT_MARKERS,
    EXCLUDED_LABELS,
    EXTERNAL_DOCUMENT_TYPES,
    MAX_EXTERNAL_CHARS,
    PoolDocument,
    allowed_documents,
    build_candidate_pool,
    external_texts,
    pool_fingerprint,
)
from app.criminal.excerpts import Excerpt


def _doc(
    document_id: str = "doc-1",
    text: str = "Сторона указала обстоятельства произошедшего в магазине.",
    *,
    document_type: str = "CLAIM",
    label: str = "иск",
) -> PoolDocument:
    return PoolDocument(
        document_id=document_id,
        text=text,
        document_type=document_type,
        label=label,
    )


def test_disallowed_document_type_is_filtered_out() -> None:
    documents = [
        _doc(document_id="allowed", document_type="CLAIM"),
        _doc(document_id="blocked", document_type="PROTOCOL"),
    ]

    result = allowed_documents(documents)

    assert [item.document_id for item in result] == ["allowed"]


def test_excluded_label_is_filtered_out() -> None:
    assert "протокол" in EXCLUDED_LABELS
    documents = [
        _doc(document_id="ok", label="исковое заявление"),
        _doc(document_id="bad", label="Протокол заседания"),
    ]

    result = allowed_documents(documents)

    assert [item.document_id for item in result] == ["ok"]


def test_excluded_content_marker_is_filtered_out() -> None:
    assert "допрос" in EXCLUDED_CONTENT_MARKERS
    documents = [
        _doc(document_id="ok", text="Сторона представила письменные возражения по делу."),
        _doc(document_id="bad", text="В ходе допрос свидетель сообщил обстоятельства."),
    ]

    result = allowed_documents(documents)

    assert [item.document_id for item in result] == ["ok"]


def test_text_is_truncated_to_max_external_chars() -> None:
    long_text = "А" * (MAX_EXTERNAL_CHARS + 50)

    texts = external_texts([_doc(text=long_text)])

    assert len(texts["doc-1"]) == MAX_EXTERNAL_CHARS
    assert texts["doc-1"] == "А" * MAX_EXTERNAL_CHARS


def test_duplicate_document_id_raises_value_error() -> None:
    documents = [_doc(document_id="dup"), _doc(document_id="dup", text="Другой текст документа.")]

    with pytest.raises(ValueError, match="повторный document_id"):
        external_texts(documents)


def test_document_order_affects_excerpt_order_predictably() -> None:
    first = _doc(
        document_id="first",
        text="Первый документ содержит важное обстоятельство для проверки.",
    )
    second = _doc(
        document_id="second",
        text="Второй документ содержит отдельное обстоятельство для проверки.",
    )

    forward = build_candidate_pool([first, second], per_document=1, limit=2, max_total_chars=500)
    reverse = build_candidate_pool([second, first], per_document=1, limit=2, max_total_chars=500)

    assert [item.document_id for item in forward] == ["first", "second"]
    assert [item.document_id for item in reverse] == ["second", "first"]


def test_build_candidate_pool_returns_excerpts_with_nonempty_text() -> None:
    excerpts = build_candidate_pool([_doc()], per_document=2, limit=4, max_total_chars=500)

    assert excerpts
    assert all(isinstance(item, Excerpt) for item in excerpts)
    assert all(item.text.strip() for item in excerpts)


def test_pool_fingerprint_same_for_same_input_and_changes_on_text_change() -> None:
    excerpts_a = [
        Excerpt(number=1, document_id="doc-1", text="Текст выдержки один."),
        Excerpt(number=2, document_id="doc-1", text="Текст выдержки два."),
    ]
    excerpts_b = [
        Excerpt(number=1, document_id="doc-1", text="Текст выдержки один."),
        Excerpt(number=2, document_id="doc-1", text="Текст выдержки два."),
    ]
    excerpts_changed = [
        Excerpt(number=1, document_id="doc-1", text="Текст выдержки один."),
        Excerpt(number=2, document_id="doc-1", text="Изменённый текст выдержки два."),
    ]

    assert pool_fingerprint(excerpts_a) == pool_fingerprint(excerpts_b)
    assert pool_fingerprint(excerpts_a) != pool_fingerprint(excerpts_changed)


def test_empty_input_returns_empty_list() -> None:
    assert build_candidate_pool([]) == []


def test_document_with_exactly_max_external_chars_is_not_truncated() -> None:
    text = "Б" * MAX_EXTERNAL_CHARS

    texts = external_texts([_doc(text=text)])

    assert texts["doc-1"] == text
    assert len(texts["doc-1"]) == MAX_EXTERNAL_CHARS


def test_constants_match_expected_external_scope() -> None:
    assert frozenset({"CLAIM", "RESPONSE", "MOTION", "EVIDENCE"}) == EXTERNAL_DOCUMENT_TYPES
    assert MAX_EXTERNAL_CHARS == 900


def test_ranked_pool_respects_budget() -> None:
    text = (
        "Суд установил, что 01.02.2020 поставлен товар на 150 000 руб. "
        "Поставщик не исполнил обязательство. "
    ) * 10
    pool = build_candidate_pool(
        [_doc(text=text)], limit=3, max_total_chars=600, ranked=True
    )
    assert len(pool) <= 3
    assert sum(len(item.text) for item in pool) <= 600


def test_ranked_pool_prefers_signal_rich_excerpts() -> None:
    plain = (
        "Стороны обсудили общие условия взаимодействия и порядок работы. "
        "Документ содержит описание процедуры согласования."
    )
    rich = (
        "Суд установил, что 01.02.2020 поставлен товар на 150 000 руб. "
        "Ответчик не оплатил поставку, требование подтверждено ст. 330 ГК РФ."
    )
    pool = build_candidate_pool(
        [_doc("doc-plain", plain), _doc("doc-rich", rich)],
        limit=1,
        max_total_chars=900,
        ranked=True,
    )
    assert pool
    assert pool[0].document_id == "doc-rich"


def test_ranked_pool_is_deterministic() -> None:
    text = "Сумма 150 000 руб. Дата 01.02.2020. Суд решил взыскать долг. " * 8
    first = build_candidate_pool([_doc(text=text)], limit=4, ranked=True)
    second = build_candidate_pool([_doc(text=text)], limit=4, ranked=True)
    assert [item.text for item in first] == [item.text for item in second]
