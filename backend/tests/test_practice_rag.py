"""Прикладной поиск практики: реквизиты, маркировка и fail-open.

Тесты идут на подменённом хранилище: проверяется контракт Practice RAG,
а не Qdrant. Отдельно зафиксировано главное юридическое требование —
`official` и `kind` не выводятся из текста или суда, а читаются из payload.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from qdrant_client import QdrantClient

from app.embeddings.base import Embedding
from app.embeddings.mock import MockEmbeddingProvider
from app.rag.practice import (
    PRACTICE_COLLECTION,
    PracticeKind,
    practice_context_for_case,
    search_practice,
)
from app.rag.store import IndexStats, SearchFilters, SearchResult

DIM = 16


def make_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "chunk_id": "practice:p1:000",
        "document_id": "2-1/2024",
        "document_type": "PRACTICE",
        "text": (
            "Суд установил, что обязательство исполнено ненадлежащим образом. "
            "В удовлетворении требования отказано."
        ),
        "court": "Арбитражный суд Республики Татарстан",
        "instance": "первая инстанция",
        "region": "Республика Татарстан",
        "year": 2024,
        "category": "civil",
        "composition": "единолично",
        "outcome": "отклонено",
        "summary": "Суд отказал во взыскании неустойки.",
        "quote": "В удовлетворении требования отказано.",
        "official": True,
        "official_source": "БСР",
        "kind": "FOR_US",
        "case_ref": "2-1/2024",
        "decision_date": "2024-03-12",
        "source_status": "official",
    }
    payload.update(overrides)
    return payload


def make_result(payload: dict[str, Any], score: float) -> SearchResult:
    return SearchResult(
        embedding=Embedding(
            vector=[],
            chunk_id=str(payload.get("chunk_id", "")),
            document_id=str(payload.get("document_id", "")),
            document_type=str(payload.get("document_type", "")),
            text=str(payload.get("text", "")),
            court=payload.get("court"),
            category=payload.get("category"),
        ),
        score=score,
        collection=PRACTICE_COLLECTION,
        payload=dict(payload),
    )


def _matches_payload(payload: dict[str, Any], filters: SearchFilters | None) -> bool:
    """Повторить семантику must-фильтра Qdrant для подменённого хранилища."""
    if filters is None:
        return True
    checks: tuple[tuple[str, object], ...] = (
        ("document_type", filters.document_type),
        ("court", filters.court),
        ("category", filters.category),
        ("instance", filters.instance),
        ("region", filters.region),
        ("composition", filters.composition),
        ("year", filters.year),
        ("kind", filters.kind),
        ("official", filters.official),
    )
    for key, expected in checks:
        if expected is None or expected == "":
            continue
        if payload.get(key) != expected:
            return False
    return True


class FakePracticeStore:
    """Хранилище без Qdrant: возвращает заданные payload'ы с убывающим score."""

    def __init__(
        self,
        payloads: list[dict[str, Any]],
        *,
        exists: bool = True,
        fail: bool = False,
    ) -> None:
        self.payloads = payloads
        self.exists = exists
        self.fail = fail
        self.seen_filters: list[SearchFilters | None] = []
        self.search_calls = 0

    def stats(self, collection: str) -> IndexStats:
        return IndexStats(
            collection=collection,
            points=len(self.payloads),
            exists=self.exists,
        )

    def search(
        self,
        collection: str,
        vector: Sequence[float],
        *,
        limit: int = 10,
        filters: SearchFilters | None = None,
    ) -> list[SearchResult]:
        self.search_calls += 1
        if self.fail:
            raise RuntimeError("qdrant unavailable")
        self.seen_filters.append(filters)
        rows = [
            payload
            for payload in self.payloads
            if _matches_payload(payload, filters)
        ][:limit]
        return [
            make_result(payload, 1.0 - index * 0.1)
            for index, payload in enumerate(rows)
        ]


class EmptyEmbedder(MockEmbeddingProvider):
    """Провайдер, который не смог построить вектор."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return []


class TestSearchPractice:
    async def test_finds_practice_with_requisites_and_markers(self) -> None:
        store = FakePracticeStore([make_payload()])

        hits = await search_practice(
            "взыскание неустойки", top_k=3, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert len(hits) == 1
        hit = hits[0]
        assert hit.court == "Арбитражный суд Республики Татарстан"
        assert hit.instance == "первая инстанция"
        assert hit.region == "Республика Татарстан"
        assert hit.year == 2024
        assert hit.category == "civil"
        assert hit.composition == "единолично"
        assert hit.outcome == "отклонено"
        assert hit.summary == "Суд отказал во взыскании неустойки."
        assert hit.quote == "В удовлетворении требования отказано."
        assert hit.official is True
        assert hit.official_marked is True
        assert hit.official_source == "БСР"
        assert hit.kind is PracticeKind.FOR_US

    async def test_contra_marker_is_preserved_from_payload(self) -> None:
        store = FakePracticeStore(
            [make_payload(kind="CONTRA", official=False, official_source="")]
        )

        hits = await search_practice(
            "отказ", top_k=1, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert hits[0].kind is PracticeKind.CONTRA
        assert hits[0].official is False
        assert hits[0].official_marked is True

    async def test_missing_official_and_kind_are_not_guessed(self) -> None:
        payload = make_payload()
        payload.pop("official")
        payload.pop("kind")
        store = FakePracticeStore([payload])

        hits = await search_practice(
            "спор", top_k=1, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert hits[0].official is False
        assert hits[0].official_marked is False
        assert hits[0].kind is PracticeKind.UNKNOWN
        assert hits[0].kind_marked is False

    async def test_metadata_and_filters_survive_qdrant_roundtrip(self) -> None:
        from app.rag.store import VectorStore

        store = VectorStore(QdrantClient(":memory:"), dimension=DIM)
        embedder = MockEmbeddingProvider(DIM)
        vector = (await embedder.embed(["спор о неустойке"]))[0]
        assert (
            store.upsert(
                PRACTICE_COLLECTION,
                [
                    Embedding(
                        vector=vector,
                        chunk_id="practice:p1:000",
                        document_id="2-1/2024",
                        document_type="PRACTICE",
                        text="Суд отказал во взыскании неустойки.",
                        court="Суд А",
                        category="civil",
                        metadata={
                            "official": True,
                            "kind": "FOR_US",
                            "year": 2024,
                            "instance": "кассация",
                            "region": "Республика Татарстан",
                        },
                    ),
                    Embedding(
                        vector=vector,
                        chunk_id="practice:p2:000",
                        document_id="2-2/2024",
                        document_type="PRACTICE",
                        text="Суд взыскал неустойку.",
                        court="Суд А",
                        category="civil",
                        metadata={
                            "official": False,
                            "kind": "CONTRA",
                            "year": 2024,
                            "instance": "кассация",
                            "region": "Республика Татарстан",
                        },
                    ),
                ],
            )
            == 2
        )

        hits = await search_practice(
            "спор о неустойке",
            top_k=3,
            filters=SearchFilters(
                court="Суд А",
                instance="кассация",
                region="Республика Татарстан",
                year=2024,
                category="civil",
                kind="FOR_US",
                official=True,
            ),
            store=store,
            embedder=embedder,
        )

        assert len(hits) == 1
        assert hits[0].chunk_id == "practice:p1:000"
        assert hits[0].official is True
        assert hits[0].kind is PracticeKind.FOR_US
        assert hits[0].year == 2024
        assert hits[0].instance == "кассация"

        contra = await search_practice(
            "спор о неустойке",
            top_k=3,
            filters=SearchFilters(official=False, kind="CONTRA"),
            store=store,
            embedder=embedder,
        )

        assert [hit.chunk_id for hit in contra] == ["practice:p2:000"]
        assert contra[0].official is False
        assert contra[0].kind is PracticeKind.CONTRA

    async def test_quote_is_limited_to_two_sentences(self) -> None:
        payload = make_payload(
            quote="",
            text=(
                "Первое предложение о споре. Второе предложение о норме. "
                "Третье предложение о выводе."
            ),
        )
        store = FakePracticeStore([payload])

        hits = await search_practice(
            "спор", top_k=1, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert hits[0].quote == (
            "Первое предложение о споре. Второе предложение о норме."
        )


class TestPracticeFilters:
    async def test_filter_by_court_and_instance(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="a", court="Суд А", instance="кассация"),
                make_payload(chunk_id="b", court="Суд Б", instance="кассация"),
            ]
        )

        hits = await search_practice(
            "спор",
            top_k=5,
            filters=SearchFilters(court="Суд А", instance="кассация"),
            store=store,
            embedder=MockEmbeddingProvider(DIM),
        )

        assert [hit.chunk_id for hit in hits] == ["a"]
        sent = store.seen_filters[0]
        assert sent is not None
        assert sent.document_type == "PRACTICE"
        assert sent.court == "Суд А"
        assert sent.instance == "кассация"

    async def test_filter_by_region_year_and_category(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(
                    chunk_id="match",
                    region="Республика Татарстан",
                    year=2024,
                    category="civil",
                ),
                make_payload(
                    chunk_id="other",
                    region="Москва",
                    year=2023,
                    category="administrative",
                ),
            ]
        )

        hits = await search_practice(
            "спор",
            top_k=5,
            filters=SearchFilters(
                region="Республика Татарстан", year=2024, category="civil"
            ),
            store=store,
            embedder=MockEmbeddingProvider(DIM),
        )

        assert [hit.chunk_id for hit in hits] == ["match"]

    async def test_filter_by_composition(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="solo", composition="единолично"),
                make_payload(chunk_id="panel", composition="коллегиально"),
            ]
        )

        hits = await search_practice(
            "спор",
            top_k=5,
            filters=SearchFilters(composition="коллегиально"),
            store=store,
            embedder=MockEmbeddingProvider(DIM),
        )

        assert [hit.chunk_id for hit in hits] == ["panel"]

    async def test_filter_by_kind_and_official_false(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="for-us", kind="FOR_US", official=True),
                make_payload(chunk_id="contra", kind="CONTRA", official=False),
            ]
        )

        hits = await search_practice(
            "спор",
            top_k=5,
            filters=SearchFilters(kind="CONTRA", official=False),
            store=store,
            embedder=MockEmbeddingProvider(DIM),
        )

        assert [hit.chunk_id for hit in hits] == ["contra"]
        sent = store.seen_filters[0]
        assert sent is not None
        assert sent.official is False


class TestPracticeFailOpen:
    async def test_empty_collection_returns_empty_and_logs(
        self, caplog: Any
    ) -> None:
        caplog.set_level(logging.INFO, logger="app.rag.practice")
        store = FakePracticeStore([], exists=False)

        hits = await search_practice(
            "спор", top_k=3, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert hits == []
        assert store.search_calls == 0
        assert "не проиндексирована" in caplog.text

    async def test_unavailable_embeddings_returns_empty(self, caplog: Any) -> None:
        caplog.set_level(logging.WARNING, logger="app.rag.practice")
        store = FakePracticeStore([make_payload()])

        hits = await search_practice(
            "спор", top_k=3, store=store, embedder=EmptyEmbedder(DIM)
        )

        assert hits == []
        assert store.search_calls == 0
        assert "Эмбеддинги недоступны" in caplog.text

    async def test_store_error_is_fail_open(self, caplog: Any) -> None:
        caplog.set_level(logging.WARNING, logger="app.rag.practice")
        store = FakePracticeStore([make_payload()], fail=True)

        hits = await search_practice(
            "спор", top_k=3, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert hits == []
        assert "Поиск практики не удался" in caplog.text

    async def test_practice_context_empty_is_gap(self) -> None:
        store = FakePracticeStore([], exists=True)

        blocks = await practice_context_for_case(
            "спор", top_k=3, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert blocks == []

    async def test_practice_context_marks_official_and_kind(self) -> None:
        store = FakePracticeStore([make_payload()])

        blocks = await practice_context_for_case(
            "спор", top_k=1, store=store, embedder=MockEmbeddingProvider(DIM)
        )

        assert len(blocks) == 1
        assert "official: подтверждено" in blocks[0]
        assert "[kind: FOR_US]" in blocks[0]
        assert "Цитата:" in blocks[0]
