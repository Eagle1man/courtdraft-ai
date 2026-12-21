"""Построить RAG-индекс из собранного корпуса.

Вход — каталог Corpus (`rag/laws.jsonl`, `rag/practice.jsonl` из
`scripts.import_corpus`). Выход — Qdrant (режим `local` задаётся переменными
QDRANT_MODE/QDRANT_PATH) и манифест с проверкой цитируемости.

По умолчанию используется детерминированный лексический провайдер `hash`:
он работает без модели и без сети, но **не семантический**. Для настоящего
качества задайте `--provider local` и поднимите bge-m3 через Ollama.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.datasets.law_corpus import LawArticle, LawChunk, chunk_article  # noqa: E402
from app.embeddings.base import Embedding, EmbeddingProvider  # noqa: E402
from app.embeddings.local import HashEmbeddingProvider  # noqa: E402
from app.rag.laws import cite, index_law_chunks, search_laws  # noqa: E402
from app.rag.practice import PRACTICE_DOCUMENT_TYPE  # noqa: E402
from app.rag.shared import get_store  # noqa: E402
from app.rag.store import CollectionName  # noqa: E402

logger = logging.getLogger(__name__)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"нет файла корпуса: {path}")
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _iso_date(value: Any) -> date | None:
    """Даты экспорта приходят строками ISO; невалидная дата — неизвестная."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _law_chunks(rows: list[dict[str, Any]]) -> list[LawChunk]:
    chunks: list[LawChunk] = []
    for row in rows:
        article = LawArticle(
            number=str(row["article"]),
            title=str(row.get("title", "")),
            part=str(row.get("part", "")),
            text=str(row.get("text", "")),
        )
        pieces = chunk_article(article, code=row["code"], max_chars=1800, overlap=180)
        if not pieces:
            pieces = [
                LawChunk(
                    chunk_id=f"{row['code']}:art{row['article']}:0",
                    code=row["code"],
                    article=str(row["article"]),
                    title=article.title,
                    part=article.part,
                    text=article.text,
                    order=0,
                )
            ]
        # Даты редакции обязаны дойти до payload: без них фильтр
        # `effective_on` молча отбрасывает все нормы.
        effective_from = _iso_date(row.get("effective_from"))
        effective_to = _iso_date(row.get("effective_to"))
        chunks.extend(
            LawChunk(
                chunk_id=piece.chunk_id,
                code=piece.code,
                article=piece.article,
                title=piece.title,
                part=piece.part,
                text=piece.text,
                order=piece.order,
                effective_from=effective_from,
                effective_to=effective_to,
            )
            for piece in pieces
        )
    return chunks


def _split_text(text: str, *, max_chars: int = 1200, overlap: int = 150) -> list[str]:
    """Нарезать длинное решение на пассажи перед эмбеддингом.

    bge-m3 на ВМ работает с context 4096. Целое постановление Пленума
    занимает больше и уходит в бесконечный пересчёт: запрос висит до
    таймаута, а runner Ollama продолжает жечь все ядра. Короткие
    пассажи той же длины, что и пассажи кодексов, индексируются быстро.
    """
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    parts: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(start + max_chars, len(cleaned))
        part = cleaned[start:end].strip()
        if len(part) >= 60:
            parts.append(part)
        if end >= len(cleaned):
            break
        start = end - overlap
    return parts


def _year_from_decision_date(value: Any) -> int | None:
    """Год из даты решения. Невалидная дата — None, а не догадка."""
    iso = _iso_date(value)
    if iso is not None:
        return iso.year
    if isinstance(value, str):
        match = re.match(r"\d{1,2}\.\d{1,2}\.(\d{4})", value.strip())
        if match:
            year = int(match.group(1))
            if 1900 <= year <= 2100:
                return year
    return None


def _practice_metadata(row: dict[str, Any]) -> dict[str, Any]:
    """Реквизиты практики для payload.

    Переносятся только явно присутствующие поля. `official` и `kind` не
    выводятся из суда или текста: если их нет в корпусе, поиск честно
    покажет `official=false` и `kind=UNKNOWN`.
    """
    metadata: dict[str, Any] = {}
    for key in (
        "instance",
        "region",
        "composition",
        "outcome",
        "summary",
        "quote",
        "case_ref",
        "source_status",
        "official_source",
        "official_confirmed_by",
    ):
        value = row.get(key)
        if value not in (None, ""):
            metadata[key] = value

    decision_date = row.get("decision_date")
    iso_decision = _iso_date(decision_date)
    if iso_decision is not None:
        metadata["decision_date"] = iso_decision.isoformat()
    elif decision_date not in (None, ""):
        metadata["decision_date"] = str(decision_date)

    year = row.get("year")
    if not isinstance(year, int) or isinstance(year, bool):
        year = _year_from_decision_date(decision_date)
    if isinstance(year, int) and not isinstance(year, bool) and 1900 <= year <= 2100:
        metadata["year"] = year

    official = row.get("official")
    if isinstance(official, bool):
        metadata["official"] = official

    kind = row.get("kind")
    if isinstance(kind, str) and kind.strip().upper() in {"FOR_US", "CONTRA"}:
        metadata["kind"] = kind.strip().upper()
    return metadata


def _practice_embeddings(rows: list[dict[str, Any]], dimension: int) -> list[Embedding]:
    records: list[Embedding] = []
    for row in rows:
        document_id = str(row.get("case_ref") or row["id"])
        filename = f"Практика, {row.get('case_kind', 'не указано')}"
        court = str(row.get("court") or "") or None
        category = str(row.get("case_kind") or row.get("category") or "") or None
        metadata = _practice_metadata(row)
        for order, piece in enumerate(_split_text(str(row.get("text", "")))):
            records.append(
                Embedding(
                    vector=[0.0] * dimension,  # заполняется ниже батчем
                    chunk_id=f"practice:{row['id']}:{order:03d}",
                    document_id=document_id,
                    filename=filename,
                    document_type=PRACTICE_DOCUMENT_TYPE,
                    paragraph=order,
                    text=piece,
                    court=court,
                    category=category,
                    metadata=metadata,
                )
            )
    return records


async def _embed_batches(
    provider: EmbeddingProvider,
    texts: Sequence[str],
    *,
    batch_size: int = 32,
) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = list(texts[start : start + batch_size])
        vectors.extend(await provider.embed(batch))
    return vectors


async def _verify(
    store: Any,
    embedder: EmbeddingProvider,
    rows: list[dict[str, Any]],
    *,
    limit: int,
) -> dict[str, Any]:
    checked = 0
    hits = 0
    for row in rows[:limit]:
        query = f"{row['code']} статья {row['article']} {row.get('title', '')}"
        results = await search_laws(store, embedder, query, top_k=5)
        checked += 1
        if any(str(row["article"]) in cite(item) for item in results):
            hits += 1
    return {"checked": checked, "found": hits, "accuracy": hits / checked if checked else 0.0}


async def _run(args: argparse.Namespace) -> None:
    settings = get_settings()
    laws = _read_jsonl(args.corpus / "rag" / "laws.jsonl")
    practice = _read_jsonl(args.corpus / "rag" / "practice.jsonl")
    if not laws and not practice:
        raise SystemExit("в корпусе нет ни норм, ни практики — индекс собирать не из чего")

    if args.provider == "hash":
        embedder: EmbeddingProvider = HashEmbeddingProvider(dimension=settings.embedding_dim)
    else:
        from app.embeddings import build_embedding_provider

        embedder = build_embedding_provider(settings)
        if not await embedder.health():
            raise SystemExit(
                "локальная embedding-модель недоступна; поднимите bge-m3 "
                "через Ollama или используйте --provider hash"
            )

    store = get_store(settings)
    chunks = _law_chunks(laws)
    written_laws = 0
    if not args.skip_laws:
        written_laws = await index_law_chunks(store, embedder, chunks)

    written_practice = 0
    practice_error = ""
    if practice and not args.laws_only:
        try:
            records = _practice_embeddings(practice, embedder.dimension)
            vectors = await _embed_batches(embedder, [item.text for item in records])
            filled = [
                item.model_copy(update={"vector": vector})
                for item, vector in zip(records, vectors, strict=True)
            ]
            written_practice = store.upsert(CollectionName.CASES.value, filled)
        except Exception as exc:  # noqa: BLE001
            # Нормы важнее практики: падение на девяти решениях не должно
            # аннулировать уже записанный индекс кодексов.
            practice_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            logger.warning("Практика не проиндексирована: %s", practice_error)

    verification = (
        await _verify(store, embedder, laws, limit=args.verify)
        if args.verify
        else {"checked": 0, "found": 0, "accuracy": 0.0}
    )

    manifest = {
        "format": "courtdraft-rag-index/v1",
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "corpus": str(args.corpus.resolve()),
        "provider": embedder.name,
        "provider_status": embedder.status.value,
        "dimension": embedder.dimension,
        "semantic": embedder.name != "hash-fallback",
        "note": (
            "хеш-провайдер лексический, не семантический: качество поиска ниже"
            if embedder.name == "hash-fallback"
            else "семантический провайдер"
        ),
        "counts": {
            "laws": len(laws),
            "law_chunks": len(chunks),
            "written_laws": written_laws,
            "practice": len(practice),
            "written_practice": written_practice,
            # Фактическое число точек в индексе: `written_laws` при
            # --skip-laws равен нулю, а проверять нужно реальное состояние.
            "stored_laws": store.stats(CollectionName.LAWS.value).points,
            "stored_practice": store.stats(CollectionName.CASES.value).points,
        },
        "verification": verification,
        "skip_laws": bool(args.skip_laws),
        "practice_error": practice_error,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"провайдер: {embedder.name} ({embedder.status.value})")
    print(f"норм: {len(laws)}, пассажей: {len(chunks)}, записано: {written_laws}")
    print(f"практика: {len(practice)}, записано: {written_practice}")
    if args.verify:
        print(
            "проверка цитирования: "
            f"{verification['found']}/{verification['checked']}"
        )
    print(f"манифест: {args.out.resolve()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="каталог корпуса")
    parser.add_argument("--out", type=Path, required=True, help="JSON-манифест индекса")
    parser.add_argument(
        "--provider", choices=("hash", "local"), default="hash"
    )
    parser.add_argument("--verify", type=int, default=10)
    parser.add_argument("--laws-only", action="store_true")
    parser.add_argument(
        "--skip-laws",
        action="store_true",
        help="не переиндексировать нормы, если они уже записаны в этот индекс",
    )
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
