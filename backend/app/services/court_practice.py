"""Court-practice retrieval over the local knowledge-base corpus (plenum rulings, reviews).

Deterministic, local-only (BM25 over paragraphs) with a lightweight Russian stemmer and
a small synonym/abbreviation map. Output is secondary context with provenance, NOT
verified law. Use as a signal/context for verification/drafting.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]  # D:\courtdraft-ai
DOCS_PATH = ROOT / "backend" / "data" / "laws" / "kb-documents" / "documents.jsonl"

_TOKEN_RE = re.compile(r"[a-zа-я0-9]+", re.IGNORECASE)
_STOP = {
    "и",
    "в",
    "во",
    "на",
    "с",
    "по",
    "из",
    "к",
    "от",
    "для",
    "не",
    "что",
    "как",
    "о",
    "но",
    "за",
    "то",
    "же",
    "бы",
    "при",
    "до",
    "об",
    "со",
    "а",
    "у",
    "чем",
    "это",
    "или",
    "the",
    "of",
    "and",
    "to",
    "in",
    "is",
}

# --- lightweight Russian stemmer (suffix stripping) ---
_ENDINGS = tuple(
    sorted(
        (
            "иями",
            "ями",
            "ами",
            "ией",
            "иям",
            "ием",
            "иях",
            "ах",
            "ях",
            "ов",
            "ев",
            "ей",
            "ой",
            "ий",
            "ый",
            "ая",
            "ое",
            "ые",
            "ыми",
            "ими",
            "ого",
            "его",
            "ому",
            "ему",
            "ую",
            "юю",
            "а",
            "я",
            "о",
            "е",
            "у",
            "ю",
            "ы",
            "и",
            "ь",
            "й",
            "ся",
            "сь",
            "ть",
            "ти",
            "л",
            "ла",
            "ло",
            "ли",
            "ем",
            "ом",
            "ам",
            "ям",
            "ать",
            "ять",
            "ить",
            "еть",
            "ение",
            "ения",
            "ению",
            "ении",
            "ений",
            "ание",
            "ания",
            "анию",
            "ании",
            "аний",
            "ость",
            "ости",
            "остью",
        ),
        key=len,
        reverse=True,
    )
)


def _stem_ru(w: str) -> str:
    w = (w or "").lower().replace("ё", "е")
    for end in _ENDINGS:
        if len(w) - len(end) >= 4 and w.endswith(end):
            return w[: -len(end)]
    return w


# --- small synonym/abbreviation groups (stems) ---
_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"неустойк", "пен", "штраф"}),
    frozenset({"пошлин", "госпошлин"}),
    frozenset({"банкротств", "несостоятельн"}),
    frozenset({"займ", "заем", "кредит"}),
    frozenset({"процент", "процентн"}),
    frozenset({"потребител"}),
    frozenset({"убытк"}),
    frozenset({"моральн"}),
    frozenset({"поручител"}),
    frozenset({"расписк"}),
    frozenset({"солидарн"}),
    frozenset({"судебн"}),
)


def _expand(stem: str) -> set[str]:
    out = {stem}
    for group in _SYNONYM_GROUPS:
        for member in group:
            if stem.startswith(member) or member.startswith(stem):
                out |= set(group)
                break
    return out


def _tokens(s: str) -> list[str]:
    return [
        _stem_ru(w) for w in _TOKEN_RE.findall((s or "").lower()) if len(w) > 2 and w not in _STOP
    ]


_INDEX: dict[str, Any] | None = None


def _paragraphs(text: str, *, min_len: int = 80, max_len: int = 1800) -> list[str]:
    paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text or "")]
    return [p[:max_len] for p in paras if len(p) >= min_len]


def _load_index() -> dict[str, Any]:
    global _INDEX
    if _INDEX is not None:
        return _INDEX
    docs = []
    with open(DOCS_PATH, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                docs.append(json.loads(line))
    paras: list[dict[str, Any]] = []
    df: Counter[str] = Counter()
    for d in docs:
        for p in _paragraphs(d.get("text", "")):
            toks = _tokens(p)
            if not toks:
                continue
            paras.append(
                {
                    "doc_id": d.get("doc_id"),
                    "doc_type": d.get("doc_type"),
                    "title": d.get("title"),
                    "sha256": d.get("sha256"),
                    "mtime": d.get("mtime"),
                    "text": p,
                    "tf": Counter(toks),
                    "dl": len(toks),
                }
            )
            for w in set(toks):
                df[w] += 1
    n = len(paras)
    avgdl = (sum(p["dl"] for p in paras) / n) if n else 0.0
    idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}
    _INDEX = {"paras": paras, "idf": idf, "avgdl": avgdl, "n": n, "docs": docs}
    return _INDEX


def _bm25(
    p: dict[str, Any],
    q: set[str],
    idf: dict[str, float],
    avgdl: float,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    s = 0.0
    dl = p["dl"] or 1
    for w in q:
        f = p["tf"].get(w)
        if not f:
            continue
        s += idf.get(w, 0.0) * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / (avgdl or 1)))
    return s


def search_court_practice(
    query: str,
    *,
    doc_types: list[str] | None = None,
    top_k: int = 5,
    max_chars: int = 900,
) -> list[dict[str, Any]]:
    """Return top court-practice passages for a query (secondary context, with provenance)."""
    stems = _tokens(query)
    if not stems:
        return []
    qset: set[str] = set()
    for s in stems:
        qset |= _expand(s)
    idx = _load_index()
    allowed = set(doc_types) if doc_types else None
    scored = []
    for p in idx["paras"]:
        if allowed and p["doc_type"] not in allowed:
            continue
        sc = _bm25(p, qset, idx["idf"], idx["avgdl"])
        if sc > 0:
            scored.append((sc, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for sc, p in scored[:top_k]:
        out.append(
            {
                "doc_id": p["doc_id"],
                "doc_type": p["doc_type"],
                "title": p["title"],
                "sha256": p["sha256"],
                "score": round(float(sc), 4),
                "passage": p["text"][:max_chars],
                "source_status": "secondary_dataset",
                "note": "court-practice context; not verified law",
            }
        )
    return out


def court_practice_context(
    text: str, *, top_k: int = 3, doc_types: list[str] | None = None
) -> list[dict[str, Any]]:
    return search_court_practice(text, doc_types=doc_types, top_k=top_k, max_chars=700)


def corpus_stats() -> dict[str, Any]:
    idx = _load_index()
    return {
        "documents": len(idx["docs"]),
        "paragraphs": idx["n"],
        "by_type": dict(Counter(d.get("doc_type") for d in idx["docs"])),
    }
