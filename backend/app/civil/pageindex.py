"""PageIndex-поиск по материалам гражданского дела.

Обёртка над общим `app.pageindex`: превращает `EvidencePack` в документы
дерева и возвращает дословные выдержки с `document_id` и locators. Никаких
эмбеддингов и внешних вызовов.
"""

from __future__ import annotations

from typing import Any

from app.pageindex.models import Document, PageIndexHit
from app.pageindex.search import search_sync


def documents_from_pack(pack: Any) -> list[Document]:
    """Собрать документы из EvidencePack, не изменяя их текст."""
    documents: list[Document] = []
    raw = getattr(pack, "documents", None) or {}
    if isinstance(raw, dict):
        for document_id, text in raw.items():
            if text and str(text).strip():
                documents.append(
                    Document(
                        document_id=str(document_id),
                        name=str(document_id),
                        text=str(text),
                    )
                )
    else:
        for document_id, text in raw:
            if text and str(text).strip():
                documents.append(
                    Document(
                        document_id=str(document_id),
                        name=str(document_id),
                        text=str(text),
                    )
                )
    for item in getattr(pack, "items", []) or []:
        text = getattr(item, "text", "")
        if not text:
            continue
        identifier = str(getattr(item, "document_id", "") or getattr(item, "id", "item"))
        documents.append(
            Document(document_id=identifier, name=identifier, text=str(text))
        )
    return documents


def search_civil(
    query: str,
    pack: Any,
    *,
    top_k: int = 5,
) -> tuple[list[PageIndexHit], list[Any]]:
    """Найти фрагменты материалов дела с точными источниками."""
    return search_sync(query, documents_from_pack(pack), top_k=top_k)
