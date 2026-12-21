from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from typing import Any, cast

from app.verification.contracts import (
    BindingStatus,
    Claim,
    ClaimType,
    CoverageStatus,
    EvidenceReference,
    SupportStatus,
)
from app.verification.norm_date import format_edition_gap, resolve_norm_as_of_from_trace

_MONEY_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:[\s\u00a0]\d{3})+|\d+)(?:[,.](\d{1,2}))?\s*(?:руб(?:\.|л(?:я|ей))?|₽)?",
    re.IGNORECASE,
)
_DATE_DOT_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")


_SENT_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")
_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]{2,}")
_STOP = {
    "и",
    "в",
    "во",
    "не",
    "на",
    "что",
    "он",
    "с",
    "со",
    "как",
    "а",
    "то",
    "все",
    "она",
    "так",
    "его",
    "но",
    "да",
    "ты",
    "к",
    "у",
    "же",
    "вы",
    "за",
    "бы",
    "по",
    "только",
    "ее",
    "мне",
    "было",
    "вот",
    "от",
    "меня",
    "еще",
    "нет",
    "о",
    "из",
    "ему",
    "теперь",
    "когда",
    "даже",
    "ну",
    "вдруг",
    "ли",
    "если",
    "уже",
    "или",
    "ни",
    "быть",
    "был",
    "него",
    "до",
    "вас",
    "нибудь",
    "опять",
    "уж",
    "вам",
    "ведь",
    "там",
    "потом",
    "себя",
    "ничего",
    "ей",
    "может",
    "они",
    "тут",
    "где",
    "есть",
    "надо",
    "ней",
    "для",
    "мы",
    "тебя",
    "их",
    "чем",
    "была",
    "сам",
    "чтоб",
    "без",
    "будто",
    "чего",
    "раз",
    "тоже",
    "себе",
    "под",
    "будет",
    "ж",
    "тогда",
    "кто",
    "этот",
    "того",
    "потому",
    "этого",
    "какой",
    "совсем",
    "ним",
    "здесь",
    "этом",
    "один",
    "почти",
    "мой",
    "тем",
    "чтобы",
    "нее",
    "сейчас",
    "были",
    "куда",
    "зачем",
    "всех",
    "никогда",
    "можно",
    "при",
    "наконец",
    "два",
    "об",
    "другой",
    "хоть",
    "после",
    "над",
    "больше",
    "тот",
    "через",
    "эти",
    "нас",
    "про",
    "всего",
    "них",
    "какая",
    "много",
    "разве",
    "три",
    "эту",
    "моя",
    "впрочем",
    "хорошо",
    "свою",
    "этой",
    "перед",
    "иногда",
    "лучше",
    "чуть",
    "том",
    "нельзя",
    "такой",
    "им",
    "более",
    "всегда",
    "конечно",
    "всю",
    "между",
}


def _tokens(text: str) -> set[str]:
    return {
        w.lower() for w in _TOKEN_RE.findall(text or "") if w.lower() not in _STOP and len(w) > 2
    }


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _fact_text(fact: dict[str, Any]) -> str:
    value = fact.get("normalized_value")
    if isinstance(value, dict):
        normalized = " ".join(f"{key}:{item}" for key, item in list(value.items())[:8])
    else:
        normalized = str(value or "")
    return " ".join(
        [
            str(fact.get("fact_type") or ""),
            str(fact.get("source") or ""),
            str(fact.get("status") or ""),
            normalized,
        ]
    ).strip()


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().replace("ё", "е")).strip()


def _norm_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip()


def _to_minor(int_part: str, frac: str | None) -> int | None:
    try:
        whole = int(re.sub(r"[\s\u00a0]", "", int_part))
        cents = int((frac or "0").ljust(2, "0")[:2])
        return whole * 100 + cents
    except Exception:
        return None


def _quote_hash(text: str) -> str | None:
    t = (text or "").strip()
    if not t:
        return None
    return hashlib.sha256(t.encode("utf-8", "ignore")).hexdigest()


def build_proof_index(trace_context: dict[str, Any] | None) -> dict[str, Any]:
    tc = trace_context if isinstance(trace_context, dict) else {}
    spans = tc.get("evidence_spans") or []
    spans_by_id: dict[str, dict[str, Any]] = {}
    spans_by_doc_page: dict[tuple[str | None, Any], list[dict[str, Any]]] = defaultdict(list)
    number_to_spans: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for sp in spans:
        sid = str(sp.get("span_id") or sp.get("evidence_span_id") or "")
        if sid:
            spans_by_id[sid] = sp
        spans_by_doc_page[(sp.get("document_id"), sp.get("page_number"))].append(sp)
        quote = _norm_spaces(sp.get("quote") or "")
        for num in re.findall(r"\d[\d\s\u00a0]*", quote):
            key = re.sub(r"\D", "", num)
            if key and len(key) <= 12:
                number_to_spans[key].append(sp)

    ledger_items = (tc.get("amount_ledger") or {}).get("items") or []
    ledger_by_minor: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for it in ledger_items:
        mv: int | None
        try:
            mv = int(it.get("value_minor_units"))
        except Exception:
            mv = None
        if mv is not None:
            ledger_by_minor[mv].append(it)

    facts = tc.get("facts") or []
    return {
        "trace_context": tc,
        "spans": spans,
        "spans_by_id": spans_by_id,
        "spans_by_doc_page": spans_by_doc_page,
        "number_to_spans": number_to_spans,
        "ledger_items": ledger_items,
        "ledger_by_minor": ledger_by_minor,
        "facts": facts,
        "amount_conflicts": tc.get("amount_conflicts") or {},
        "provenance": tc.get("provenance") or {},
    }


def _span_evidence_ref(
    sp: dict[str, Any],
    *,
    match_method: str,
    score: float | None = None,
    metadata: dict[str, Any] | None = None,
) -> EvidenceReference:
    quote = sp.get("quote") or ""
    doc = sp.get("source_document") or sp.get("document_id") or ""
    return EvidenceReference(
        document=str(doc),
        quote=str(quote)[:240],
        locator=(
            f"page={sp.get('page_number')} "
            f"span={sp.get('span_id') or sp.get('evidence_span_id')}"
        ),
        exact=True,
        source="case_evidence_span",
        span_id=str(sp.get("span_id")) if sp.get("span_id") else None,
        evidence_span_id=str(sp.get("evidence_span_id")) if sp.get("evidence_span_id") else None,
        manifest_id=str(sp.get("manifest_id")) if sp.get("manifest_id") else None,
        document_id=str(sp.get("document_id")) if sp.get("document_id") else None,
        page_number=sp.get("page_number"),
        page_label=str(sp.get("page_label")) if sp.get("page_label") is not None else None,
        char_start=sp.get("char_start"),
        char_end=sp.get("char_end"),
        text_hash=sp.get("text_hash") or _quote_hash(quote),
        match_method=match_method,
        match_score=score,
        confidence=1.0
        if match_method.startswith("exact") or match_method == "ledger_span"
        else score,
        metadata=metadata or {},
    )


def _extract_amount_claims(text: str, section: str) -> list[dict[str, Any]]:
    claims = []
    seen = set()
    for idx, m in enumerate(_MONEY_RE.finditer(text or ""), start=1):
        minor = _to_minor(m.group(1), m.group(2))
        if minor is None or minor <= 0:
            continue
        raw = _norm_spaces(m.group(0))
        key = (section, minor, m.start())
        if key in seen:
            continue
        seen.add(key)
        claims.append(
            {
                "claim_id": f"{section}-amount-{idx}",
                "text": raw,
                "claim_type": ClaimType.AMOUNT,
                "section": section,
                "normalized_value": {"minor_units": minor, "raw": raw},
                "draft_locator": {"start": m.start(), "end": m.end()},
            }
        )
    return claims


def _extract_date_claims(text: str, section: str) -> list[dict[str, Any]]:
    claims = []
    for idx, m in enumerate(_DATE_DOT_RE.finditer(text or ""), start=1):
        raw = m.group(0)
        claims.append(
            {
                "claim_id": f"{section}-date-{idx}",
                "text": raw,
                "claim_type": ClaimType.DATE,
                "section": section,
                "normalized_value": {"date": raw},
                "draft_locator": {"start": m.start(), "end": m.end()},
            }
        )
    return claims


def _extract_norm_ref_claims(text: str, section: str) -> list[dict[str, Any]]:
    claims = []
    # Захватываем и кодекс/аббревиатуру после номера статьи, чтобы as_of
    # можно было разрешить per-norm (материальная vs процессуальная).
    pat = re.compile(
        r"\b(?:ст\.?|стать[яи]|п\.?|част[ьи]|пункт)\s*[\d\.]+"
        r"(?:\s+(?:[А-ЯA-Z]{2,5}(?:\s+РФ)?"
        r"|[А-Яа-яA-Za-zЁё-]+(?:\s+[А-Яа-яA-Za-zЁё-]+){0,3}\s+кодекс[а-я]*))?",
        re.IGNORECASE,
    )
    for idx, m in enumerate(pat.finditer(text or ""), start=1):
        raw = _norm_spaces(m.group(0))
        claims.append(
            {
                "claim_id": f"{section}-norm-{idx}",
                "text": raw,
                "claim_type": ClaimType.LEGAL_REFERENCE,
                "section": section,
                "normalized_value": {"reference": raw},
                "draft_locator": {"start": m.start(), "end": m.end()},
            }
        )
    return claims


def _extract_text_claims(text: str, section: str, *, start_index: int = 1) -> list[dict[str, Any]]:
    claims = []
    idx = start_index
    for raw in _SENT_SPLIT_RE.split(text or ""):
        frag = _norm_spaces(raw)
        if len(frag) < 25:
            continue
        # skip pure headings/markers
        if frag.startswith("[") and frag.endswith("]"):
            continue
        # Avoid duplicating claims that are only amount/date/norm tokens: those are
        # extracted separately. Keep a general factual claim when substantive words remain.
        toks = _tokens(frag)
        if len(toks) < 3 and not re.search(r"\d", frag):
            continue
        claims.append(
            {
                "claim_id": f"{section}-text-{idx}",
                "text": frag[:500],
                "claim_type": ClaimType.FACT,
                "section": section,
                "normalized_value": {"text": _norm_text(frag)[:500], "tokens": sorted(toks)[:30]},
                "draft_locator": {"kind": "sentence"},
            }
        )
        idx += 1
    return claims


def extract_proof_claims(draft_text_by_section: list[tuple[str, str]]) -> list[Claim]:
    claims: list[Claim] = []
    for section, text in draft_text_by_section:
        # specific typed claims
        specific = (
            _extract_amount_claims(text, section)
            + _extract_date_claims(text, section)
            + _extract_norm_ref_claims(text, section)
        )
        for base in specific:
            claims.append(Claim(**base))
        # broad textual claims for full per-claim coverage
        for base in _extract_text_claims(text, section):
            claims.append(Claim(**base))
    # de-dup same section/type/value/text
    uniq = []
    seen = set()
    for c in claims:
        nv = c.normalized_value or {}
        key_text = nv.get("text") if c.claim_type == ClaimType.FACT else c.text
        k = (
            c.section,
            str(c.claim_type),
            str(
                c.normalized_value.get("minor_units")
                or c.normalized_value.get("date")
                or c.normalized_value.get("reference")
                or key_text
            ),
        )
        if k in seen:
            continue
        seen.add(k)
        uniq.append(c)
    return uniq


def _resolve_amount_claim(claim: Claim, index: dict[str, Any]) -> None:
    minor = (claim.normalized_value or {}).get("minor_units")
    if not isinstance(minor, int):
        claim.binding_status = BindingStatus.INSUFFICIENT_CONTEXT
        claim.support = SupportStatus.INSUFFICIENT_CONTEXT
        claim.coverage = CoverageStatus.INSUFFICIENT_CONTEXT
        claim.reasons.append("amount_not_normalized")
        return
    matches = list((index.get("ledger_by_minor") or {}).get(minor, []))
    if not matches:
        # try value appearing in traceable span quotes
        key = str(minor // 100) if minor % 100 == 0 else str(minor)
        spans = (index.get("number_to_spans") or {}).get(key, []) or (
            index.get("number_to_spans") or {}
        ).get(str(minor // 100), [])
        if spans:
            span_refs = [
                _span_evidence_ref(
                    spans[0],
                    match_method="exact_text",
                    score=0.8,
                    metadata={"note": "value found in span quote without ledger binding"},
                )
            ]
            claim.proof_evidence = span_refs
            claim.evidence = span_refs
            claim.binding_status = BindingStatus.BOUND
            claim.support = SupportStatus.INSUFFICIENT_CONTEXT
            claim.coverage = CoverageStatus.PARTIAL
            claim.reasons.append("amount_found_in_span_quote_but_not_bound_to_ledger")
            return
        claim.binding_status = BindingStatus.UNBOUND
        claim.support = SupportStatus.INSUFFICIENT_CONTEXT
        claim.coverage = CoverageStatus.MISSING
        claim.reasons.append("no_matching_ledger_amount_or_span_anchor")
        return

    refs: list[EvidenceReference] = []
    conflicted = False
    chosen = matches[0]
    for it in matches:
        if it.get("conflict"):
            conflicted = True
        for sid in it.get("evidence_span_ids") or []:
            sp = (index.get("spans_by_id") or {}).get(str(sid))
            if sp:
                refs.append(
                    _span_evidence_ref(
                        sp,
                        match_method="ledger_span",
                        score=1.0,
                        metadata={
                            "ledger_amount_item_id": it.get("amount_item_id"),
                            "amount_type": it.get("amount_type"),
                            "status": it.get("status"),
                        },
                    )
                )
        if it.get("has_trace") and not (it.get("evidence_span_ids") or []):
            # trace claimed but ids absent
            pass
    # dedupe refs by (span_id, evidence_span_id)
    uniq_refs = []
    seenr = set()
    for r in refs:
        k = (r.span_id, r.evidence_span_id, r.page_number, r.document_id)
        if k in seenr:
            continue
        seenr.add(k)
        uniq_refs.append(r)

    claim.normalized_value = {
        **(claim.normalized_value or {}),
        "ledger_matches": len(matches),
        "ledger_amount_item_id": chosen.get("amount_item_id"),
        "amount_type": chosen.get("amount_type"),
    }
    if uniq_refs:
        claim.proof_evidence = uniq_refs
        claim.evidence = uniq_refs
        claim.binding_status = BindingStatus.BOUND
        if conflicted or chosen.get("conflict"):
            claim.support = SupportStatus.INSUFFICIENT_CONTEXT
            claim.coverage = CoverageStatus.PARTIAL
            claim.reasons.append("ledger_amount_conflict_requires_review")
        else:
            claim.support = SupportStatus.SUPPORTED
            claim.coverage = CoverageStatus.COVERED
            claim.reasons.append("amount_bound_to_ledger_and_traceable_span")
        claim.provenance = {
            "ledger_item_ids": [m.get("amount_item_id") for m in matches],
            "conflicted": conflicted,
        }
        return

    # ledger match but no span anchors
    claim.binding_status = BindingStatus.INSUFFICIENT_CONTEXT
    claim.support = SupportStatus.INSUFFICIENT_CONTEXT
    claim.coverage = (
        CoverageStatus.PARTIAL if not conflicted else CoverageStatus.INSUFFICIENT_CONTEXT
    )
    claim.reasons.append("ledger_amount_match_without_traceable_span_anchor")
    if conflicted:
        claim.reasons.append("ledger_amount_conflict")
    claim.provenance = {
        "ledger_item_ids": [m.get("amount_item_id") for m in matches],
        "conflicted": conflicted,
    }


def _resolve_date_claim(claim: Claim, index: dict[str, Any]) -> None:
    needle = str((claim.normalized_value or {}).get("date") or claim.text)
    spans = index.get("spans") or []
    refs = []
    for sp in spans:
        if needle and needle in (sp.get("quote") or ""):
            refs.append(
                _span_evidence_ref(
                    sp, match_method="exact_text", score=1.0, metadata={"matched": needle}
                )
            )
            if len(refs) >= 3:
                break
    if refs:
        claim.proof_evidence = refs
        claim.evidence = refs
        claim.binding_status = BindingStatus.BOUND
        claim.support = SupportStatus.SUPPORTED
        claim.coverage = CoverageStatus.COVERED
        claim.reasons.append("date_found_in_traceable_span")
    else:
        claim.binding_status = BindingStatus.UNBOUND
        claim.support = SupportStatus.INSUFFICIENT_CONTEXT
        claim.coverage = CoverageStatus.MISSING
        claim.reasons.append("date_not_bound_to_traceable_span")


def _resolve_norm_claim(claim: Claim, index: dict[str, Any]) -> None:
    # A norm citation in the text does not prove correct application or support.
    # Bind only to trace spans mentioning the same reference; semantic support still
    # requires NLI or legal proof.
    needle = str((claim.normalized_value or {}).get("reference") or claim.text).lower()
    refs = []
    for sp in index.get("spans") or []:
        q = (sp.get("quote") or "").lower()
        if needle and needle in q:
            refs.append(
                _span_evidence_ref(
                    sp, match_method="exact_text", score=1.0, metadata={"matched_norm_ref": needle}
                )
            )
            if len(refs) >= 2:
                break
    if refs:
        claim.proof_evidence = refs
        claim.evidence = refs
        claim.binding_status = BindingStatus.BOUND
    else:
        claim.binding_status = BindingStatus.INSUFFICIENT_CONTEXT
    # Norm support/applicability is not provable without edition resolution and
    # NLI or another local proof mechanism.
    claim.support = SupportStatus.INSUFFICIENT_CONTEXT
    claim.coverage = (
        CoverageStatus.INSUFFICIENT_CONTEXT
        if claim.binding_status != BindingStatus.BOUND
        else CoverageStatus.PARTIAL
    )
    norm_ref = str((claim.normalized_value or {}).get("reference") or claim.text)
    trace_ctx = index.get("trace_context")
    as_of_decision = resolve_norm_as_of_from_trace(norm_ref, trace_ctx)
    claim.reasons.append("legal_norm_requires_edition_resolution_and_support_proof")
    # Fail-closed по дате редакции только при наличии trace_context (реальный pipeline).
    if trace_ctx is not None and as_of_decision.as_of is None:
        claim.reasons.append(format_edition_gap(as_of_decision, norm_ref))
        claim.coverage = CoverageStatus.INSUFFICIENT_CONTEXT
        claim.support = SupportStatus.INSUFFICIENT_CONTEXT
    elif as_of_decision.as_of is not None:
        claim.reasons.append(f"norm_as_of_resolved={as_of_decision.as_of.isoformat()}")
    if refs:
        claim.reasons.append(
            "norm_reference_found_in_trace_span_but_semantic_support_requires_nli_or_legal_proof"
        )
    claim.provenance = {
        "note": "norm support/coverage evaluated by legal_audit; span binding is lexical only",
        "nli": "unavailable_or_not_applicable",
        "norm_as_of": {
            "status": as_of_decision.status,
            "kind": as_of_decision.kind,
            "source": as_of_decision.source,
            "reason": as_of_decision.reason,
            "as_of": as_of_decision.as_of.isoformat() if as_of_decision.as_of else None,
        },
    }


def _resolve_text_claim(claim: Claim, index: dict[str, Any]) -> None:
    text = claim.text or ""
    nv = claim.normalized_value or {}
    claim_tokens = set(cast(list[str], nv.get("tokens") or [])) or _tokens(text)
    norm_claim = _norm_text(text)

    # 1) Try match against facts that have evidence span ids (strongest structured link)
    fact_refs: list[EvidenceReference] = []
    best_fact = None
    best_fact_score = 0.0
    for f in index.get("facts") or []:
        ftext = _fact_text(f)
        ftoks = _tokens(ftext)
        score = _jaccard(claim_tokens, ftoks)
        # boost on numeric/date overlap
        nums_c = set(re.findall(r"\d+", norm_claim))
        nums_f = set(re.findall(r"\d+", _norm_text(ftext)))
        if nums_c and (nums_c & nums_f):
            score += 0.25
        if score > best_fact_score:
            best_fact_score = score
            best_fact = f
    if best_fact and best_fact_score >= 0.22:
        for sid in best_fact.get("evidence_span_ids") or []:
            sp = (index.get("spans_by_id") or {}).get(str(sid))
            if sp:
                fact_refs.append(
                    _span_evidence_ref(
                        sp,
                        match_method="fact_span_link",
                        score=round(best_fact_score, 3),
                        metadata={
                            "fact_id": best_fact.get("fact_id"),
                            "fact_type": best_fact.get("fact_type"),
                        },
                    )
                )
        if fact_refs:
            claim.proof_evidence = fact_refs[:3]
            claim.evidence = claim.proof_evidence
            claim.binding_status = BindingStatus.BOUND
            # Semantic entailment/support cannot be asserted without local NLI
            claim.support = SupportStatus.INSUFFICIENT_CONTEXT
            claim.coverage = CoverageStatus.PARTIAL
            claim.reasons.append(
                "text_claim_bound_via_fact_linked_spans_semantic_support_requires_nli"
            )
            claim.provenance = {
                "matched_fact_id": best_fact.get("fact_id"),
                "match_score": round(best_fact_score, 3),
                "nli": "unavailable",
            }
            return

    # 2) Direct lexical match against traceable span quotes
    candidates: list[tuple[float, dict[str, Any], str]] = []
    for sp in index.get("spans") or []:
        quote = sp.get("quote") or ""
        nq = _norm_text(quote)
        score = 0.0
        method = "token_overlap"
        if (
            norm_claim
            and len(norm_claim) >= 20
            and (norm_claim[:80] in nq or nq[:80] in norm_claim)
        ):
            score = 0.95
            method = "exact_text"
        else:
            stoks = _tokens(quote)
            score = _jaccard(claim_tokens, stoks)
            nums_c = set(re.findall(r"\d+", norm_claim))
            nums_s = set(re.findall(r"\d+", nq))
            if nums_c and (nums_c & nums_s):
                score += 0.2
        if score >= 0.18:
            candidates.append((score, sp, method))
    candidates.sort(key=lambda x: x[0], reverse=True)

    if candidates:
        top_score, top_sp, top_method = candidates[0]
        refs = [
            _span_evidence_ref(top_sp, match_method=top_method, score=round(min(top_score, 1.0), 3))
        ]
        # include close second if ambiguous
        ambiguous = (
            len(candidates) > 1
            and (candidates[0][0] - candidates[1][0] < 0.08)
            and candidates[1][0] >= 0.22
        )
        if ambiguous:
            refs.append(
                _span_evidence_ref(
                    candidates[1][1],
                    match_method=candidates[1][2],
                    score=round(min(candidates[1][0], 1.0), 3),
                    metadata={"candidate": True},
                )
            )
            claim.binding_status = BindingStatus.AMBIGUOUS
            claim.coverage = CoverageStatus.PARTIAL
            claim.reasons.append("multiple_plausible_span_matches_ambiguous")
        else:
            claim.binding_status = (
                BindingStatus.BOUND if top_score >= 0.22 else BindingStatus.INSUFFICIENT_CONTEXT
            )
            claim.coverage = (
                CoverageStatus.PARTIAL
                if claim.binding_status == BindingStatus.BOUND
                else CoverageStatus.INSUFFICIENT_CONTEXT
            )
        claim.proof_evidence = refs
        claim.evidence = refs
        claim.support = SupportStatus.INSUFFICIENT_CONTEXT
        if top_method == "exact_text":
            claim.reasons.append(
                "text_claim_lexically_matched_in_trace_span_semantic_support_requires_nli"
            )
        else:
            claim.reasons.append("text_claim_overlap_with_trace_span_semantic_support_requires_nli")
        claim.provenance = {
            "match_score": round(top_score, 3),
            "method": top_method,
            "nli": "unavailable",
        }
        return

    claim.binding_status = BindingStatus.UNBOUND
    claim.support = SupportStatus.INSUFFICIENT_CONTEXT
    claim.coverage = CoverageStatus.MISSING
    claim.reasons.append("no_traceable_span_or_fact_anchor_for_text_claim")
    claim.provenance = {"nli": "unavailable"}


def verify_claim_proofs(
    draft_text_by_section: list[tuple[str, str]],
    trace_context: dict[str, Any] | None,
    *,
    settings: Any = None,
) -> dict[str, Any]:
    index = build_proof_index(trace_context)
    claims = extract_proof_claims(draft_text_by_section)
    for c in claims:
        if c.claim_type == ClaimType.AMOUNT:
            _resolve_amount_claim(c, index)
        elif c.claim_type == ClaimType.DATE:
            _resolve_date_claim(c, index)
        elif c.claim_type == ClaimType.LEGAL_REFERENCE:
            _resolve_norm_claim(c, index)
        elif c.claim_type == ClaimType.FACT:
            _resolve_text_claim(c, index)
        else:
            # Bind other claim types as text assertions, including procedural
            # events and legal conclusions.
            _resolve_text_claim(c, index)

    def _to_dict(c: Claim) -> dict[str, Any]:
        d = c.model_dump(mode="json")
        # compact
        return d

    proofs = [_to_dict(c) for c in claims]
    by_type: dict[str, int] = {}
    for c in claims:
        k = str(getattr(c.claim_type, "value", c.claim_type))
        by_type[k] = by_type.get(k, 0) + 1
    summary = {
        "total": len(claims),
        "by_type": by_type,
        "bound": sum(1 for c in claims if c.binding_status == BindingStatus.BOUND),
        "unbound": sum(1 for c in claims if c.binding_status == BindingStatus.UNBOUND),
        "ambiguous": sum(1 for c in claims if c.binding_status == BindingStatus.AMBIGUOUS),
        "insufficient_context": sum(
            1 for c in claims if c.binding_status == BindingStatus.INSUFFICIENT_CONTEXT
        ),
        "supported": sum(1 for c in claims if c.support == SupportStatus.SUPPORTED),
        "contradicted": sum(1 for c in claims if c.support == SupportStatus.CONTRADICTED),
        "coverage": {
            "covered": sum(1 for c in claims if c.coverage == CoverageStatus.COVERED),
            "partial": sum(1 for c in claims if c.coverage == CoverageStatus.PARTIAL),
            "missing": sum(1 for c in claims if c.coverage == CoverageStatus.MISSING),
            "insufficient_context": sum(
                1 for c in claims if c.coverage == CoverageStatus.INSUFFICIENT_CONTEXT
            ),
        },
        "nli": {
            "enabled": bool(getattr(settings, "legal_nli_enabled", False)) if settings else False,
            "status": "insufficient_context_if_unavailable",
            "note": (
                "semantic support/contradiction for text claims requires local NLI; "
                "lexical/span binding provided when found"
            ),
        },
        "trace_provenance": index.get("provenance", {}),
        "amount_conflicts": index.get("amount_conflicts", {}),
    }
    fail_closed = {
        "needs_review": summary["unbound"] > 0
        or summary["insufficient_context"] > 0
        or summary["coverage"]["partial"] > 0
        or summary["coverage"]["missing"] > 0
        or bool((index.get("amount_conflicts") or {}).get("has_conflicts")),
        "has_blocking": summary["contradicted"] > 0
        or bool((index.get("amount_conflicts") or {}).get("has_conflicts")),
    }
    return {"claims": proofs, "summary": summary, "fail_closed": fail_closed}
