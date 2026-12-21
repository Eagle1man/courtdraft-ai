"""База знаний по нормам: индексация, поиск, постоянное хранилище."""

from __future__ import annotations

from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from app.config import QdrantMode, Settings
from app.datasets.law_corpus import LawChunk
from app.embeddings.mock import MockEmbeddingProvider
from app.rag.laws import (
    _LAW_CITE_RE,
    _format_provenance_tag,
    extract_material_laws,
    format_law_context,
    index_law_chunks,
    search_laws,
)
from app.rag.store import CollectionName, SearchFilters, VectorStore

CHUNKS = [
    LawChunk(
        chunk_id="ГК РФ:art395:000",
        code="ГК РФ",
        article="395",
        title="Ответственность за неисполнение денежного обязательства",
        part="Часть первая",
        text="За пользование чужими денежными средствами подлежат уплате проценты.",
    ),
    LawChunk(
        chunk_id="ГК РФ:art309:000",
        code="ГК РФ",
        article="309",
        title="Общие положения",
        part="Часть первая",
        text="Обязательства должны исполняться надлежащим образом.",
    ),
    LawChunk(
        chunk_id="ГПК РФ:art56:000",
        code="ГПК РФ",
        article="56",
        title="Обязанность доказывания",
        part="",
        text="Каждая сторона должна доказать обстоятельства, на которые ссылается.",
    ),
]


class TestCitationsAndProvenance:
    def test_genitive_plural_article_form_is_recognized(self) -> None:
        assert extract_material_laws("В силу статей 309, 310 ГК РФ") == [
            "ст. 309 ГК РФ",
            "ст. 310 ГК РФ",
        ]
        match = _LAW_CITE_RE.search("В силу статей 309 ГК РФ")
        assert match is not None
        assert match.group("article") == "309"

    @pytest.mark.parametrize(
        ("source_status", "consolidation_status"),
        [
            ("secondary_dataset", "derived_consolidation"),
            ("official", "history_unverified"),
            ("official", "secondary_dataset"),
        ],
    )
    def test_unproven_source_or_consolidation_is_never_verified(
        self, source_status: str, consolidation_status: str
    ) -> None:
        tag = _format_provenance_tag(
            {
                "status": "resolved",
                "source_status": source_status,
                "consolidation_status": consolidation_status,
            }
        )

        assert "edition_verified=false" in tag
        assert "edition_verified=true" not in tag

    def test_official_resolved_edition_is_verified(self) -> None:
        tag = _format_provenance_tag(
            {
                "status": "resolved",
                "source_status": "official",
                "consolidation_status": "derived_consolidation",
            }
        )

        assert "edition_verified=true" in tag


class TestIndexing:
    async def test_chunks_are_indexed(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        written = await index_law_chunks(store, MockEmbeddingProvider(1024), CHUNKS)
        assert written == 3

        found = await search_laws(
            store, MockEmbeddingProvider(1024), "проценты за пользование", top_k=3
        )
        assert found
        assert found[0].embedding.document_type == "LAW"

    async def test_empty_chunks_nothing_written(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        assert await index_law_chunks(store, MockEmbeddingProvider(1024), []) == 0

    async def test_empty_query_returns_nothing(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        assert await search_laws(store, MockEmbeddingProvider(1024), "  ") == []


class TestContext:
    async def test_context_has_citation(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        await index_law_chunks(store, MockEmbeddingProvider(1024), CHUNKS)
        results = await search_laws(
            store, MockEmbeddingProvider(1024), "обязательства должны исполняться", top_k=1
        )
        blocks = format_law_context(results, max_chars=2000)
        assert blocks
        assert blocks[0].startswith(("ГК РФ", "ГПК РФ"))
        assert "Статья" in blocks[0]


class TestLawContextInPrompt:
    def test_norms_added_to_reasoning_sections(self) -> None:
        from app.agents.draft_agent import build_section_prompt
        from app.agents.evidence_pack import EvidencePack, load_template

        pack = EvidencePack(
            case_number="2-1/2026",
            court_name="Суд",
            jurisdiction="civil",
            law_context=["ГК РФ, Статья 395. Ответственность: проценты."],
        )
        template = load_template()
        sections = {item["key"]: item for item in template["sections"]}

        motivating, _ = build_section_prompt(sections["motivating"], pack)
        established, _ = build_section_prompt(sections["established"], pack)
        operative, _ = build_section_prompt(sections["operative"], pack)

        assert "нормы права из базы знаний" in motivating
        assert "нормы права из базы знаний" in established
        assert "нормы права из базы знаний" not in operative


class TestLocalPersistence:
    async def test_index_survives_reopen(self, tmp_path: Path) -> None:
        """Файловый режим: индекс не исчезает после перезапуска.

        Ради этого режим и добавлялся: в `memory` база знаний строилась
        заново после каждого рестарта службы.
        """
        settings = Settings(
            qdrant_mode=QdrantMode.LOCAL,
            qdrant_path=str(tmp_path / "qdrant"),
            embedding_dim=1024,
        )
        store = VectorStore.from_settings(settings)
        assert await index_law_chunks(store, MockEmbeddingProvider(1024), CHUNKS) == 3
        store.client.close()

        reopened = VectorStore.from_settings(settings)
        results = await search_laws(
            reopened, MockEmbeddingProvider(1024), "проценты", top_k=3
        )
        assert results
        assert any(r.embedding.document_id == "ГК РФ" for r in results)
        reopened.client.close()

class TestSearchWithAsOfFilter:
    async def test_undated_chunks_are_not_hidden_by_effective_on(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        await index_law_chunks(store, MockEmbeddingProvider(1024), CHUNKS)

        # Дата обращения передана, но у чанков нет effective_from/effective_to.
        results = await search_laws(
            store,
            MockEmbeddingProvider(1024),
            "проценты за пользование чужими денежными средствами",
            top_k=3,
            filters=SearchFilters(effective_on=__import__("datetime").date(2026, 3, 1)),
        )
        assert results, "Нормы не должны исчезать из-за отсутствия effective_from в корпусе"
        assert any(r.embedding.document_id == "ГК РФ" for r in results)

    async def test_future_dated_chunk_is_excluded(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        future = LawChunk(
            chunk_id="ГК РФ:art395:future",
            code="ГК РФ",
            article="395",
            title="Ответственность за неисполнение денежного обязательства",
            part="Часть первая",
            text="Будущая редакция нормы о процентах за пользование чужими денежными средствами.",
            effective_from=__import__("datetime").date(2027, 1, 1),
        )
        await index_law_chunks(store, MockEmbeddingProvider(1024), [future])
        results = await search_laws(
            store,
            MockEmbeddingProvider(1024),
            "проценты за пользование чужими денежными средствами",
            top_k=3,
            filters=SearchFilters(effective_on=__import__("datetime").date(2026, 3, 1)),
        )
        assert results == []

    async def test_retrieve_law_context_finds_relevant_article(self, monkeypatch) -> None:
        from app.config import Settings
        from app.rag import laws as laws_mod
        from app.rag import shared as shared_mod

        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        provider = MockEmbeddingProvider(1024)
        await index_law_chunks(store, provider, CHUNKS)

        cfg = Settings(
            rag_laws_enabled=True,
            legal_verification_enabled=False,
            rag_laws_top_k=3,
            rag_laws_context_chars=1500,
            embedding_dim=1024,
        )

        monkeypatch.setattr(shared_mod, "get_store", lambda _cfg=None: store)
        monkeypatch.setattr(laws_mod, "get_store", lambda _cfg=None: store)

        class _FakeRetriever:
            bm25_size = 0

            async def search(self, query, *, collection, limit, filters=None):
                return type("R", (), {"results": []})()

        monkeypatch.setattr(shared_mod, "get_retriever", lambda _cfg=None: _FakeRetriever())
        monkeypatch.setattr(laws_mod, "get_retriever", lambda _cfg=None: _FakeRetriever())
        monkeypatch.setattr(laws_mod, "build_embedding_provider", lambda _cfg=None: provider)

        blocks = await laws_mod.retrieve_law_context(
            "проценты за пользование чужими денежными средствами ст. 395 ГК РФ",
            cfg,
            filters=SearchFilters(effective_on=__import__("datetime").date(2026, 3, 1)),
        )
        assert blocks, "Должен вернуться контекст нормы из существующего индекса"
        joined = "\n".join(blocks)
        assert "ГК РФ" in joined
        assert "395" in joined

    async def test_retrieve_law_context_empty_store_returns_empty(self, monkeypatch) -> None:
        from app.config import Settings
        from app.rag import laws as laws_mod
        from app.rag import shared as shared_mod

        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        provider = MockEmbeddingProvider(1024)

        cfg = Settings(
            rag_laws_enabled=True,
            legal_verification_enabled=False,
            rag_laws_top_k=3,
            rag_laws_context_chars=1500,
            embedding_dim=1024,
        )

        monkeypatch.setattr(shared_mod, "get_store", lambda _cfg=None: store)
        monkeypatch.setattr(laws_mod, "get_store", lambda _cfg=None: store)

        class _FakeRetriever:
            bm25_size = 0

            async def search(self, query, *, collection, limit, filters=None):
                return type("R", (), {"results": []})()

        monkeypatch.setattr(shared_mod, "get_retriever", lambda _cfg=None: _FakeRetriever())
        monkeypatch.setattr(laws_mod, "get_retriever", lambda _cfg=None: _FakeRetriever())
        monkeypatch.setattr(laws_mod, "build_embedding_provider", lambda _cfg=None: provider)

        blocks = await laws_mod.retrieve_law_context(
            "ст. 395 ГК РФ проценты",
            cfg,
            filters=SearchFilters(effective_on=__import__("datetime").date(2026, 3, 1)),
        )
        assert blocks == []

    async def test_collection_name_and_dimension(self) -> None:
        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        await index_law_chunks(store, MockEmbeddingProvider(1024), CHUNKS)
        stats = store.stats(CollectionName.LAWS.value)
        assert stats.exists is True
        assert stats.points == 3
        assert CollectionName.LAWS.value == "legal_laws"
        assert store.dimension == 1024
        assert CollectionName.LAWS.value == "legal_laws"
