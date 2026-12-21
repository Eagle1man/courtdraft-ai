"""Переиндексация после маскирования документа."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from qdrant_client import QdrantClient, models
from sqlalchemy import select

from app.config import AppEnv, Settings
from app.db.bootstrap import ensure_schema
from app.embeddings.base import Embedding
from app.main import create_app
from app.models.entities import CaseDocument, DocumentChunk
from app.rag.store import VectorStore
from app.services.case_service import db

RAW = "Истец Воронцова Мария Андреевна, РПО 10900000001234"
RAW_SECOND = "Ответчик Орлов Иван Петрович, РПО 10900000005678"
LIVE_COLLECTION = "case_documents"


class FakeEmbeddings:
    def __init__(self, *, fail: bool = False, fail_on_call: int | None = None) -> None:
        self.fail = fail
        self.fail_on_call = fail_on_call
        self.calls = 0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail or self.calls == self.fail_on_call:
            raise RuntimeError("эмбеддинги недоступны")
        return [[0.1, 0.2] for _ in texts]


@dataclass
class _Point:
    id: str
    vector: list[float]
    payload: dict[str, Any]


class _FakeClient:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def collection_exists(self, collection_name: str) -> bool:
        return collection_name in self.store.points

    def scroll(
        self,
        collection_name: str,
        scroll_filter: Any = None,
        limit: int = 100,
        offset: Any = None,
        with_payload: Any = True,
        with_vectors: Any = False,
    ) -> tuple[list[_Point], None]:
        points = self.store.points.get(collection_name, {})
        return [point for point in points.values() if _matches(point, scroll_filter)], None

    def upsert(self, collection_name: str, points: Sequence[Any], **kwargs: Any) -> None:
        self.store.points.setdefault(collection_name, {})
        for item in points:
            self.store.points[collection_name][str(item.id)] = _Point(
                id=str(item.id),
                vector=list(item.vector),
                payload=dict(item.payload or {}),
            )

    def delete(self, collection_name: str, points_selector: Any, **kwargs: Any) -> None:
        points = self.store.points.get(collection_name, {})
        selector = getattr(points_selector, "filter", None)
        if selector is None:
            self.store.points[collection_name] = {}
            return
        for point_id, point in list(points.items()):
            if _matches(point, selector):
                del points[point_id]

    def delete_collection(self, collection_name: str) -> None:
        self.store.points.pop(collection_name, None)


class FakeStore:
    def __init__(self, *, fail_live_upsert: bool = False) -> None:
        self.points: dict[str, dict[str, _Point]] = {}
        self.fail_live_upsert = fail_live_upsert
        self.client = _FakeClient(self)

    def upsert(self, collection: str, embeddings: list[Any]) -> int:
        if collection == LIVE_COLLECTION and self.fail_live_upsert:
            return 0
        self.client.upsert(
            collection,
            [
                models.PointStruct(
                    id=_point_id(item.chunk_id),
                    vector=item.vector,
                    payload={
                        "chunk_id": item.chunk_id,
                        "document_id": item.document_id,
                        "case_id": item.chunk_id.split(":", 1)[0],
                        "filename": item.filename,
                        "document_type": item.document_type,
                        "page": item.page,
                        "paragraph": item.paragraph,
                        "character_start": item.character_start,
                        "character_end": item.character_end,
                        "text": item.text[:4000],
                    },
                )
                for item in embeddings
            ],
        )
        return len(embeddings)


def _matches(point: _Point, condition: Any) -> bool:
    if condition is None:
        return True
    should = list(getattr(condition, "should", None) or [])
    if should:
        return any(point.payload.get(item.key) == item.match.value for item in should)
    must = list(getattr(condition, "must", None) or [])
    return all(point.payload.get(item.key) == item.match.value for item in must)


def _point_id(chunk_id: str) -> str:
    try:
        return str(uuid.UUID(chunk_id))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def _seed_vector(
    store: FakeStore,
    *,
    document_id: str,
    chunk_id: str,
    text: str,
) -> None:
    store.client.upsert(
        LIVE_COLLECTION,
        [
            models.PointStruct(
                id=_point_id(chunk_id),
                vector=[0.3, 0.4],
                payload={
                    "chunk_id": chunk_id,
                    "document_id": document_id,
                    # Старый ingestion сохраняет сюда document_id, поэтому
                    # rollback обязан искать векторы и по document_id.
                    "case_id": document_id,
                    "text": text,
                },
            )
        ],
    )


def _vector_snapshot(store: FakeStore) -> dict[str, tuple[list[float], dict[str, Any]]]:
    return {
        point_id: (list(point.vector), dict(point.payload))
        for point_id, point in store.points.get(LIVE_COLLECTION, {}).items()
    }


def _qdrant_snapshot(
    store: VectorStore, document_id: str
) -> dict[str, tuple[list[float], dict[str, Any]]]:
    records, _ = store.client.scroll(
        collection_name=LIVE_COLLECTION,
        scroll_filter=models.Filter(
            must=[
                models.FieldCondition(
                    key="document_id", match=models.MatchValue(value=document_id)
                )
            ]
        ),
        with_payload=True,
        with_vectors=True,
    )
    return {
        str(record.id): (list(record.vector or []), dict(record.payload or {}))
        for record in records
    }


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "mask_reindex.db"
    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
    )
    assert await db.connect(settings)
    await ensure_schema()
    app = create_app(settings)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            yield test_client
    finally:
        await db.disconnect()


async def _create_case(client: AsyncClient) -> str:
    response = await client.post(
        "/api/cases",
        json={
            "case_number": "MASK-1",
            "court_name": "Тестовый суд",
            "case_type": "civil",
            "is_synthetic": True,
            "student_code": "S01",
        },
        params={"student_code": "S01"},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _register_document(client: AsyncClient, case_id: str, text: str) -> str:
    response = await client.post(
        f"/api/cases/{case_id}/documents",
        params={"student_code": "S01"},
        json={
            "filename": "material.txt",
            "document_type": "OTHER",
            "mime_type": "text/plain",
            "text": text,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _apply(client: AsyncClient, case_id: str, document_id: str) -> Any:
    preview = await client.post(
        f"/api/cases/{case_id}/masking/preview",
        params={"student_code": "S01"},
        json={"target_type": "document", "target_id": document_id},
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    return await client.post(
        f"/api/cases/{case_id}/masking/apply",
        params={"student_code": "S01"},
        json={
            "target_type": "document",
            "target_id": document_id,
            "approved_finding_ids": [item["id"] for item in data["findings"]],
            "preview_token": data["preview_token"],
            "confirmed": True,
        },
    )


async def _document_state(document_id: str) -> dict[str, Any]:
    async with db.factory() as session:
        document = await session.get(CaseDocument, uuid.UUID(document_id))
        assert document is not None
        chunks = await session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document.id)
            .order_by(DocumentChunk.chunk_index)
        )
        return {
            "text": document.text,
            "sha256": document.sha256,
            "metadata": dict(document.metadata_json),
            "chunks": [
                {
                    "id": str(chunk.id),
                    "index": chunk.chunk_index,
                    "text": chunk.text,
                    "anchor": chunk.anchor,
                }
                for chunk in chunks
            ],
        }


def _patch_reindex(monkeypatch: Any, store: FakeStore, embeddings: FakeEmbeddings) -> None:
    import app.masking.reindex as reindex_module

    monkeypatch.setattr(reindex_module, "get_store", lambda settings: store)
    monkeypatch.setattr(reindex_module, "get_embedding_provider", lambda: embeddings)


async def test_apply_reindexes_masked_content_and_removes_old_chunks(
    client: AsyncClient, monkeypatch: Any
) -> None:
    case_id = await _create_case(client)
    document_id = await _register_document(client, case_id, RAW)
    stale_chunk_id = f"{document_id}:stale"
    store = FakeStore()
    _seed_vector(
        store,
        document_id=document_id,
        chunk_id=stale_chunk_id,
        text=RAW,
    )
    _patch_reindex(monkeypatch, store, FakeEmbeddings())

    response = await _apply(client, case_id, document_id)
    assert response.status_code == 200, response.text

    detail = await client.get(
        f"/api/cases/{case_id}/documents/{document_id}", params={"student_code": "S01"}
    )
    assert detail.status_code == 200
    assert "Воронцова" not in detail.json()["text"]
    assert "10900000001234" not in detail.json()["text"]

    state = await _document_state(document_id)
    current = _vector_snapshot(store)
    assert _point_id(stale_chunk_id) not in current
    assert len(current) == len(state["chunks"])
    assert {payload["chunk_id"] for _, payload in current.values()} == {
        chunk["anchor"] for chunk in state["chunks"]
    }
    assert all("Воронцова" not in payload["text"] for _, payload in current.values())
    assert all("10900000001234" not in payload["text"] for _, payload in current.values())


async def test_audit_hides_raw_pii_and_working_storage_is_clean_after_apply(
    client: AsyncClient, monkeypatch: Any
) -> None:
    case_id = await _create_case(client)
    document_id = await _register_document(client, case_id, RAW)
    store = FakeStore()
    _patch_reindex(monkeypatch, store, FakeEmbeddings())

    before = await client.get(
        f"/api/cases/{case_id}/masking/audit", params={"student_code": "S01"}
    )
    assert before.status_code == 200, before.text
    assert before.json()["findings"]
    assert "Воронцова" not in before.text
    assert "10900000001234" not in before.text

    assert (await _apply(client, case_id, document_id)).status_code == 200
    after = await client.get(
        f"/api/cases/{case_id}/masking/audit", params={"student_code": "S01"}
    )
    assert after.status_code == 200
    state = await _document_state(document_id)
    assert "Воронцова" not in state["text"]
    assert "10900000001234" not in state["text"]
    assert all("Воронцова" not in chunk["text"] for chunk in state["chunks"])
    assert all("10900000001234" not in chunk["text"] for chunk in state["chunks"])
    locations = [item["location"] for item in after.json()["findings"]]
    assert all(
        location.get("entity") == "original_file"
        and location.get("storage") == "originals"
        for location in locations
    )


async def test_apply_rolls_back_when_embeddings_unavailable(
    client: AsyncClient, monkeypatch: Any
) -> None:
    case_id = await _create_case(client)
    document_id = await _register_document(client, case_id, RAW)
    baseline = await _document_state(document_id)
    store = FakeStore()
    _seed_vector(
        store,
        document_id=document_id,
        chunk_id=f"{document_id}:0",
        text=RAW,
    )
    vectors_before = _vector_snapshot(store)
    _patch_reindex(monkeypatch, store, FakeEmbeddings(fail=True))

    response = await _apply(client, case_id, document_id)
    assert response.status_code == 503, response.text

    assert await _document_state(document_id) == baseline
    assert _vector_snapshot(store) == vectors_before


async def test_apply_rolls_back_when_indexing_fails_after_preflight(
    client: AsyncClient, monkeypatch: Any
) -> None:
    case_id = await _create_case(client)
    document_id = await _register_document(client, case_id, RAW)
    baseline = await _document_state(document_id)
    store = FakeStore()
    _seed_vector(
        store,
        document_id=document_id,
        chunk_id=f"{document_id}:0",
        text=RAW,
    )
    vectors_before = _vector_snapshot(store)
    embeddings = FakeEmbeddings(fail_on_call=2)
    _patch_reindex(monkeypatch, store, embeddings)

    response = await _apply(client, case_id, document_id)
    assert response.status_code == 503, response.text
    assert embeddings.calls == 2

    assert await _document_state(document_id) == baseline
    assert _vector_snapshot(store) == vectors_before


async def test_apply_rolls_back_every_document_when_second_document_fails(
    client: AsyncClient, monkeypatch: Any
) -> None:
    case_id = await _create_case(client)
    first_id = await _register_document(client, case_id, RAW)
    second_id = await _register_document(client, case_id, RAW_SECOND)
    baselines = {
        document_id: await _document_state(document_id)
        for document_id in (first_id, second_id)
    }
    store = FakeStore()
    for document_id, text in ((first_id, RAW), (second_id, RAW_SECOND)):
        _seed_vector(
            store,
            document_id=document_id,
            chunk_id=f"{document_id}:0",
            text=text,
        )
    vectors_before = _vector_snapshot(store)
    embeddings = FakeEmbeddings(fail_on_call=3)
    _patch_reindex(monkeypatch, store, embeddings)

    response = await _apply(client, case_id, first_id)
    assert response.status_code == 503, response.text
    assert embeddings.calls == 3

    for document_id, baseline in baselines.items():
        assert await _document_state(document_id) == baseline
    assert _vector_snapshot(store) == vectors_before


async def test_apply_restores_old_vectors_when_live_upsert_fails(
    client: AsyncClient, monkeypatch: Any
) -> None:
    case_id = await _create_case(client)
    document_id = await _register_document(client, case_id, RAW)
    baseline = await _document_state(document_id)
    store = FakeStore(fail_live_upsert=True)
    _seed_vector(
        store,
        document_id=document_id,
        chunk_id=f"{document_id}:0",
        text=RAW,
    )
    vectors_before = _vector_snapshot(store)
    _patch_reindex(monkeypatch, store, FakeEmbeddings())

    response = await _apply(client, case_id, document_id)
    assert response.status_code == 503, response.text

    assert await _document_state(document_id) == baseline
    assert _vector_snapshot(store) == vectors_before


async def test_real_qdrant_backup_restore_and_successful_swap(
    client: AsyncClient, monkeypatch: Any
) -> None:
    import app.masking.reindex as reindex_module

    case_id = await _create_case(client)
    document_id = await _register_document(client, case_id, RAW)
    baseline = await _document_state(document_id)
    qdrant = QdrantClient(":memory:")
    store = VectorStore(qdrant, dimension=2)
    stale_chunk_id = f"{document_id}:stale"
    assert store.upsert(
        LIVE_COLLECTION,
        [
            Embedding(
                vector=[0.3, 0.4],
                chunk_id=stale_chunk_id,
                document_id=document_id,
                text=RAW,
            )
        ],
    ) == 1
    vectors_before = _qdrant_snapshot(store, document_id)
    original_upsert = store.upsert

    def fail_live_upsert(collection: str, embeddings: list[Any]) -> int:
        if collection == LIVE_COLLECTION:
            return 0
        return original_upsert(collection, embeddings)

    monkeypatch.setattr(reindex_module, "get_store", lambda settings: store)
    monkeypatch.setattr(reindex_module, "get_embedding_provider", lambda: FakeEmbeddings())
    monkeypatch.setattr(store, "upsert", fail_live_upsert)
    try:
        response = await _apply(client, case_id, document_id)
        assert response.status_code == 503, response.text
        assert await _document_state(document_id) == baseline
        assert _qdrant_snapshot(store, document_id) == vectors_before

        monkeypatch.setattr(store, "upsert", original_upsert)
        response = await _apply(client, case_id, document_id)
        assert response.status_code == 200, response.text
        state = await _document_state(document_id)
        current = _qdrant_snapshot(store, document_id)
        assert _point_id(stale_chunk_id) not in current
        assert len(current) == len(state["chunks"])
        assert all("Воронцова" not in payload["text"] for _, payload in current.values())
    finally:
        qdrant.close()
