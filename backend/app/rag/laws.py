"""База знаний по нормам: индексация кодексов и поиск статей.

Зачем: на живом тесте 21 из 26 проектов применяли не тот кодекс, а
выдуманные ссылки на нормы встречались регулярно. Модель ссылается
увереннее, когда рядом лежит текст нормы, а не только её номер.

Модуль сознательно не решает, какие нормы применимы: он возвращает
наиболее близкие пассажи с точной ссылкой, а выбор остаётся за моделью
и проверкой. Ошибка поиска дешевле, чем подмена решения суда.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from contextlib import suppress
from datetime import date
from typing import Any

from app.config import Settings, get_settings
from app.datasets.law_corpus import LawChunk
from app.embeddings import build_embedding_provider
from app.embeddings.base import Embedding, EmbeddingProvider
from app.rag.shared import get_retriever, get_store
from app.rag.store import CollectionName, SearchFilters, SearchResult, VectorStore
from app.services.legal_sources import (
    is_official_source_status,
    is_verified_consolidation_status,
)

logger = logging.getLogger(__name__)

#: Тип документа для пассажа закона: отличается от материалов дела.
LAW_DOCUMENT_TYPE = "LAW"

_ARTICLE = r"\d+(?:\.\d+)*(?:\s*[-–—]\s*\d+(?:\.\d+)*)?"
_LAW_HEAD_RE = re.compile(
    rf"(?:ст\.|стат(?:ья|ьи|ье|ью|ьёй|ей|ьей|ьями|ьях|ьям|ьё|и)\.?)\s*"
    rf"({_ARTICLE}(?:\s*(?:,|и)\s*{_ARTICLE})*)",
    re.IGNORECASE,
)
_CODE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), code)
    for pattern, code in (
        (
            r"гражданск[а-яё-]*\s+процессуальн[а-яё-]*\s+кодекс[а-яё-]*",
            "ГПК РФ",
        ),
        (r"гражданск[а-яё-]*\s+кодекс[а-яё-]*", "ГК РФ"),
        (r"жилищн[а-яё-]*\s+кодекс[а-яё-]*", "ЖК РФ"),
        (r"налогов[а-яё-]*\s+кодекс[а-яё-]*", "НК РФ"),
        (r"семейн[а-яё-]*\s+кодекс[а-яё-]*", "СК РФ"),
        (r"трудов[а-яё-]*\s+кодекс[а-яё-]*", "ТК РФ"),
        (
            r"кодекс[а-яё-]*\s+об\s+административн[а-яё-]*\s+"
            r"правонарушени[а-яё-]*",
            "КОАП РФ",
        ),
        (r"арбитражн[а-яё-]*\s+процессуальн[а-яё-]*\s+кодекс[а-яё-]*", "АПК РФ"),
        (r"бюджетн[а-яё-]*\s+кодекс[а-яё-]*", "БК РФ"),
        (r"земельн[а-яё-]*\s+кодекс[а-яё-]*", "ЗК РФ"),
    )
)
_CODE_ABBR_RE = re.compile(
    r"\b(ГПК|ГК|ЖК|НК|СК|ТК|УПК|УК|КОАП|АПК|БК|ЗК|КАС)\s*РФ\b",
    re.IGNORECASE,
)


def _to_embedding(chunk: LawChunk, vector: Sequence[float]) -> Embedding:
    return Embedding(
        vector=list(vector),
        chunk_id=chunk.chunk_id,
        document_id=chunk.code,
        # Ссылка, которую увидит человек: «ГК РФ, Статья 395. …».
        filename=f"Статья {chunk.article}. {chunk.title}",
        document_type=LAW_DOCUMENT_TYPE,
        paragraph=chunk.order,
        text=chunk.text,
        effective_from=chunk.effective_from,
        effective_to=chunk.effective_to,
        court=chunk.court,
        category=chunk.category,
    )


async def index_law_chunks(
    store: VectorStore,
    embedder: EmbeddingProvider,
    chunks: Sequence[LawChunk],
    *,
    batch_size: int = 32,
) -> int:
    """Записать пассажи кодекса в коллекцию норм.

    Возвращает число записанных пассажей. Индексация идемпотентна:
    chunk_id детерминирован, повторный запуск обновляет те же точки.
    """
    written = 0
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        vectors = await embedder.embed([chunk.text for chunk in batch])
        if not vectors:
            logger.warning("Эмбеддинги недоступны: индексация норм остановлена")
            break
        embeddings = [
            _to_embedding(chunk, vector) for chunk, vector in zip(batch, vectors, strict=True)
        ]
        written += store.upsert(CollectionName.LAWS.value, embeddings)
    return written


async def search_laws(
    store: VectorStore,
    embedder: EmbeddingProvider,
    query: str,
    *,
    top_k: int = 5,
    filters: SearchFilters | None = None,
    rerank: bool = False,
) -> list[SearchResult]:
    """Найти ближайшие статьи кодекса по тексту запроса.

    `filters` обязателен для редакции нормы: статья в другой редакции
    даёт неверный ответ, даже если её текст очень похож.
    """
    if not query.strip():
        return []
    vectors = await embedder.embed([query])
    if not vectors:
        return []
    effective_limit = top_k
    cfg = get_settings() if rerank else None
    if cfg is not None and cfg.rerank_enabled:
        # Первый каскад должен дать больше кандидатов, чем итоговый top_k,
        # иначе второму каскаду нечего переранжировать.
        effective_limit = max(top_k, cfg.rerank_candidates)

    found = store.search(
        CollectionName.LAWS.value, vectors[0], limit=effective_limit, filters=filters
    )
    if cfg is not None and cfg.rerank_enabled:
        from app.rerank.provider import build_rerank_provider
        from app.rerank.service import rerank_results

        provider = build_rerank_provider(cfg)
        if provider is not None:
            found = await rerank_results(
                query, found, provider, candidates=cfg.rerank_candidates
            )
    return found[:top_k]


async def hybrid_law_search(
    query: str,
    *,
    top_k: int = 5,
    filters: SearchFilters | None = None,
    settings: Settings | None = None,
) -> list[SearchResult]:
    """Гибридный поиск норм: плотные векторы + BM25 + RRF.

    Через общий `Retriever`, чтобы генерация и оценка качества пользовались
    одним и тем же конвейером. Если индекс недоступен, возвращается пустота
    — вызывающий всё равно добавит детерминированный контекст из материалов.
    """
    if not (query or "").strip():
        return []
    cfg = settings or get_settings()
    try:
        retriever = get_retriever(cfg)
        found = await retriever.search(
            query,
            collection=CollectionName.LAWS.value,
            limit=top_k,
            filters=filters,
        )
        return list(found.results)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Гибридный поиск норм не удался: %s: %s", type(exc).__name__, exc
        )
        return []


def cite(result: SearchResult) -> str:
    """Точная ссылка на норму: «ГК РФ, Статья 395. …»."""
    embedding = result.embedding
    if embedding.filename:
        return f"{embedding.document_id}, {embedding.filename}"
    return embedding.document_id


_LAW_CITE_RE = re.compile(
    r"(?:ст\.|стат(?:ья|ьи|ье|ью|ьёй|ей|ьей|ьями|ьях|ьям|ьё|и)\.?)\s*"
    r"(?P<article>\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_LAW_CODE_CITE_RE = re.compile(
    r"\b(ГПК|АПК|ГК|ЖК|НК|СК|ТК|УК|УПК|БК|ЗК|КАС|КоАП)\b(?:\s*РФ)?", re.IGNORECASE
)


def _resolve_law_provenance(
    code: str,
    article: str,
    *,
    settings: Settings,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Resolve provision/edition status from local legal snapshot/registry (best-effort, honest)."""
    try:
        from app.services.legal_sources import EditionResolver, LocalLegalAdapter
        from app.verification.legal_audit import _normalize_code

        code_n = _normalize_code(code)
        resolver = EditionResolver(LocalLegalAdapter(settings.laws_dir))
        resolution = resolver.resolve_sync(code_n, article, as_of=as_of)
        info: dict[str, Any] = {
            "code": code_n,
            "article": article,
            "as_of": as_of.isoformat() if as_of is not None else None,
            "status": resolution.status,
            "history_available": resolution.history_available,
            "limitations": list(resolution.limitations),
        }
        if resolution.provision:
            p = resolution.provision
            info.update(
                {
                    "source_name": p.source_name,
                    "source_status": p.source_status,
                    "consolidation_status": p.consolidation_status,
                    "effective_from": p.effective_from.isoformat() if p.effective_from else None,
                    "effective_to": p.effective_to.isoformat() if p.effective_to else None,
                    "snapshot_id": (p.metadata or {}).get("snapshot_id"),
                    "manifest_hash": (p.metadata or {}).get("manifest_hash"),
                    "title": p.title or "",
                }
            )
        # If caller provided as_of, unresolved edition must not be presented as applicable.
        if as_of is not None and resolution.status != "resolved":
            info["requires_specialist_review"] = True
            info["review_reason"] = "norm_edition_not_confirmed_for_event_date"
        else:
            info["requires_specialist_review"] = False
        return info
    except Exception:
        info = {
            "code": code,
            "article": article,
            "as_of": as_of.isoformat() if as_of is not None else None,
            "status": "insufficient_context",
            "limitations": ["resolver_error"],
        }
        if as_of is not None:
            info["requires_specialist_review"] = True
            info["review_reason"] = "norm_edition_not_confirmed_for_event_date"
        else:
            info["requires_specialist_review"] = False
        return info

def _format_provenance_tag(info: dict[str, Any]) -> str:
    source_status = str(info.get("source_status") or "")
    consolidation_status = str(info.get("consolidation_status") or "")
    edition_verified = (
        info.get("status") == "resolved"
        and is_official_source_status(source_status)
        and is_verified_consolidation_status(consolidation_status)
    )
    parts = [
        f"status={info.get('status', 'insufficient_context')}",
        f"edition_verified={'true' if edition_verified else 'false'}",
    ]
    as_of = info.get("as_of")
    if as_of:
        parts.append(f"as_of={as_of}")
    if info.get("requires_specialist_review") is True:
        parts.append("requires_specialist_review=true")
    reason = info.get("review_reason")
    if reason:
        parts.append(f"review_reason={reason}")
    for k in (
        "source_name",
        "source_status",
        "consolidation_status",
        "snapshot_id",
        "manifest_hash",
        "effective_from",
        "effective_to",
    ):
        v = info.get(k)
        if v:
            parts.append(f"{k}={v}")
    lim = info.get("limitations") or []
    if lim:
        parts.append("limitations=" + ",".join(str(x) for x in lim[:4]))
    return "[legal_provenance: " + "; ".join(parts) + "]"

def _legal_provenance_note(
    block: str, *, settings: Settings, as_of: date | None = None
) -> str:
    """Best-effort provenance/edition status for RAG law context.

    Used behind legal flags; honest, not 'verified'.
    """
    if not getattr(settings, "legal_verification_enabled", False):
        if as_of is None:
            return block
        # as_of was requested but legal verification is off: cannot confirm edition.
        return (
            block
            + "\n[legal_provenance: status=edition_unverified; edition_verified=false; "
            + f"as_of={as_of.isoformat()}; requires_specialist_review=true; "
            + "review_reason=norm_edition_not_confirmed_for_event_date; "
            + "limitations=legal_verification_disabled]"
        )
    header = (block.split("\n", 1)[0] or "").strip()
    m_art = _LAW_CITE_RE.search(header) or _LAW_CITE_RE.search(block[:240])
    m_code = _LAW_CODE_CITE_RE.search(header) or _LAW_CODE_CITE_RE.search(block[:240])
    if not m_art or not m_code:
        if as_of is None:
            return (
                block
                + "\n[legal_provenance: status=insufficient_context; "
                "edition_unverified; source=rag_context]"
            )
        return (
            block
            + "\n[legal_provenance: status=insufficient_context; edition_verified=false; "
            + f"as_of={as_of.isoformat()}; requires_specialist_review=true; "
            + "review_reason=norm_edition_not_confirmed_for_event_date; source=rag_context]"
        )
    info = _resolve_law_provenance(
        m_code.group(1), m_art.group("article"), settings=settings, as_of=as_of
    )
    return block + "\n" + _format_provenance_tag(info)

def format_law_context(results: Sequence[SearchResult], *, max_chars: int = 1500) -> list[str]:
    """Собрать блок норм для подсказки модели в пределах бюджета.

    Текст нормы важнее количества: пять обрывков без определения хуже,
    чем две статьи целиком.
    """
    blocks: list[str] = []
    used = 0
    seen: set[str] = set()

    for result in results:
        text = (result.embedding.text or "").strip()
        if not text:
            continue
        header = cite(result)
        if header in seen:
            continue
        seen.add(header)
        block = f"{header}:\n{text}"
        if blocks and used + len(block) > max_chars:
            break
        blocks.append(block)
        used += len(block)
    return blocks


def _code_after(text: str, start: int) -> str:
    tail = text[start : start + 90]
    cut = re.search(r"[.;]\s", tail)
    if cut:
        tail = tail[: cut.start()]
    for pattern, code in _CODE_PATTERNS:
        if pattern.search(tail):
            return code
    abbr = _CODE_ABBR_RE.search(tail)
    if abbr:
        return f"{abbr.group(1).upper()} РФ"
    return ""


def _article_numbers(raw: str) -> list[str]:
    match = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", raw.strip())
    if match:
        start, end = int(match.group(1)), int(match.group(2))
        if 0 <= end - start <= 30:
            return [str(number) for number in range(start, end + 1)]
    number = re.sub(r"\s+", "", raw)
    return [number] if number else []


def extract_material_laws(text: str) -> list[str]:
    """Уникальные ссылки на нормы из материалов, в каноническом виде."""
    laws: list[str] = []
    seen: set[str] = set()
    for match in _LAW_HEAD_RE.finditer(text or ""):
        code = _code_after(text, match.end())
        if not code:
            continue
        for raw in re.split(r"\s*(?:,|и)\s*", match.group(1)):
            for number in _article_numbers(raw):
                key = f"{number} {code}".upper()
                if key in seen:
                    continue
                seen.add(key)
                laws.append(f"ст. {number} {code}")
    return laws


def materials_law_context(
    pack: Any,
    *,
    max_chars: int = 1500,
    settings: Settings | None = None,
    as_of: date | None = None,
) -> list[str]:
    """Deterministic law context from materials with optional local provenance.

    Uses cited norms found in materials (no vector RAG dependency). When legal
    verification is enabled, resolves each norm via the local legal corpus or
    snapshot registry and appends honest provenance/edition status. It never
    claims 'verified' without evidence or history.
    """
    cfg = settings or get_settings()
    texts: list[str] = []
    documents = getattr(pack, "documents", None) or {}
    if isinstance(documents, dict):
        texts.extend(str(v) for v in documents.values())
    else:
        with suppress(Exception):
            texts.extend(str(v) for _, v in documents)
    for item in getattr(pack, "items", []) or []:
        t = getattr(item, "text", "")
        if t:
            texts.append(str(t))
    joined = "\n".join(texts)
    laws = extract_material_laws(joined)
    if not laws:
        return []

    header = (
        "Нормы, упомянутые в материалах дела "
        "(локальный корпус/снимок, без верификации редакции по умолчанию):"
    )
    lines = [header]
    used = len(header) + 1
    enrich = bool(getattr(cfg, "legal_verification_enabled", False))
    for law in laws:
        line = f"- {law}"
        if enrich:
            m_art = _LAW_CITE_RE.search(law)
            m_code = _LAW_CODE_CITE_RE.search(law)
            if m_art and m_code:
                info = _resolve_law_provenance(
                    m_code.group(1), m_art.group("article"), settings=cfg, as_of=as_of
                )
                title = (info.get("title") or "").strip()
                if title:
                    line += f" — {title}"
                line += " " + _format_provenance_tag(info)
            else:
                line += " [legal_provenance: status=insufficient_context; edition_unverified"
                if as_of is not None:
                    line += (
                        f"; as_of={as_of.isoformat()}; requires_specialist_review=true; "
                        "review_reason=norm_edition_not_confirmed_for_event_date"
                    )
                line += "]"
        elif as_of is not None:
            # No resolver enrichment, but caller asked for as_of: cannot confirm edition.
            line += (
                " [legal_provenance: status=edition_unverified; edition_verified=false; "
                f"as_of={as_of.isoformat()}; requires_specialist_review=true; "
                "review_reason=norm_edition_not_confirmed_for_event_date; "
                "limitations=legal_verification_disabled]"
            )
        if used + len(line) + 1 > max_chars and len(lines) > 1:
            break
        lines.append(line)
        used += len(line) + 1
    return ["\n".join(lines)]


async def law_context_for_case(
    query: str,
    settings: Settings | None = None,
    *,
    filters: SearchFilters | None = None,
    as_of: date | None = None,
) -> list[str]:
    """Law context for a case with vector RAG and a local provenance fallback.

    Local-first and honest: when legal verification is enabled, blocks include
    provenance/edition status from the local legal corpus or snapshot registry;
    unresolved and unknown states are explicit. When ``as_of`` is provided and the
    edition cannot be resolved for that date, provenance marks the block as
    requiring specialist review (without dropping the context block).
    """
    return await retrieve_law_context(query, settings, filters=filters, as_of=as_of)


async def retrieve_law_context(
    query: str,
    settings: Settings | None = None,
    *,
    filters: SearchFilters | None = None,
    as_of: date | None = None,
) -> list[str]:
    """Public RAG API: retrieve law context blocks with optional as-of edition resolution.

    Default (``as_of=None``) preserves previous behavior: provenance is best-effort and
    edition may be reported as unverified; there is no fallback to a "current" edition.
    When ``as_of`` is provided, provenance is resolved for that date and unresolved/
    non-resolved statuses are marked as requiring specialist review.
    """
    cfg = settings or get_settings()
    if not (query or "").strip():
        return []

    blocks: list[str] = []
    # 1) Vector RAG over indexed law chunks (if enabled)
    if cfg.rag_laws_enabled:
        try:
            # Гибридный поиск (dense + BM25 + RRF): ловит и номер статьи (BM25),
            # и смысловой запрос (dense). Если гибрид недоступен/пуст, ниже
            # деградируем до прямого dense-поиска — это сохраняет совместимость.
            results = await hybrid_law_search(
                query[:2000], top_k=cfg.rag_laws_top_k, filters=filters, settings=cfg
            )
            if not results:
                store = get_store(cfg)
                embedder = build_embedding_provider(cfg)
                results = await search_laws(
                    store, embedder, query[:2000], top_k=cfg.rag_laws_top_k,
                    filters=filters, rerank=True,
                )
            blocks = format_law_context(results, max_chars=cfg.rag_laws_context_chars)
            if not blocks:
                logger.info(
                    "RAG норм: результатов нет (collection=%s, top_k=%s, filters=%s)",
                    CollectionName.LAWS.value,
                    cfg.rag_laws_top_k,
                    bool(filters),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Поиск норм по корпусу не удался: %s: %s", type(exc).__name__, exc
            )
            blocks = []

    # 1.5) В корпусе может быть только актуальная редакция. Тогда фильтр
    # по дате дела изымает все нормы. Вернуть текст с явной пометкой
    # честнее, чем выдавать редакцию 2026 года как действовавшую в 2025-м.
    if (
        not blocks
        and filters is not None
        and filters.effective_on is not None
        and cfg.rag_laws_enabled
    ):
        try:
            unfiltered = await hybrid_law_search(
                query[:2000],
                top_k=cfg.rag_laws_top_k,
                filters=None,
                settings=cfg,
            )
            if not unfiltered:
                store = get_store(cfg)
                embedder = build_embedding_provider(cfg)
                unfiltered = await search_laws(
                    store, embedder, query[:2000], top_k=cfg.rag_laws_top_k,
                    filters=None, rerank=True,
                )
            blocks = [
                block
                + "\n[Редакция не подтверждена на дату обращения — требуется проверка специалистом]"
                for block in format_law_context(
                    unfiltered, max_chars=cfg.rag_laws_context_chars
                )
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Запасной поиск норм (без фильтра даты) не удался: %s: %s",
                type(exc).__name__,
                exc,
            )
            blocks = []

    # 2) Дополняем пустой RAG данными локального snapshot/реестра,
    # если включена юридическая проверка.
    if (not blocks) and getattr(cfg, "legal_verification_enabled", False):
        try:
            from app.services.legal_sources import LocalLegalAdapter

            adapter = LocalLegalAdapter(cfg.laws_dir)
            hits = adapter.search_provisions_sync(
                query[:300], limit=max(3, int(getattr(cfg, "rag_laws_top_k", 5) or 5))
            )
            snap_blocks: list[str] = []
            used = 0
            max_chars = cfg.rag_laws_context_chars
            for hit in hits:
                header = f"{hit.code}, Статья {hit.article}"
                if hit.title:
                    header += f". {hit.title}"
                body = (hit.text or "").strip()
                if body:
                    block = f"{header}:\n{body}"
                else:
                    block = (
                        f"{header}:\n[текст нормы отсутствует в локальном корпусе-снимке; "
                        "доступны только метаданные]"
                    )
                info = _resolve_law_provenance(hit.code, hit.article, settings=cfg, as_of=as_of)
                block += "\n" + _format_provenance_tag(info)
                if snap_blocks and used + len(block) > max_chars:
                    break
                snap_blocks.append(block)
                used += len(block)
            if snap_blocks:
                blocks = snap_blocks
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Контекст из локального snapshot-корпуса недоступен: %s",
                type(exc).__name__,
            )

    # 3) Provenance/edition enrichment for vector blocks when enabled, or when as_of
    # was requested (we must not present an unverified edition as applicable).
    if blocks and (getattr(cfg, "legal_verification_enabled", False) or as_of is not None):
        # avoid double-tagging if already annotated
        enriched = []
        for b in blocks:
            if "[legal_provenance:" in b:
                enriched.append(b)
            else:
                enriched.append(_legal_provenance_note(b, settings=cfg, as_of=as_of))
        blocks = enriched

    return blocks
