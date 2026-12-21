from __future__ import annotations

import logging
import re
from typing import Any

from app.rag.retrieval import BM25Index, Document
from app.rag.store import CollectionName, SearchFilters

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]{3,}")

_SECTION_FACT_TYPES = {
    "operative": {
        "claim",
        "amount",
        "payment",
        "penalty",
        "court_fee",
        "costs",
        "obligation",
        "duty",
        "decision",
        "relief",
        "procedure",
    },
    "motivating": {
        "claim",
        "amount",
        "payment",
        "obligation",
        "breach",
        "contract",
        "fact",
        "event",
        "dispute",
        "evidence",
        "law",
    },
    "established": {
        "fact",
        "event",
        "payment",
        "contract",
        "obligation",
        "breach",
        "claim",
        "amount",
        "evidence",
    },
    "descriptive": {"fact", "event", "contract", "party", "claim", "procedural"},
    "introductory": {"party", "court", "case", "procedural"},
    "objections": {"objection", "defense", "argument", "fact", "claim"},
}

_SECTION_AMOUNT_TYPES = {
    "operative": None,
    "motivating": None,
    "established": {"principal", "debt", "payment", "penalty", "fee", "total", "claim"},
    "descriptive": {"principal", "debt", "payment", "penalty", "fee", "total", "claim"},
}


def _tokens(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text or "") if len(w) > 2}


def _span_text(sp: dict[str, Any]) -> str:
    parts = [
        str(sp.get("quote") or ""),
        str(sp.get("source_document") or ""),
        str(sp.get("source") or ""),
    ]
    return " ".join(p for p in parts if p).strip()


def _fact_text(f: dict[str, Any]) -> str:
    val = f.get("normalized_value")
    if isinstance(val, dict):
        v = " ".join(f"{k}:{v2}" for k, v2 in list(val.items())[:8])
    else:
        v = str(val or "")
    return " ".join(
        [str(f.get("fact_type") or ""), str(f.get("source") or ""), str(f.get("status") or ""), v]
    ).strip()


def build_section_query(section_key: str, section: dict[str, Any] | None, pack: Any) -> str:
    section = section or {}
    parts = [
        str(section.get("name") or section_key),
        str(section.get("purpose") or ""),
        str(section.get("prompt_hint") or ""),
    ]
    # include hints from relevant evidence items (bounded)
    try:
        cats = set(section.get("evidence_categories") or [])
        for it in getattr(pack, "items", []) or []:
            cat = getattr(it, "category", "") or ""
            if cats and cat not in cats:
                continue
            txt = (getattr(it, "text", "") or "").strip()
            if txt:
                parts.append(txt[:220])
            if len(parts) > 18:
                break
    except Exception:
        logger.debug("Не удалось собрать текстовый fallback", exc_info=True)
    return " ".join(p for p in parts if p)[:4000]


def _bm25_retrieve_ids(
    query: str, docs: list[tuple[str, str]], *, limit: int
) -> list[tuple[str, float]]:
    if not query or not docs:
        return []
    idx = BM25Index()
    for doc_id, text in docs:
        idx.add(Document(chunk_id=doc_id, text=text or ""))
    results = idx.search(query, limit=limit)
    return [(r.chunk_id, float(r.score)) for r in results]


async def _dense_retrieve_span_ids(
    query: str, case_id: str | None, *, limit: int = 20
) -> list[tuple[str, float]]:
    if not query or not case_id:
        return []
    try:
        from app.config import get_settings
        from app.embeddings import get_embedding_provider
        from app.rag.store import VectorStore

        provider = get_embedding_provider()
        # Неисправный provider пропускаем.
        if (
            getattr(provider, "status", None) is not None
            and str(provider.status.value) == "unavailable"
        ):
            return []
        settings = get_settings()
        store = VectorStore.from_settings(settings)
        vectors = await provider.embed([query])
        if not vectors:
            return []
        filters = SearchFilters(case_id=str(case_id))
        try:
            hits = store.search(CollectionName.DOCUMENTS, vectors[0], limit=limit, filters=filters)
        except Exception:
            hits = []
        out = []
        for h in hits:
            cid = h.chunk_id or ""
            if cid:
                out.append((cid, float(h.score or 0.0)))
        return out
    except Exception:
        return []


def _fuse_id_lists(
    lists: list[list[tuple[str, float]]], *, k: int = 60, limit: int = 30
) -> list[str]:
    # convert to SearchResult-like minimal objects for RRF reuse? easier implement small RRF
    scores: dict[str, float] = {}
    seen: set[str] = set()
    for lst in lists:
        for rank, (cid, _) in enumerate(lst):
            if not cid:
                continue
            seen.add(cid)
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank + 1)
    ordered = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    return [cid for cid, _ in ordered[:limit]]


def _select_amounts(
    section_key: str, amounts: list[dict[str, Any]], selected_span_ids: set[str], *, limit: int
) -> list[dict[str, Any]]:
    want_amt = _SECTION_AMOUNT_TYPES.get(section_key)
    scored = []
    for a in amounts:
        at = (a.get("amount_type") or "").lower()
        score = 0
        if want_amt is None or any(t in at for t in (want_amt or set())) or "total" in at:
            score += 2
        if a.get("conflict"):
            score += 3
        if not a.get("has_trace"):
            score += 1
        links = {str(x) for x in (a.get("evidence_span_ids") or [])}
        if links & selected_span_ids:
            score += 2
        scored.append((score, a))
    scored.sort(key=lambda x: x[0], reverse=True)
    if section_key in {"operative", "motivating", "established", "descriptive"}:
        return [a for s, a in scored if s >= 0][:limit]
    return []


def _select_facts(
    section_key: str,
    facts: list[dict[str, Any]],
    selected_span_ids: set[str],
    ranked_fact_ids: list[str],
    *,
    limit: int,
) -> list[dict[str, Any]]:
    want_types = _SECTION_FACT_TYPES.get(section_key)
    rank_pos = {fid: i for i, fid in enumerate(ranked_fact_ids)}
    scored = []
    for f in facts:
        fid = str(f.get("fact_id") or "")
        ft = (f.get("fact_type") or "").lower()
        type_ok = (
            (want_types is None)
            or (ft in want_types)
            or any(t in ft for t in (want_types or set()))
        )
        links = {str(x) for x in (f.get("evidence_span_ids") or [])}
        link_bonus = 2 if (links & selected_span_ids) else 0
        bm25_bonus = max(0, 3 - rank_pos.get(fid, 99) * 0.2) if fid in rank_pos else 0
        score = (2 if type_ok else 0) + link_bonus + bm25_bonus
        scored.append((score, f))
    scored.sort(key=lambda x: x[0], reverse=True)
    selected = [f for s, f in scored if s > 0][:limit]
    if not selected:
        selected = [f for _, f in scored[: min(limit, 5)]]
    return selected


async def retrieve_section_trace_async(
    section_key: str,
    pack: Any,
    trace_context: dict[str, Any] | None,
    *,
    section: dict[str, Any] | None = None,
    span_limit: int = 12,
    fact_limit: int = 10,
    amount_limit: int = 12,
    use_dense: bool = True,
) -> dict[str, Any]:
    """Гибридный поиск по span/fact с BM25 и локальными embeddings."""
    tc = trace_context if isinstance(trace_context, dict) else {}
    spans = list(tc.get("evidence_spans") or [])
    facts = list(tc.get("facts") or [])
    amounts = list((tc.get("amount_ledger") or {}).get("items") or [])

    query = build_section_query(section_key, section, pack)
    # BM25 over all spans and facts
    span_docs = []
    span_by_key: dict[str, dict[str, Any]] = {}
    for sp in spans:
        key = str(sp.get("span_id") or sp.get("evidence_span_id") or "")
        if not key:
            continue
        span_by_key[key] = sp
        # also map chunk_id-like keys for dense alignment
        chunk_key = str(sp.get("chunk_id") or "")
        if chunk_key:
            span_by_key.setdefault(chunk_key, sp)
        span_docs.append((key, _span_text(sp)))
    fact_docs = []
    fact_by_id: dict[str, dict[str, Any]] = {}
    for f in facts:
        fid = str(f.get("fact_id") or "")
        if not fid:
            continue
        fact_by_id[fid] = f
        fact_docs.append((fid, _fact_text(f)))

    bm25_spans = (
        _bm25_retrieve_ids(query, span_docs, limit=max(span_limit * 3, 30)) if span_docs else []
    )
    bm25_facts = (
        _bm25_retrieve_ids(query, fact_docs, limit=max(fact_limit * 3, 20)) if fact_docs else []
    )

    dense_spans: list[tuple[str, float]] = []
    dense_method = "unavailable"
    if use_dense and query:
        case_id = str(
            (tc.get("provenance") or {}).get("case_id") or getattr(pack, "case_id", "") or ""
        )
        dense_spans = await _dense_retrieve_span_ids(
            query, case_id or None, limit=max(span_limit * 3, 30)
        )
        dense_method = "local_embeddings" if dense_spans else "unavailable"

    span_rank_lists = [bm25_spans]
    if dense_spans:
        span_rank_lists.append(dense_spans)
    fused_span_ids = (
        _fuse_id_lists(span_rank_lists, limit=max(span_limit * 2, span_limit)) if span_docs else []
    )

    # resolve selected spans (dense may return chunk ids)
    selected_spans: list[dict[str, Any]] = []
    seen_span_keys = set()
    for cid in fused_span_ids:
        sp = span_by_key.get(cid)
        if not sp:
            # try matching by evidence_span_id suffix or chunk mapping absent
            continue
        sk = str(sp.get("span_id") or sp.get("evidence_span_id") or cid)
        if sk in seen_span_keys:
            continue
        seen_span_keys.add(sk)
        selected_spans.append(sp)
        if len(selected_spans) >= span_limit:
            break
    if not selected_spans and spans:
        # fallback: BM25-only direct top, else first spans
        for cid, _ in bm25_spans[:span_limit]:
            sp = span_by_key.get(cid)
            if sp and (str(sp.get("span_id") or sp.get("evidence_span_id")) not in seen_span_keys):
                seen_span_keys.add(str(sp.get("span_id") or sp.get("evidence_span_id")))
                selected_spans.append(sp)
        if not selected_spans:
            selected_spans = spans[:span_limit]

    selected_span_ids = {
        str(sp.get("span_id") or sp.get("evidence_span_id"))
        for sp in selected_spans
        if sp.get("span_id") or sp.get("evidence_span_id")
    }
    ranked_fact_ids = [fid for fid, _ in bm25_facts]
    selected_facts = _select_facts(
        section_key, facts, selected_span_ids, ranked_fact_ids, limit=fact_limit
    )
    selected_amounts = _select_amounts(section_key, amounts, selected_span_ids, limit=amount_limit)

    method = "hybrid_bm25_embeddings_rrf" if dense_spans else "bm25_all_spans_facts"
    return {
        "section_key": section_key,
        "query": query[:500],
        "evidence_spans": selected_spans,
        "facts": selected_facts,
        "amount_items": selected_amounts,
        "retrieval": {
            "method": method,
            "bm25": {"span_hits": len(bm25_spans), "fact_hits": len(bm25_facts)},
            "dense": {"method": dense_method, "span_hits": len(dense_spans)},
            "span_candidates": len(spans),
            "fact_candidates": len(facts),
            "amount_candidates": len(amounts),
        },
    }


def retrieve_section_trace(
    section_key: str,
    pack: Any,
    trace_context: dict[str, Any] | None,
    *,
    section: dict[str, Any] | None = None,
    span_limit: int = 12,
    fact_limit: int = 10,
    amount_limit: int = 12,
) -> dict[str, Any]:
    """Sync wrapper: BM25 over all spans/facts (no async embedding I/O)."""
    # BM25-only sync implementation (always local, over all candidates)
    tc = trace_context if isinstance(trace_context, dict) else {}
    spans = list(tc.get("evidence_spans") or [])
    facts = list(tc.get("facts") or [])
    amounts = list((tc.get("amount_ledger") or {}).get("items") or [])
    query = build_section_query(section_key, section, pack)

    span_docs = []
    span_by_key = {}
    for sp in spans:
        key = str(sp.get("span_id") or sp.get("evidence_span_id") or "")
        if not key:
            continue
        span_by_key[key] = sp
        span_docs.append((key, _span_text(sp)))
    fact_docs = []
    fact_by_id = {}
    for f in facts:
        fid = str(f.get("fact_id") or "")
        if not fid:
            continue
        fact_by_id[fid] = f
        fact_docs.append((fid, _fact_text(f)))

    bm25_spans = (
        _bm25_retrieve_ids(query, span_docs, limit=max(span_limit * 3, 30)) if span_docs else []
    )
    bm25_facts = (
        _bm25_retrieve_ids(query, fact_docs, limit=max(fact_limit * 3, 20)) if fact_docs else []
    )

    selected_spans = []
    seen = set()
    for cid, _ in bm25_spans:
        sp = span_by_key.get(cid)
        if not sp:
            continue
        sk = str(sp.get("span_id") or sp.get("evidence_span_id"))
        if sk in seen:
            continue
        seen.add(sk)
        selected_spans.append(sp)
        if len(selected_spans) >= span_limit:
            break
    if not selected_spans and spans:
        selected_spans = spans[:span_limit]

    selected_span_ids = {
        str(sp.get("span_id") or sp.get("evidence_span_id"))
        for sp in selected_spans
        if sp.get("span_id") or sp.get("evidence_span_id")
    }
    ranked_fact_ids = [fid for fid, _ in bm25_facts]
    selected_facts = _select_facts(
        section_key, facts, selected_span_ids, ranked_fact_ids, limit=fact_limit
    )
    selected_amounts = _select_amounts(section_key, amounts, selected_span_ids, limit=amount_limit)

    return {
        "section_key": section_key,
        "query": query[:500],
        "evidence_spans": selected_spans,
        "facts": selected_facts,
        "amount_items": selected_amounts,
        "retrieval": {
            "method": "bm25_all_spans_facts",
            "bm25": {"span_hits": len(bm25_spans), "fact_hits": len(bm25_facts)},
            "dense": {"method": "skipped_sync", "span_hits": 0},
            "span_candidates": len(spans),
            "fact_candidates": len(facts),
            "amount_candidates": len(amounts),
        },
    }
