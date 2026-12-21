from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from app.embeddings.base import EmbeddingStatus
from app.services.section_retrieval import (
    _dense_retrieve_span_ids,
    _fuse_id_lists,
    _select_amounts,
    _select_facts,
    build_section_query,
    retrieve_section_trace,
    retrieve_section_trace_async,
)


class _UnavailableProvider:
    name = "mock"
    status = EmbeddingStatus.UNAVAILABLE

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise AssertionError("embed must not be called for unavailable provider")


class _ErrorProvider:
    name = "local"
    status = EmbeddingStatus.READY

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("embedding backend down")


class _ReadyProvider:
    name = "local"
    status = EmbeddingStatus.READY

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[0.1, 0.2, 0.3]]


class _FakeStore:
    last_init: dict[str, Any] | None = None
    last_search: dict[str, Any] | None = None
    search_result: list[Any] = []
    raise_on_search: Exception | None = None

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    @classmethod
    def from_settings(cls, settings: Any) -> _FakeStore:
        cls.last_init = {"settings": settings}
        return cls()

    def search(
        self,
        collection: Any,
        query_vector: list[float],
        *,
        limit: int,
        filters: Any = None,
    ) -> list[Any]:
        type(self).last_search = {
            "collection": collection,
            "query_vector": query_vector,
            "limit": limit,
            "filters": filters,
        }
        if self.raise_on_search is not None:
            raise self.raise_on_search
        return list(self.search_result)


def _pack(*items: Any) -> Any:
    return SimpleNamespace(items=list(items), case_id="case-pack")


def _item(text: str, category: str = "facts") -> Any:
    return SimpleNamespace(text=text, category=category)


def _trace() -> dict[str, Any]:
    return {
        "provenance": {"case_id": "case-1"},
        "evidence_spans": [
            {
                "span_id": "sp1",
                "quote": "Оплата по договору произведена частично",
                "source_document": "платежка",
            },
            {
                "span_id": "sp2",
                "quote": "Стороны заключили договор поставки",
                "source_document": "договор",
            },
            {
                "span_id": "sp3",
                "quote": "Погода была хорошая",
                "source_document": "прочее",
            },
        ],
        "facts": [
            {
                "fact_id": "f1",
                "fact_type": "payment",
                "status": "confirmed",
                "source": "bank",
                "normalized_value": {"amount": "100"},
                "evidence_span_ids": ["sp1"],
            },
            {
                "fact_id": "f2",
                "fact_type": "contract",
                "status": "confirmed",
                "source": "contract",
                "normalized_value": {"name": "supply"},
                "evidence_span_ids": ["sp2"],
            },
            {
                "fact_id": "f3",
                "fact_type": "weather",
                "status": "confirmed",
                "source": "misc",
                "normalized_value": {"value": "sunny"},
                "evidence_span_ids": ["sp3"],
            },
        ],
        "amount_ledger": {
            "items": [
                {
                    "amount_type": "principal",
                    "has_trace": True,
                    "conflict": False,
                    "evidence_span_ids": ["sp2"],
                },
                {
                    "amount_type": "penalty",
                    "has_trace": False,
                    "conflict": True,
                    "evidence_span_ids": ["sp1"],
                },
            ]
        },
    }


def test_build_section_query_collects_fields_deterministically() -> None:
    section = {
        "name": "Установленные обстоятельства",
        "purpose": "Суд устанавливает факты",
        "prompt_hint": "Опирайся на доказательства",
        "evidence_categories": ["facts"],
    }
    pack = _pack(_item("Договор поставки от 01.01.2024", "facts"), _item("лишнее", "law"))

    query = build_section_query("established", section, pack)

    assert query.startswith("Установленные обстоятельства Суд устанавливает факты Опирайся на доказательства")
    assert "Договор поставки от 01.01.2024" in query
    assert "лишнее" not in query
    # Детерминизм: повторный вызов даёт тот же результат.
    assert query == build_section_query("established", section, pack)


def test_build_section_query_handles_empty_and_none_without_duplicates_in_input() -> None:
    section = {"name": None, "purpose": "", "prompt_hint": None, "evidence_categories": []}
    pack = _pack(_item("", "facts"), _item("   ", "facts"), _item(None, "facts"))  # type: ignore[arg-type]

    query = build_section_query("descriptive", section, pack)

    # Пустые/None поля не ломают сборку; ключ секции используется как fallback имени.
    assert "descriptive" in query
    assert query == "descriptive"


def test_build_section_query_respects_section_categories_and_limit() -> None:
    items = [_item(f"факт {i} " + ("x" * 300), "facts") for i in range(30)]
    section = {"name": "Мотивировочная", "evidence_categories": ["facts"]}
    pack = _pack(*items)

    query = build_section_query("motivating", section, pack)

    # Контракт: после добавления evidence-элемента цикл прерывается при len(parts) > 18.
    # При 3 полях секции это даёт 16 элементов evidence (индексы 0..15 включительно).
    assert "факт 0" in query
    assert "факт 15" in query
    assert "факт 16" not in query
    # Длина ограничена контрактом функции.
    assert len(query) <= 4000


def test_retrieve_section_trace_empty_index_returns_empty_without_exception() -> None:
    trace = {"evidence_spans": [], "facts": [], "amount_ledger": {"items": []}}

    result = retrieve_section_trace("motivating", _pack(), trace, section={"name": "Мотивировка"})

    assert result["section_key"] == "motivating"
    assert result["evidence_spans"] == []
    assert result["facts"] == []
    assert result["amount_items"] == []
    assert result["retrieval"]["method"] == "bm25_all_spans_facts"
    assert result["retrieval"]["span_candidates"] == 0
    assert result["retrieval"]["dense"] == {"method": "skipped_sync", "span_hits": 0}


def test_retrieve_section_trace_selects_relevant_span_and_fact() -> None:
    trace = _trace()
    section = {"name": "Установил", "purpose": "оплата договор", "evidence_categories": ["facts"]}

    result = retrieve_section_trace(
        "established",
        _pack(_item("оплата по договору", "facts")),
        trace,
        section=section,
        span_limit=2,
        fact_limit=2,
    )

    span_ids = [sp["span_id"] for sp in result["evidence_spans"]]
    fact_ids = [f["fact_id"] for f in result["facts"]]

    # Релевантные кандидаты присутствуют.
    assert "sp1" in span_ids
    assert "sp2" in span_ids
    # Нерелевантный span не попадает в top-k при ограничении.
    assert "sp3" not in span_ids
    # Факты, привязанные к выбранным span и совпадающие по типу секции, в результате.
    assert "f1" in fact_ids
    assert "f2" in fact_ids
    assert "f3" not in fact_ids
    # Контракт по фактическому поведению: BM25 по фактам может дать 0 hits на коротком
    # запросе без пересечения токенов; тогда отбор фактов остаётся детерминированным fallback'ом.
    assert result["retrieval"]["bm25"]["span_hits"] > 0
    assert result["retrieval"]["bm25"]["fact_hits"] == 0
    assert fact_ids == ["f1", "f2"]


def test_retrieve_section_trace_respects_limits_and_deterministic_order() -> None:
    trace = _trace()
    section = {"name": "Установил", "purpose": "договор оплата"}

    first = retrieve_section_trace("established", _pack(), trace, section=section, span_limit=1, fact_limit=1)
    second = retrieve_section_trace("established", _pack(), trace, section=section, span_limit=1, fact_limit=1)

    assert len(first["evidence_spans"]) == 1
    assert len(first["facts"]) == 1
    assert first["evidence_spans"] == second["evidence_spans"]
    assert first["facts"] == second["facts"]
    assert first["retrieval"] == second["retrieval"]


def test_fuse_id_lists_dedupes_keeps_docs_from_both_lists_and_is_deterministic() -> None:
    bm25 = [("sp1", 10.0), ("sp2", 5.0)]
    dense = [("sp2", 0.9), ("sp3", 0.8), ("sp1", 0.1)]
    empty: list[tuple[str, float]] = []

    fused = _fuse_id_lists([bm25, dense, empty], k=60, limit=10)
    fused_again = _fuse_id_lists([bm25, dense, empty], k=60, limit=10)

    # Документ из обоих списков не теряется и не дублируется.
    assert fused.count("sp2") == 1
    assert set(fused) == {"sp1", "sp2", "sp3"}
    # Детерминированность при одинаковых входах.
    assert fused == fused_again
    # top-k соблюдается.
    assert _fuse_id_lists([bm25, dense], k=60, limit=2) == fused[:2]


def test_fuse_id_lists_tie_breaks_by_id() -> None:
    # Одинаковый rank/score-вклад -> детерминированный порядок по id (возрастание).
    fused = _fuse_id_lists([[("b", 1.0)], [("a", 1.0)]], k=60, limit=10)

    assert fused == ["a", "b"]


def test_select_facts_prefers_section_type_and_linked_spans() -> None:
    facts = [
        {"fact_id": "f-weather", "fact_type": "weather", "evidence_span_ids": ["sp1"]},
        {"fact_id": "f-payment", "fact_type": "payment", "evidence_span_ids": ["sp1"]},
        {"fact_id": "f-contract", "fact_type": "contract", "evidence_span_ids": ["sp9"]},
    ]

    selected = _select_facts(
        "established",
        facts,
        selected_span_ids={"sp1"},
        ranked_fact_ids=["f-contract", "f-payment"],
        limit=2,
    )

    selected_ids = [str(f["fact_id"]) for f in selected]
    assert "f-payment" in selected_ids
    assert "f-weather" not in selected_ids
    assert len(selected_ids) == 2


def test_select_amounts_prefers_conflict_trace_and_link() -> None:
    amounts = [
        {"amount_type": "other", "conflict": False, "has_trace": True, "evidence_span_ids": []},
        {
            "amount_type": "principal",
            "conflict": True,
            "has_trace": False,
            "evidence_span_ids": ["sp1"],
        },
    ]

    selected = _select_amounts("established", amounts, {"sp1"}, limit=2)

    assert selected[0]["amount_type"] == "principal"
    assert len(selected) == 2
    # Для секции без сумм контракт возвращает пустой список.
    assert _select_amounts("introductory", amounts, {"sp1"}, limit=2) == []


def test_retrieve_section_trace_async_matches_sync_when_dense_disabled() -> None:
    trace = _trace()
    section = {"name": "Установил", "purpose": "оплата договор"}
    pack = _pack(_item("оплата по договору", "facts"))

    sync_result = retrieve_section_trace("established", pack, trace, section=section, span_limit=2, fact_limit=2)
    async_result = asyncio.run(
        retrieve_section_trace_async(
            "established",
            pack,
            trace,
            section=section,
            span_limit=2,
            fact_limit=2,
            use_dense=False,
        )
    )

    # Async-path без dense использует тот же BM25/fallback и должен совпасть по отбору.
    assert async_result["evidence_spans"] == sync_result["evidence_spans"]
    assert async_result["facts"] == sync_result["facts"]
    assert async_result["amount_items"] == sync_result["amount_items"]
    assert async_result["retrieval"]["bm25"] == sync_result["retrieval"]["bm25"]
    assert async_result["retrieval"]["dense"]["method"] == "unavailable"
    assert async_result["retrieval"]["method"] == "bm25_all_spans_facts"


def test_dense_retrieval_unavailable_provider_degrades_without_exception(monkeypatch: Any) -> None:
    import app.config as config_module
    import app.embeddings as embeddings_module
    import app.rag.store as store_module

    _FakeStore.last_search = None
    monkeypatch.setattr(config_module, "get_settings", lambda: SimpleNamespace())
    monkeypatch.setattr(embeddings_module, "get_embedding_provider", lambda: _UnavailableProvider())
    monkeypatch.setattr(store_module, "VectorStore", _FakeStore)

    result = asyncio.run(_dense_retrieve_span_ids("оплата договора", "case-1", limit=5))

    assert result == []
    assert _FakeStore.last_search is None


def test_dense_retrieval_error_is_fail_closed_to_empty_list(monkeypatch: Any) -> None:
    import app.config as config_module
    import app.embeddings as embeddings_module
    import app.rag.store as store_module

    _FakeStore.last_search = None
    _FakeStore.raise_on_search = RuntimeError("vector store unavailable")
    monkeypatch.setattr(config_module, "get_settings", lambda: SimpleNamespace())
    monkeypatch.setattr(embeddings_module, "get_embedding_provider", lambda: _ErrorProvider())
    monkeypatch.setattr(store_module, "VectorStore", _FakeStore)

    try:
        result = asyncio.run(_dense_retrieve_span_ids("оплата договора", "case-1", limit=5))
    finally:
        _FakeStore.raise_on_search = None

    # Ошибка провайдера/хранилища не должна ронять retrieval.
    assert result == []


def test_async_retrieval_reports_dense_unavailable_but_keeps_bm25_results(monkeypatch: Any) -> None:
    import app.config as config_module
    import app.embeddings as embeddings_module
    import app.rag.store as store_module

    _FakeStore.last_search = None
    monkeypatch.setattr(config_module, "get_settings", lambda: SimpleNamespace())
    monkeypatch.setattr(embeddings_module, "get_embedding_provider", lambda: _UnavailableProvider())
    monkeypatch.setattr(store_module, "VectorStore", _FakeStore)

    trace = _trace()
    section = {"name": "Установил", "purpose": "оплата договор"}

    result = asyncio.run(
        retrieve_section_trace_async("established", _pack(), trace, section=section, span_limit=2, fact_limit=2)
    )

    # Деградация явная в метаданных, а не тихая потеря результата.
    assert result["retrieval"]["dense"]["method"] == "unavailable"
    assert result["retrieval"]["method"] == "bm25_all_spans_facts"
    assert result["evidence_spans"]  # BM25-результат сохранён
    assert any(sp["span_id"] == "sp1" for sp in result["evidence_spans"])


def test_async_dense_uses_case_filter_and_does_not_leak_other_case_hits(monkeypatch: Any) -> None:
    import app.config as config_module
    import app.embeddings as embeddings_module
    import app.rag.store as store_module

    provider = _ReadyProvider()
    _FakeStore.search_result = [
        SimpleNamespace(chunk_id="sp1", score=0.9),
        SimpleNamespace(chunk_id="foreign-span", score=0.99),  # есть в dense, но нет в trace_context
    ]
    _FakeStore.last_search = None
    monkeypatch.setattr(config_module, "get_settings", lambda: SimpleNamespace(qdrant_url="http://local"))
    monkeypatch.setattr(embeddings_module, "get_embedding_provider", lambda: provider)
    monkeypatch.setattr(store_module, "VectorStore", _FakeStore)

    trace = _trace()
    trace["provenance"]["case_id"] = "case-1"
    # Чужой кейс в данных trace_context отсутствует; даже если dense вернёт чужой id, он не должен попасть.
    result = asyncio.run(
        retrieve_section_trace_async(
            "established",
            _pack(_item("оплата договор", "facts")),
            trace,
            section={"name": "Установил", "purpose": "оплата договор"},
            span_limit=5,
            fact_limit=5,
        )
    )

    assert _FakeStore.last_search is not None
    filters = _FakeStore.last_search["filters"]
    assert getattr(filters, "case_id", None) == "case-1"
    assert _FakeStore.last_search["limit"] >= 5

    selected_ids = [sp["span_id"] for sp in result["evidence_spans"]]
    assert "foreign-span" not in selected_ids
    assert set(selected_ids).issubset({"sp1", "sp2", "sp3"})
    assert result["retrieval"]["dense"]["method"] == "local_embeddings"
    assert result["retrieval"]["method"] == "hybrid_bm25_embeddings_rrf"
