"""Метаданные и фильтры гибридного поиска (Фаза B).

Проверяем не только построение фильтра, но и то, что поля действительно
доживают до payload Qdrant: фильтр по отсутствующему полю возвращает
пустоту, не сообщая об ошибке, — такую поломку видно только на живом поиске.
"""

from __future__ import annotations

from datetime import date

from qdrant_client import QdrantClient

from app.agents.evidence_pack import EvidencePack
from app.config import Settings
from app.datasets.law_corpus import LawChunk
from app.embeddings.base import Embedding
from app.embeddings.mock import MockEmbeddingProvider
from app.rag import laws as laws_module
from app.rag.laws import index_law_chunks, search_laws
from app.rag.retrieval import BM25Index, Document, Retriever
from app.rag.store import CollectionName, SearchFilters, SearchResult, VectorStore

DIM = 64


def make_store() -> VectorStore:
    return VectorStore(QdrantClient(":memory:"), dimension=DIM)


def embedding(
    chunk_id: str,
    vector: list[float],
    text: str,
    **meta: object,
) -> Embedding:
    return Embedding(
        vector=vector,
        chunk_id=chunk_id,
        document_id="УК",
        document_type="LAW",
        text=text,
        **meta,  # type: ignore[arg-type]
    )


class TestPayloadMetadata:
    async def test_metadata_survives_roundtrip(self) -> None:
        store = make_store()
        vector = (await MockEmbeddingProvider(DIM).embed(["норма"]))[0]
        store.upsert(
            CollectionName.LAWS.value,
            [
                embedding(
                    "УК:art1:000",
                    vector,
                    "норма",
                    court="Верховный Суд РФ",
                    category="criminal",
                    effective_from=date(2026, 8, 15),
                    effective_to=date(2027, 1, 1),
                )
            ],
        )

        got = store.search(CollectionName.LAWS.value, vector, limit=1)[0].embedding
        assert got.court == "Верховный Суд РФ"
        assert got.category == "criminal"
        assert got.effective_from == date(2026, 8, 15)
        assert got.effective_to == date(2027, 1, 1)

    async def test_court_and_category_filters_select_one_point(self) -> None:
        store = make_store()
        vector = (await MockEmbeddingProvider(DIM).embed(["одинаковый текст"]))[0]
        store.upsert(
            CollectionName.LAWS.value,
            [
                embedding("a", vector, "одинаковый текст", court="Суд А", category="civil"),
                embedding("b", vector, "одинаковый текст", court="Суд Б", category="criminal"),
            ],
        )

        found = store.search(
            CollectionName.LAWS.value,
            vector,
            limit=10,
            filters=SearchFilters(court="Суд Б", category="criminal"),
        )
        assert [item.chunk_id for item in found] == ["b"]

    async def test_effective_on_selects_only_valid_edition(self) -> None:
        store = make_store()
        vector = (await MockEmbeddingProvider(DIM).embed(["статья 309"]))[0]
        store.upsert(
            CollectionName.LAWS.value,
            [
                embedding(
                    "old",
                    vector,
                    "статья 309",
                    effective_from=date(2010, 1, 1),
                    effective_to=date(2020, 1, 1),
                ),
                embedding(
                    "new",
                    vector,
                    "статья 309",
                    effective_from=date(2020, 1, 2),
                    effective_to=None,
                ),
            ],
        )

        found = store.search(
            CollectionName.LAWS.value,
            vector,
            limit=10,
            filters=SearchFilters(effective_on=date(2026, 1, 1)),
        )
        assert [item.chunk_id for item in found] == ["new"]


class TestBM25FilterParity:
    def test_court_category_and_edition_filters(self) -> None:
        index = BM25Index()
        index.add(
            Document(
                chunk_id="old",
                text="обязательства должны исполняться",
                court="Суд",
                category="civil",
                effective_from=date(2010, 1, 1),
                effective_to=date(2020, 1, 1),
            )
        )
        index.add(
            Document(
                chunk_id="new",
                text="обязательства должны исполняться",
                court="Суд",
                category="civil",
                effective_from=date(2020, 1, 2),
            )
        )

        hits = index.search(
            "обязательства исполняться",
            filters=SearchFilters(
                court="Суд", category="civil", effective_on=date(2026, 1, 1)
            ),
        )
        assert [hit.chunk_id for hit in hits] == ["new"]

        hits = index.search(
            "обязательства исполняться", filters=SearchFilters(court="Другой суд")
        )
        assert hits == []


class TestRetrieverFromStore:
    async def test_bm25_built_from_payload_and_fused_with_dense(self) -> None:
        store = make_store()
        provider = MockEmbeddingProvider(DIM)
        vector = (await provider.embed(["обязательства должны исполняться"]))[0]
        store.upsert(
            CollectionName.LAWS.value,
            [
                embedding(
                    "УК:art309:000",
                    vector,
                    "Обязательства должны исполняться надлежащим образом.",
                    effective_from=date(2020, 1, 1),
                )
            ],
        )

        retriever = Retriever(store, provider)
        assert retriever.index_bm25_from_store(CollectionName.LAWS.value) == 1

        result = await retriever.search(
            "обязательства исполняться",
            collection=CollectionName.LAWS.value,
            filters=SearchFilters(effective_on=date(2026, 1, 1)),
        )
        assert result.method == "rrf"
        assert result.dense_count > 0
        assert result.sparse_count > 0
        assert result.results[0].chunk_id == "УК:art309:000"


class TestLawChunksMetadata:
    async def test_edition_dates_reach_payload_and_filter(self) -> None:
        store = make_store()
        provider = MockEmbeddingProvider(DIM)
        chunks = [
            LawChunk(
                chunk_id="ГК РФ:art309:old",
                code="ГК РФ",
                article="309",
                title="Общие положения",
                part="",
                text="Обязательства должны исполняться надлежащим образом.",
                effective_from=date(2010, 1, 1),
                effective_to=date(2020, 1, 1),
            ),
            LawChunk(
                chunk_id="ГК РФ:art309:new",
                code="ГК РФ",
                article="309",
                title="Общие положения",
                part="",
                text="Обязательства должны исполняться надлежащим образом.",
                effective_from=date(2020, 1, 2),
            ),
        ]
        assert await index_law_chunks(store, provider, chunks) == 2

        found = await search_laws(
            store,
            provider,
            "обязательства исполняться",
            top_k=5,
            filters=SearchFilters(effective_on=date(2026, 1, 1)),
        )
        assert [item.chunk_id for item in found] == ["ГК РФ:art309:new"]

    async def test_law_context_passes_filters_to_hybrid_search(self, monkeypatch: object) -> None:
        settings = Settings(rag_laws_enabled=True, rag_laws_top_k=3, embedding_dim=DIM)
        filters = SearchFilters(effective_on=date(2025, 3, 1))
        calls: list[SearchFilters | None] = []

        async def fake_hybrid(
            query: str,
            *,
            top_k: int,
            filters: SearchFilters | None,
            settings: Settings | None,
        ) -> list[str]:
            calls.append(filters)
            return []

        monkeypatch.setattr(laws_module, "hybrid_law_search", fake_hybrid)  # type: ignore[attr-defined]
        await laws_module.law_context_for_case("договор займа", settings, filters=filters)
        assert calls[0] is filters

    async def test_no_edition_history_is_flagged(self, monkeypatch: object) -> None:
        """Корпус с одной редакцией не выдаёт её за действовавшую в прошлом."""
        settings = Settings(
            rag_laws_enabled=True,
            rag_laws_top_k=3,
            rag_laws_context_chars=500,
            embedding_dim=DIM,
        )
        filters = SearchFilters(effective_on=date(2020, 1, 1))
        calls: list[SearchFilters | None] = []

        async def fake_hybrid(
            query: str,
            *,
            top_k: int,
            filters: SearchFilters | None,
            settings: Settings | None,
        ) -> list[SearchResult]:
            calls.append(filters)
            if filters is not None:
                return []
            return [
                SearchResult(
                    embedding=Embedding(
                        vector=[],
                        chunk_id="ГК РФ:art395:000",
                        document_id="ГК РФ",
                        filename="Статья 395. Проценты",
                        document_type="LAW",
                        text="За пользование денежными средствами начисляются проценты.",
                    ),
                    score=1.0,
                    collection="legal_laws",
                )
            ]

        monkeypatch.setattr(laws_module, "hybrid_law_search", fake_hybrid)  # type: ignore[attr-defined]
        blocks = await laws_module.law_context_for_case(
            "проценты", settings, filters=filters
        )
        assert blocks
        assert "не подтверждена" in blocks[0]
        assert calls == [filters, None]


class TestApplyLawContext:
    async def test_filing_date_becomes_edition_filter(self, monkeypatch: object) -> None:
        from app.services import draft_service as drafts

        pack = EvidencePack(
            case_number="2-1/2026",
            documents={"claim.txt": "Истец просит взыскать долг."},
            items=[],
            filing_date=date(2025, 3, 1),
        )
        settings = Settings(rag_laws_enabled=True)
        seen: dict[str, object] = {}

        async def fake_context(
            query: str, cfg: Settings, *, filters: SearchFilters | None = None
        ) -> list[str]:
            seen["filters"] = filters
            return []

        monkeypatch.setattr(drafts, "get_settings", lambda: settings)  # type: ignore[attr-defined]
        monkeypatch.setattr(drafts, "law_context_for_case", fake_context)  # type: ignore[attr-defined]

        service = object.__new__(drafts.DraftService)
        await service.apply_law_context(pack)
        effective = seen["filters"]
        assert isinstance(effective, SearchFilters)
        assert effective.effective_on == date(2025, 3, 1)
