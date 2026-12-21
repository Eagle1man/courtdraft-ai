"""Deterministic norm-citation linter (Phase 1).

Additive, low-cost checks on top of legal_audit:
- per-citation resolution/provenance/procedural gate (via legal_audit)
- optional comparison of norm text quoted/provided in the document vs canonical
  provision text from the local snapshot (normalized exact/fuzzy diff)
- explicit, honest statuses; semantic applicability is NOT auto-confirmed
  (candidate_match/needs_review only).

Outputs are signals with provenance, not verified legal conclusions.
"""

from __future__ import annotations

import difflib
import json
import re
from collections import defaultdict
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.services.legal_sources import EditionResolver, LocalLegalAdapter
from app.verification.legal_audit import (
    CitationVerdict,
    ParsedCitation,
    build_legal_audit_report_sync,
)

# Citation code -> act group (for local savetext snapshot text lookup)
_CODE_TO_GROUP: dict[str, str] = {
    "ГК": "GK",
    "АПК": "APK",
    "ГПК": "GPK",
    "УК": "UK",
    "ТК": "TK",
    "НК": "NK",
    "БК": "BK",
    "ВК": "VK",
    "ГрК": "GRK",
    "ЖК": "ZHK",
    "ЗК": "ZK",
    "КоАП": "KOAP",
    "ЛК": "LK",
    "СК": "SK",
}

_ACT_PREFIX_GROUP: dict[str, str] = {
    "ru:gk_rf": "GK",
    "ru:apk_rf": "APK",
    "ru:gpk_rf": "GPK",
    "ru:uk_rf": "UK",
    "ru:tk_rf": "TK",
    "ru:nk_rf": "NK",
    "ru:bk_rf": "BK",
    "ru:vodny_kodeks": "VK",
    "ru:vozdushny_kodeks": "VK",
    "ru:grk_rf": "GRK",
    "ru:zhk_rf": "ZHK",
    "ru:zk_rf": "ZK",
    "ru:koap_rf": "KOAP",
    "ru:lk_rf": "LK",
    "ru:sk_rf": "SK",
}

_SNAPSHOT_INDEX: dict[tuple[str, str], list[dict[str, Any]]] | None = None


def _load_savetext_file(
    path: Path,
    index: dict[tuple[str, str], list[dict[str, Any]]],
) -> None:
    try:
        with path.open(encoding="utf-8") as snapshot_file:
            for line in snapshot_file:
                try:
                    record = json.loads(line)
                except Exception:
                    # A malformed secondary-source line is skipped without logging its text.
                    record = {}
                act = record.get("act_id") or ""
                grp = None
                for prefix, group in _ACT_PREFIX_GROUP.items():
                    if act.startswith(prefix):
                        grp = group
                        break
                if grp is None:
                    continue
                article = str(record.get("article") or "").strip()
                text = (record.get("text") or "").strip()
                if article and text:
                    index[(grp, article)].append(
                        {
                            "act_id": act,
                            "provision_id": record.get("provision_id"),
                            "text": text,
                            "effective_from": record.get("effective_from"),
                            "effective_to": record.get("effective_to"),
                            "source_url": record.get("source_url"),
                            "source_status": record.get("source_status"),
                            "consolidation_status": record.get("consolidation_status"),
                        }
                    )
    except Exception:
        # The secondary snapshot is optional; an unreadable file must not block audit.
        return


def _savetext_snapshot_index() -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Lazy index of (act_group, article) -> list[variant dicts] from local savetext snapshot.

    Used only as a deterministic local source for canonical text and existence/edition
    signals when the resolver path (JSON registry / DB) is not populated. Text/edition
    info here is secondary/edition_unverified.
    """
    global _SNAPSHOT_INDEX
    if _SNAPSHOT_INDEX is not None:
        return _SNAPSHOT_INDEX
    base = Path(__file__).resolve().parents[3]  # D:\courtdraft-ai
    index: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for pattern in (
        "backend/data/laws/snapshots/gk-apk-pravo-savetext-*/provisions.jsonl",
        "backend/data/laws/snapshots/gpk-uk-pravo-savetext-*/provisions.jsonl",
        "backend/data/laws/snapshots/kb-local-odt-*/provisions.jsonl",
    ):
        candidates = sorted(base.glob(pattern))
        path = candidates[-1] if candidates else None
        if path and path.exists():
            _load_savetext_file(path, index)
    _SNAPSHOT_INDEX = dict(index)
    return _SNAPSHOT_INDEX


def _canonical_from_savetext(code: str, article: str) -> tuple[str, str]:
    """Return (text, source_note) or ("", reason) from the local savetext snapshot."""
    grp = _CODE_TO_GROUP.get((code or "").strip())
    if not grp:
        return "", "unsupported_code_for_snapshot_lookup"
    lst = _savetext_snapshot_index().get((grp, article), [])
    if not lst:
        return "", "not_in_savetext_snapshot"
    distinct: dict[str, list[Any]] = {}
    for v in lst:
        distinct.setdefault(v["text"], []).append(v.get("provision_id"))
    if len(distinct) == 1:
        txt = next(iter(distinct))
        return txt, "savetext_snapshot_fallback"
    return "", "ambiguous_multiple_act_texts"


def snapshot_lookup(
    code: str, article: str, *, verified_chain: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Look up existence/edition/text in the local savetext snapshot (secondary source)."""
    grp = _CODE_TO_GROUP.get((code or "").strip())
    if not grp:
        return {"found": False, "reason": "unsupported_code_for_snapshot_lookup"}
    lst = _savetext_snapshot_index().get((grp, article), [])
    if not lst:
        return {"found": False, "reason": "not_in_savetext_snapshot"}
    texts = []
    for v in lst:
        if v["text"] not in texts:
            texts.append(v["text"])
    eff_from = sorted({v["effective_from"] for v in lst if v.get("effective_from")})
    eff_to = sorted({v["effective_to"] for v in lst if v.get("effective_to")})
    act_ids = sorted({v["act_id"] for v in lst if v.get("act_id")})
    source_statuses = sorted({v["source_status"] for v in lst if v.get("source_status")})
    edition_status = "edition_unverified"
    verified_assessment = None
    if verified_chain and article in verified_chain:
        try:
            from app.services.norm_chain_verifier import assess_chain

            assessment = assess_chain(article, verified_chain[article])
            verified_assessment = assessment.to_dict()
            if assessment.verified:
                edition_status = "verified"
        except Exception:  # noqa: BLE001
            verified_assessment = {"error": "verification_assessment_failed"}
    return {
        "found": True,
        "act_ids": act_ids,
        "provision_ids": [v.get("provision_id") for v in lst if v.get("provision_id")],
        "variants": len(lst),
        "distinct_texts": len(texts),
        "text_available": bool(texts),
        "text": texts[0] if texts else "",
        "effective_from": eff_from,
        "effective_to": eff_to,
        "source_url": lst[0].get("source_url"),
        "source_status": source_statuses,
        "consolidation_status": sorted(
            {v.get("consolidation_status") for v in lst if v.get("consolidation_status")}
        ),
        "edition_status": edition_status,
        "verified_assessment": verified_assessment,
        "notes": [
            "existence/text from local savetext snapshot (secondary); "
            "edition_unverified unless a fully evidenced chain is provided"
        ],
    }


_WS_RE = re.compile(r"\s+")
_ARTICLE_HEAD_RE = re.compile(r"^\s*стать[яи]\s*\d+(?:\.\d+)?\s*[.\-–—:]?\s*", re.IGNORECASE)
_CODE_TAIL_RE = re.compile(
    r"\s*(?:гк|гражданск\w+\s+кодекс\w*|апк|арбитражн\w+\s+процессуальн\w+\s+кодекс\w*|"
    r"гпк|гражданск\w+\s+процессуальн\w+\s+кодекс\w*|нк|налогов\w+\s+кодекс\w*|тк|трудов\w+\s+кодекс\w*|"
    r"коап|кодекс\w*\s+об\s+административн\w+\s+правонаруш\w*)\s*рф\.?\s*$",
    re.IGNORECASE,
)

# Broad code-name patterns for context inference (code not detected next to citation).
_CODE_NAME_INFER: list[tuple[str, str]] = [
    (r"бюджетн\w+\s+кодекс\w*|бк\s+рф", "БК"),
    (r"водн\w+\s+кодекс\w*|воздушн\w+\s+кодекс\w*|вк\s+рф", "ВК"),
    (r"градостроительн\w+\s+кодекс\w*|грк\s+рф", "ГрК"),
    (r"лесн\w+\s+кодекс\w*|лк\s+рф", "ЛК"),
    (r"арбитражн\w+\s+процессуальн\w+\s+кодекс\w*|апк\s+рф", "АПК"),
    (r"гражданск\w+\s+процессуальн\w+\s+кодекс\w*|гпк\s+рф", "ГПК"),
    (r"гражданск\w+\s+кодекс\w*|гк\s+рф", "ГК"),
    (r"налогов\w+\s+кодекс\w*|нк\s+рф", "НК"),
    (r"трудов\w+\s+кодекс\w*|тк\s+рф", "ТК"),
    (r"жилищн\w+\s+кодекс\w*|жк\s+рф", "ЖК"),
    (r"земельн\w+\s+кодекс\w*|зк\s+рф", "ЗК"),
    (r"семейн\w+\s+кодекс\w*|ск\s+рф", "СК"),
    (r"уголовн\w+\s+кодекс\w*|ук\s+рф", "УК"),
    (r"уголовн\w+\s+процессуальн\w+\s+кодекс\w*|упк\s+рф", "УПК"),
    (r"кодекс\w*\s+об\s+административн\w+\s+правонаруш\w*|коап\s+рф", "КоАП"),
]


def _infer_code(text: str, start: int, end: int, *, window: int = 260) -> str:
    """Infer the code for a citation from nearby context when the parser left code empty.

    Deterministic; returns canonical cyrillic code (e.g. 'ГК', 'АПК', 'ГПК') or ''.
    """
    if not text:
        return ""
    left = text[max(0, start - window) : start]
    right = text[end : min(len(text), end + window)]
    for pat, code in _CODE_NAME_INFER:
        if re.search(pat, left, re.IGNORECASE) or re.search(pat, right, re.IGNORECASE):
            return code
    return ""


def _infer_jurisdiction(text: str) -> str | None:
    """Heuristic jurisdiction inference for the procedural gate.

    Returns 'arbitration', 'civil', or None (unknown). Deterministic; no legal claim.
    """
    if not text:
        return None
    t = text.lower()
    arb = bool(re.search(r"арбитражн\w+|арбитражный\s+суд|апк\s+рф", t))
    civ = bool(re.search(r"суд\s+общей\s+юрисдикции|районн\w+\s+суд|миров\w+\s+суд|гпк\s+рф", t))
    if arb and not civ:
        return "arbitration"
    if civ and not arb:
        return "civil"
    return None


def _normalize_norm_text(text: str) -> str:
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = t.replace("ё", "е").replace("Ё", "Е")
    t = _WS_RE.sub(" ", t).strip().lower()
    # normalize common punctuation spacing
    t = re.sub(r"\s*([«»\"()])\s*", " ", t)
    t = re.sub(r"\s*([,.;:])\s*", r"\1 ", t)
    t = _WS_RE.sub(" ", t).strip()
    return t


def _strip_norm_boilerplate(text: str) -> str:
    t = (text or "").strip()
    t = _ARTICLE_HEAD_RE.sub("", t)
    t = _CODE_TAIL_RE.sub("", t)
    return t.strip()


def _similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _unified_diff_snippet(
    a: str, b: str, *, fromfile: str = "document", tofile: str = "canonical", max_lines: int = 40
) -> str:
    a_lines = [line.strip() for line in re.split(r"(?<=[.;])\s+|\n+", a) if line.strip()]
    b_lines = [line.strip() for line in re.split(r"(?<=[.;])\s+|\n+", b) if line.strip()]
    if not a_lines:
        a_lines = [a] if a else []
    if not b_lines:
        b_lines = [b] if b else []
    diff = list(
        difflib.unified_diff(a_lines, b_lines, fromfile=fromfile, tofile=tofile, lineterm="")
    )
    if not diff:
        return ""
    if len(diff) > max_lines:
        diff = diff[:max_lines] + ["... (diff truncated)"]
    return "\n".join(diff)


def extract_claimed_norm_text(
    text: str, citation: ParsedCitation, *, window: int = 420
) -> dict[str, Any]:
    """Heuristically extract norm text quoted/provided in the document near a citation.

    Returns {status, claimed_text, method, confidence}. Deterministic, no LLM.
    If no plausible norm text is present, status == 'no_text_to_compare'.
    """
    if not text:
        return {
            "status": "no_text_to_compare",
            "claimed_text": "",
            "method": "none",
            "confidence": 0.0,
        }

    # 1) quoted fragments after citation within a window
    start = max(0, getattr(citation, "start", 0) or 0)
    end = min(len(text), (getattr(citation, "end", 0) or start) + window)
    region = text[start:end]
    quote_patterns = [
        r"[«\"]\s*(?P<q>.{20,800}?)\s*[»\"]",
        r"[:\-–—]\s*\"(?P<q>.{20,800}?)\"",
        r"[:\-–—]\s*«(?P<q>.{20,800}?)»",
        r"\((?:ред\.?|в\s+ред\.?).*?\)\s*[:\-–—]?\s*(?P<q>.{30,600}?)(?:\n\n|$)",
    ]
    for pat in quote_patterns:
        m = re.search(pat, region, re.IGNORECASE | re.DOTALL)
        if m:
            q = (m.group("q") or "").strip()
            if len(_normalize_norm_text(q)) >= 25:
                return {
                    "status": "text_provided",
                    "claimed_text": q,
                    "method": "quoted_near_citation",
                    "confidence": 0.8,
                }

    # 2) explicit marker in nearby context
    ctx = getattr(citation, "context", "") or ""
    m2 = re.search(
        r"(?:текст\s+нормы|в\s+редакции\s+статьи|дословно)\s*[:\-–—]\s*(?P<q>.{30,600}?)(?:\n\n|$)",
        ctx,
        re.IGNORECASE | re.DOTALL,
    )
    if m2:
        q = (m2.group("q") or "").strip()
        if len(_normalize_norm_text(q)) >= 25:
            return {
                "status": "text_provided",
                "claimed_text": q,
                "method": "explicit_marker",
                "confidence": 0.7,
            }

    return {"status": "no_text_to_compare", "claimed_text": "", "method": "none", "confidence": 0.0}


def compare_norm_texts(claimed_text: str, canonical_text: str) -> dict[str, Any]:
    """Compare document-provided norm text vs canonical snapshot text.

    Deterministic normalized comparison; semantic equivalence is NOT asserted.
    """
    claimed_raw = (claimed_text or "").strip()
    canon_raw = (canonical_text or "").strip()
    if not claimed_raw:
        return {
            "status": "no_text_to_compare",
            "similarity": None,
            "normalized_match": None,
            "claimed_excerpt": "",
            "canonical_excerpt": canon_raw[:300],
            "diff": "",
            "notes": ["no norm text provided in document for comparison"],
        }
    if not canon_raw:
        return {
            "status": "canonical_text_unavailable",
            "similarity": None,
            "normalized_match": None,
            "claimed_excerpt": claimed_raw[:300],
            "canonical_excerpt": "",
            "diff": "",
            "notes": ["canonical provision text unavailable in local snapshot"],
        }

    n_claimed = _normalize_norm_text(_strip_norm_boilerplate(claimed_raw))
    n_canon = _normalize_norm_text(_strip_norm_boilerplate(canon_raw))
    sim = _similarity(n_claimed, n_canon)

    # punctuation/whitespace-insensitive plain forms for exact/substring checks
    def _plain(s: str) -> str:
        return re.sub(r"[^a-zа-я0-9]+", " ", s or "").strip()

    p_claimed = _plain(n_claimed)
    p_canon = _plain(n_canon)
    exact = bool(p_claimed) and p_claimed == p_canon
    contains = bool(p_claimed) and (p_claimed in p_canon or p_canon in p_claimed)
    shorter_len = min(len(p_claimed), len(p_canon)) if p_claimed and p_canon else 0
    if exact:
        status = "match"
    elif contains and shorter_len >= 25:
        # one text is a substantive substring of the other (e.g. document quotes a key sentence)
        status = "likely_match_substring"
    elif contains and sim >= 0.85:
        status = "likely_match_substring"
    elif sim >= 0.92:
        status = "likely_match"
    elif sim >= 0.70:
        status = "partial_overlap"
    else:
        status = "mismatch"

    diff = (
        ""
        if status in {"match", "likely_match_substring"}
        else _unified_diff_snippet(n_claimed[:1200], n_canon[:1200])
    )
    return {
        "status": status,
        "similarity": round(sim, 4),
        "normalized_match": exact,
        "claimed_excerpt": claimed_raw[:500],
        "canonical_excerpt": canon_raw[:500],
        "diff": diff,
        "notes": [
            "deterministic normalized comparison (case/punctuation/boilerplate-insensitive)",
            "semantic equivalence not asserted; treat partial/mismatch as signals requiring review",
        ],
    }


def _citation_to_dict(v: CitationVerdict) -> dict[str, Any]:
    d = asdict(v)
    return d


def _verdict_lint_hint(v: CitationVerdict) -> str:
    # Human-friendly hint consistent with existing statuses (no 'verified' claims)
    if v.existence_status == "missing":
        return "not_found_in_snapshot"
    if v.process_status == "mismatch":
        return "procedural_mismatch"
    if v.edition_status in {"edition_unverified", "date_unresolved", "source_conflict"}:
        return "edition_unverified_or_unresolved"
    if v.applicability_status in {"insufficient_context"} or v.support_status in {
        "insufficient_context"
    }:
        return "needs_review_context_or_semantics"
    if v.verdict == "pass":
        return "formally_consistent_signal"
    return "needs_review"


def build_norm_linter_report(
    text: str,
    *,
    as_of: date | None = None,
    case_jurisdiction: str | None = None,
    section: str = "",
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
    include_court_practice: bool = False,
    verified_chain: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build deterministic norm-linter report (additive over legal_audit).

    - Includes base legal_audit report.
    - Adds per-citation text comparison (claimed in doc vs canonical snapshot).
    - Semantic 'meaning match' is reported only as candidate/needs_review, never verified.
    """
    cfg = settings or get_settings()
    jurisdiction = case_jurisdiction or _infer_jurisdiction(text)
    base = build_legal_audit_report_sync(
        text,
        as_of=as_of,
        case_jurisdiction=jurisdiction,
        section=section,
        settings=cfg,
        trace_context=trace_context,
    )
    if not base.get("enabled"):
        return {
            "enabled": False,
            "as_of": as_of.isoformat() if as_of else None,
            "case_jurisdiction": case_jurisdiction,
            "summary": {"total": 0},
            "base_legal_audit": base,
            "citations": [],
            "overall": {"status": "disabled"},
            "limitations": ["legal_verification_enabled is false"],
        }

    # Resolver for canonical provision texts (deterministic, local snapshot)
    canonical_by_key: dict[tuple[str, str, str | None], str] = {}
    try:
        adapter = LocalLegalAdapter(cfg.laws_dir)
        resolver = EditionResolver(adapter)
        for c in base.get("citations", []):
            cit_obj = c.get("citation") or {}
            code = (cit_obj.get("code") or "").strip()
            article = str(cit_obj.get("article") or "").strip()
            if not code or not article:
                continue
            key = (code, article, cit_obj.get("part"))
            if key in canonical_by_key:
                continue
            try:
                citation_as_of = as_of
                if citation_as_of is None:
                    from app.verification.norm_date import resolve_norm_as_of_from_trace

                    norm_ref = f"ст. {article} {code}".strip()
                    citation_as_of = resolve_norm_as_of_from_trace(
                        norm_ref, trace_context
                    ).as_of
                res = resolver.resolve_sync(
                    code,
                    article,
                    as_of=citation_as_of,
                    part=cit_obj.get("part"),
                    point=cit_obj.get("point"),
                )
                canonical_by_key[key] = (
                    (res.provision.text or "") if (res and res.provision) else ""
                )
            except Exception:
                canonical_by_key[key] = ""
    except Exception:
        canonical_by_key = {}

    citations_out: list[dict[str, Any]] = []
    counts = {
        "total": 0,
        "text_match": 0,
        "text_mismatch_or_partial": 0,
        "no_text_to_compare": 0,
        "canonical_text_unavailable": 0,
        "not_found_in_snapshot": 0,
        "procedural_mismatch": 0,
        "edition_unverified_or_unresolved": 0,
        "needs_review": 0,
        "formally_consistent_signal": 0,
    }
    for c in base.get("citations", []):
        counts["total"] += 1
        prov = c.get("provenance") or {}
        cit_obj = c.get("citation") or {}
        code = (cit_obj.get("code") or "").strip()
        article = str(cit_obj.get("article") or "").strip()
        code_inferred = False
        if not code:
            inferred = _infer_code(
                text, int(cit_obj.get("start") or 0), int(cit_obj.get("end") or 0)
            )
            if inferred:
                code = inferred
                code_inferred = True
        canonical = canonical_by_key.get((code, article, cit_obj.get("part")), "")
        canonical_source = "resolver"
        if not canonical:
            details = prov.get("details") or {}
            if isinstance(details, dict):
                canonical = details.get("text") or details.get("provision_text") or ""
                if canonical:
                    canonical_source = "resolution_details"
        if not canonical:
            canonical = prov.get("provision_text") or prov.get("text") or ""
            if canonical:
                canonical_source = "provenance"
        if not canonical:
            snap_text, snap_note = _canonical_from_savetext(code, article)
            if snap_text:
                canonical = snap_text
                canonical_source = snap_note

        pc = ParsedCitation(
            raw=cit_obj.get("raw", ""),
            code=cit_obj.get("code", ""),
            article=str(cit_obj.get("article", "")),
            part=cit_obj.get("part"),
            point=cit_obj.get("point"),
            start=int(cit_obj.get("start") or 0),
            end=int(cit_obj.get("end") or 0),
            as_of=as_of,
            context=cit_obj.get("context", "") or "",
        )
        claimed = extract_claimed_norm_text(text, pc)
        comparison = compare_norm_texts(claimed.get("claimed_text", ""), canonical)
        comparison["canonical_source"] = canonical_source
        if canonical_source == "savetext_snapshot_fallback":
            comparison.setdefault("notes", []).append(
                "canonical text from local savetext snapshot "
                "(secondary/edition_unverified); indicative only"
            )

        existence = c.get("existence_status")
        process = c.get("process_status")
        edition = c.get("edition_status")
        verdict = c.get("verdict")

        snap = snapshot_lookup(code, article, verified_chain=verified_chain)
        effective_existence = existence
        if existence == "missing" and snap.get("found"):
            effective_existence = "exists_in_savetext_snapshot"

        if effective_existence == "missing":
            hint = "not_found_in_snapshot"
        elif process == "mismatch":
            hint = "procedural_mismatch"
        elif effective_existence == "exists_in_savetext_snapshot" or edition in {
            "edition_unverified",
            "date_unresolved",
            "source_conflict",
        }:
            hint = "edition_unverified_or_unresolved"
        elif verdict == "pass":
            hint = "formally_consistent_signal"
        else:
            hint = "needs_review"
        if (
            snap.get("edition_status") == "verified"
            and effective_existence != "missing"
            and process != "mismatch"
        ):
            hint = "formally_consistent_signal"
        counts[hint] = counts.get(hint, 0) + 1

        comp_status = comparison.get("status")
        if comp_status in {"match", "likely_match", "likely_match_substring"}:
            counts["text_match"] += 1
        elif comp_status in {"mismatch", "partial_overlap"}:
            counts["text_mismatch_or_partial"] += 1
        elif comp_status == "canonical_text_unavailable":
            counts["canonical_text_unavailable"] += 1
        else:
            counts["no_text_to_compare"] += 1

        semantic = {
            "status": "candidate_match_needs_review",
            "meaning_match_asserted": False,
            "basis": "heuristic/resolver signals only; no verified semantic entailment",
            "applicability_status": c.get("applicability_status"),
            "support_status": c.get("support_status"),
        }

        citations_out.append(
            {
                "citation": cit_obj,
                "effective_code": code,
                "code_inferred": code_inferred,
                "lint_hint": hint,
                "effective_existence": effective_existence,
                "snapshot_lookup": snap,
                "base_verdict": {
                    "verdict": verdict,
                    "existence_status": existence,
                    "edition_status": edition,
                    "process_status": process,
                    "applicability_status": c.get("applicability_status"),
                    "support_status": c.get("support_status"),
                    "coverage_status": c.get("coverage_status"),
                    "reasons": c.get("reasons", []),
                },
                "claimed_norm_text": claimed,
                "text_comparison": comparison,
                "semantic_check": semantic,
                "provenance": prov,
                "issue_tags": c.get("issue_tags", []),
            }
        )

    blocking = (
        counts.get("not_found_in_snapshot", 0) > 0 or counts.get("procedural_mismatch", 0) > 0
    )
    if not blocking and (base.get("fail_closed") or {}).get("has_blocking"):
        # Base audit may report "missing" from the JSON registry/DB while the local
        # savetext snapshot actually found the norm. Trust the linter's own resolution
        # for hard blocking; keep the base signal as a review note instead.
        counts["needs_review"] = counts.get("needs_review", 0) + 1
    overall_status = (
        "fail" if blocking else ("needs_review" if counts["total"] > 0 else "no_citations")
    )
    court_ctx: list[dict[str, Any]] = []
    if include_court_practice:
        try:
            from app.services.court_practice import court_practice_context

            court_ctx = court_practice_context(text, top_k=3, doc_types=["plenum", "review"])
        except Exception:
            court_ctx = []
    return {
        "enabled": True,
        "as_of": as_of.isoformat() if as_of else None,
        "case_jurisdiction": case_jurisdiction,
        "jurisdiction": jurisdiction,
        "jurisdiction_inferred": bool(jurisdiction) and case_jurisdiction is None,
        "section": section,
        "summary": counts,
        "overall": {
            "status": overall_status,
            "blocking": blocking,
            "notes": [
                "Deterministic linter over local snapshot; not a legal determination.",
                "Edition/status signals are indicative where marked "
                "edition_unverified/date_unresolved.",
                "Semantic/meaning match is not auto-confirmed (candidate/needs_review only).",
            ],
        },
        "citations": citations_out,
        "court_practice": court_ctx,
        "base_legal_audit": base,
        "limitations": [
            "Canonical text comparison depends on availability of provision text in audit "
            "provenance/resolution details; may be unavailable in some paths.",
            "Claimed norm text extraction is heuristic (quotes/markers near citation).",
            "No verified norm-level timeline asserted; no auto-verified semantic entailment.",
            "Code inference and jurisdiction inference are deterministic heuristics "
            "(may be wrong); recorded as signals.",
        ],
    }
