"""Переиндексация дела после маскирования документа."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qdrant_client import models
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.repositories import DocumentRepository
from app.embeddings import get_embedding_provider
from app.embeddings.base import Embedding, EmbeddingProvider
from app.ingestion.chunking import Chunk, chunk_text
from app.masking.models import MaskingError
from app.models.entities import CaseDocument, DocumentChunk
from app.rag.shared import get_store
from app.rag.store import CollectionName, VectorStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _PreparedDocument:
    document: CaseDocument
    chunks: list[Chunk]
    rows: list[DocumentChunk]


@dataclass(frozen=True, slots=True)
class _VectorPoint:
    point_id: str | int | uuid.UUID
    vector: list[float]
    payload: dict[str, Any]


def _case_filter(case_id: uuid.UUID, document_ids: Sequence[uuid.UUID]) -> models.Filter:
    # Старый ingestion мог сохранить document_id в payload.case_id. Поэтому
    # снимок и удаление ограничиваются и делом, и всеми его документами.
    conditions: list[models.Condition] = [
        models.FieldCondition(key="case_id", match=models.MatchValue(value=str(case_id)))
    ]
    conditions.extend(
        models.FieldCondition(key="document_id", match=models.MatchValue(value=str(item)))
        for item in document_ids
    )
    return models.Filter(should=conditions)


def _snapshot_vectors(
    store: VectorStore,
    case_id: uuid.UUID,
    document_ids: Sequence[uuid.UUID],
) -> list[_VectorPoint]:
    collection = CollectionName.DOCUMENTS.value
    if not store.client.collection_exists(collection):
        return []

    snapshot: list[_VectorPoint] = []
    offset: str | int | uuid.UUID | None = None
    while True:
        records, offset = store.client.scroll(
            collection_name=collection,
            scroll_filter=_case_filter(case_id, document_ids),
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=True,
        )
        for record in records:
            vector = record.vector
            if not isinstance(vector, Sequence) or isinstance(vector, str | bytes):
                raise MaskingError("Старый векторный индекс имеет неподдерживаемый формат")
            values: list[float] = []
            for raw_value in list(vector):
                if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                    raise MaskingError("Старый векторный индекс содержит некорректные векторы")
                values.append(float(raw_value))
            snapshot.append(
                _VectorPoint(
                    point_id=record.id,
                    vector=values,
                    payload=dict(record.payload or {}),
                )
            )
        if offset is None:
            return snapshot


def _delete_case_vectors(
    store: VectorStore,
    case_id: uuid.UUID,
    document_ids: Sequence[uuid.UUID],
) -> None:
    collection = CollectionName.DOCUMENTS.value
    if not store.client.collection_exists(collection):
        return
    store.client.delete(
        collection_name=collection,
        points_selector=models.FilterSelector(
            filter=_case_filter(case_id, document_ids)
        ),
        wait=True,
    )
    if _snapshot_vectors(store, case_id, document_ids):
        raise MaskingError("Старые векторы не удалось удалить из индекса")


def _restore_vectors(
    store: VectorStore,
    case_id: uuid.UUID,
    document_ids: Sequence[uuid.UUID],
    snapshot: Sequence[_VectorPoint],
) -> None:
    _delete_case_vectors(store, case_id, document_ids)
    if snapshot:
        store.client.upsert(
            collection_name=CollectionName.DOCUMENTS.value,
            points=[
                models.PointStruct(
                    id=item.point_id,
                    vector=item.vector,
                    payload=item.payload,
                )
                for item in snapshot
            ],
            wait=True,
        )
    restored = _snapshot_vectors(store, case_id, document_ids)
    if len(restored) != len(snapshot):
        raise MaskingError("Восстановленный индекс не совпадает с резервной копией")
    expected = {str(item.point_id): item for item in snapshot}
    for item in restored:
        original = expected.get(str(item.point_id))
        if original is None or item.vector != original.vector or item.payload != original.payload:
            raise MaskingError("Восстановленный индекс не совпадает с резервной копией")


def _discard_staging_collection(store: VectorStore, collection: str) -> None:
    try:
        if store.client.collection_exists(collection):
            store.client.delete_collection(collection)
    except Exception:  # noqa: BLE001
        # Временная коллекция не используется поиском и не содержит старые
        # сырые векторы. Её уборка не должна менять результат завершённой
        # транзакции или скрывать исходную ошибку rollback.
        logger.warning("Не удалось удалить временную коллекцию переиндексации")


async def _embed_texts(
    provider: EmbeddingProvider,
    texts: Sequence[str],
    *,
    settings: Settings,
) -> list[list[float]]:
    vectors: list[list[float]] = []
    try:
        for start in range(0, len(texts), settings.embedding_batch_size):
            batch = texts[start : start + settings.embedding_batch_size]
            embedded = await provider.embed(batch)
            if len(embedded) != len(batch):
                raise MaskingError(
                    "Провайдер эмбеддингов вернул неполный результат"
                )
            vectors.extend(embedded)
    except MaskingError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MaskingError(
            f"Не удалось построить эмбеддинги: {type(exc).__name__}"
        ) from exc
    return vectors


def _embeddings_for(
    document: CaseDocument,
    chunks: Sequence[Chunk],
    vectors: Sequence[Sequence[float]],
) -> list[Embedding]:
    return [
        Embedding(
            vector=list(vector),
            chunk_id=chunk.anchor,
            document_id=str(document.id),
            filename=document.filename,
            document_type=document.document_type,
            page=chunk.page,
            paragraph=chunk.paragraph,
            character_start=chunk.character_start,
            character_end=chunk.character_end,
            text=chunk.text[:4000],
        )
        for chunk, vector in zip(chunks, vectors, strict=True)
    ]


def _write_vectors(
    store: VectorStore,
    collection: str,
    embeddings: Sequence[Embedding],
) -> None:
    if not embeddings:
        return
    written = store.upsert(collection, list(embeddings))
    if written != len(embeddings):
        raise MaskingError("Не удалось полностью записать векторы в индекс")


def _verify_live_vectors(
    store: VectorStore,
    case_id: uuid.UUID,
    document_ids: Sequence[uuid.UUID],
    embeddings: Sequence[Embedding],
) -> None:
    actual = _snapshot_vectors(store, case_id, document_ids)
    expected_ids = {item.chunk_id for item in embeddings}
    actual_ids = {str(item.payload.get("chunk_id", "")) for item in actual}
    if len(actual) != len(embeddings) or actual_ids != expected_ids:
        raise MaskingError("Новый индекс не совпадает с маскированными фрагментами")


async def reindex_after_masking(
    session: AsyncSession,
    case_id: uuid.UUID,
    settings: Settings,
    *,
    store: VectorStore | None = None,
    embeddings: EmbeddingProvider | None = None,
) -> dict[str, int]:
    """Атомарно заменить чанки и индекс маскированным текстом всех документов.

    Сначала все эмбеддинги и временная коллекция подтверждаются без изменения
    рабочего индекса. Затем снимается резервная копия рабочего индекса, новые
    векторы переписываются, а БД коммитится только после проверки замены.
    Любой сбой после касания рабочего индекса восстанавливает резервную копию.
    """

    provider = embeddings if embeddings is not None else get_embedding_provider()
    vector_store = store or get_store(settings)
    documents = DocumentRepository(session)
    rows = await documents.list_for_case(case_id)
    document_ids = [document.id for document in rows]
    collection = CollectionName.DOCUMENTS.value
    staging_collection = f"{collection}_masking_{uuid.uuid4().hex}"
    backup: list[_VectorPoint] = []
    live_touched = False

    try:
        probe_texts = [row.text[:512] for row in rows if row.text.strip()][:4]
        if probe_texts:
            await _embed_texts(provider, probe_texts, settings=settings)

        prepared: list[_PreparedDocument] = []
        all_embeddings: list[Embedding] = []
        for document in rows:
            chunks = chunk_text(
                document.text,
                document_id=str(document.id),
                pages=[],
                settings=settings,
            )
            chunk_rows = [
                DocumentChunk(
                    document_id=document.id,
                    case_id=case_id,
                    chunk_index=chunk.index,
                    text=chunk.text,
                    page=chunk.page,
                    paragraph=chunk.paragraph,
                    character_start=chunk.character_start,
                    character_end=chunk.character_end,
                    anchor=chunk.anchor,
                )
                for chunk in chunks
            ]
            vectors = await _embed_texts(
                provider,
                [chunk.text for chunk in chunks],
                settings=settings,
            )
            all_embeddings.extend(_embeddings_for(document, chunks, vectors))
            prepared.append(_PreparedDocument(document, chunks, chunk_rows))

        # Ошибка constraints/ORM должна возникнуть до изменения внешнего индекса.
        await session.flush()
        _write_vectors(vector_store, staging_collection, all_embeddings)
        backup = _snapshot_vectors(vector_store, case_id, document_ids)

        live_touched = True
        _delete_case_vectors(vector_store, case_id, document_ids)
        _write_vectors(vector_store, collection, all_embeddings)
        _verify_live_vectors(vector_store, case_id, document_ids, all_embeddings)

        for item in prepared:
            await documents.replace_chunks(item.document.id, item.rows)
        await session.commit()
    except Exception as exc:
        rollback_failed = False
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            rollback_failed = True

        if live_touched:
            try:
                _restore_vectors(vector_store, case_id, document_ids, backup)
            except Exception:  # noqa: BLE001
                raise MaskingError(
                    "Переиндексация не завершена; восстановить старый индекс не удалось"
                ) from exc
        if rollback_failed:
            raise MaskingError(
                "Переиндексация не завершена; откатить транзакцию БД не удалось"
            ) from exc
        if isinstance(exc, MaskingError):
            raise
        raise MaskingError(
            f"Переиндексация не завершена: {type(exc).__name__}"
        ) from exc
    finally:
        _discard_staging_collection(vector_store, staging_collection)

    return {
        "documents": len(rows),
        "chunks": sum(len(item.chunks) for item in prepared),
        "indexed": len(all_embeddings),
    }
