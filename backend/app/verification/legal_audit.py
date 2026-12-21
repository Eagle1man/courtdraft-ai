"""Legal citation/audit layer (Stage 3.x, additive, behind flags).

Implements:
- citation parsing (code/article/part/point, as_of context)
- procedural gate (GPK/APK mismatch vs case jurisdiction)
- legal issue classification (lightweight heuristic)
- per-citation verdicts using EditionResolver with honest statuses
- applicability/support/coverage checks (heuristic/NLI-optional)
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from app.config import Settings, get_settings
from app.services.legal_sources import EditionResolver, LocalLegalAdapter, get_default_legal_adapter

# Reuse normalization patterns similar to verification/engine
_CODE_NAME_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), code)
    for pattern, code in (
        (r"гражданск[а-яё-]*\s+процессуальн[а-яё-]*\s+кодекс[а-яё-]*", "ГПК"),
        (r"арбитражн[а-яё-]*\s+процессуальн[а-яё-]*\s+кодекс[а-яё-]*", "АПК"),
        (r"кодекс[а-яё-]*\s+(?:рф\s+)?об\s+административн[а-яё-]*\s+правонарушени[а-яё-]*", "КоАП"),
        (r"гражданск[а-яё-]*\s+кодекс[а-яё-]*", "ГК"),
        (r"жилищн[а-яё-]*\s+кодекс[а-яё-]*", "ЖК"),
        (r"налогов[а-яё-]*\s+кодекс[а-яё-]*", "НК"),
        (r"семейн[а-яё-]*\s+кодекс[а-яё-]*", "СК"),
        (r"трудов[а-яё-]*\s+кодекс[а-яё-]*", "ТК"),
        (r"уголовн[а-яё-]*\s+кодекс[а-яё-]*", "УК"),
        (r"уголовн[а-яё-]*\s+процессуальн[а-яё-]*\s+кодекс[а-яё-]*", "УПК"),
        (r"бюджетн[а-яё-]*\s+кодекс[а-яё-]*", "БК"),
        (r"земельн[а-яё-]*\s+кодекс[а-яё-]*", "ЗК"),
        (r"кодекс[а-яё-]*\s+административн[а-яё-]*\s+судопроизводств[а-яё-]*", "КАС"),
    )
)
_CODE_ABBR_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"\b{name}\b(?:\s*РФ)?", re.IGNORECASE), name)
    for name in ("ГПК", "АПК", "КоАП", "КАС", "УПК", "ГК", "ЖК", "НК", "СК", "ТК", "УК", "БК", "ЗК")
)

_ARTICLE_PATTERN = r"\d+(?:\.\d+)*"
_CIT_RE = re.compile(
    r"(?:(?:пп?\.|подп\.|пункт(?:а|ом|у|е)?|пункты)\s*(?P<point>\d+(?:\.\d+)*)\s*)?"
    r"(?:(?:ч\.|част(?:ь|и|ью)?|части)\s*(?P<part>\d+)\s*)?"
    r"(?:ст\.|стат(?:ья|ьи|ье|ью|ьёй|ей|ьей|ьями|ьях|ьям|ьё|и)\.?)\s*"
    r"(?P<article>"
    + _ARTICLE_PATTERN
    + r"(?:\s*(?:,|и|–|—|-)\s*"
    + _ARTICLE_PATTERN
    + r")*)",
    re.IGNORECASE,
)

_PROCESS_CODES = {"civil": "ГПК", "arbitration": "АПК"}
_FOREIGN_BY_JURISDICTION = {"civil": {"АПК"}, "arbitration": {"ГПК"}}

_ISSUE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("jurisdiction_competence", ("подсудн", "подведом", "компетенц")),
    (
        "procedure",
        (
            "процесс",
            "срок",
            "апелляц",
            "кассац",
            "надзор",
            "ходатайств",
            "доказательств",
            "обеспечен",
        ),
    ),
    (
        "contract_obligation",
        (
            "договор",
            "обязательств",
            "исполнен",
            "неустойк",
            "пени",
            "процент",
            "задолжен",
            "поставк",
            "оказан",
        ),
    ),
    ("state_fee_costs", ("пошлин", "расход", "судебн", "издержк")),
    ("consumer_protection", ("потребител", "зоЗпп".lower(), "зозпп", "штраф", "неустойк")),
    ("property_housing", ("жилищ", "квартир", "собствен", "земель", "аренд")),
    ("labor", ("трудов", "увольнен", "заработн", "работодат")),
    ("family", ("алим", "брак", "развод", "ребенк")),
]


# Preferred norm/code domains per issue tag (heuristic mapping for coverage analysis).
ISSUE_NORM_DOMAINS: dict[str, set[str]] = {
    "jurisdiction_competence": {"ГПК", "АПК", "КАС"},
    "procedure": {"ГПК", "АПК", "КАС", "УПК"},
    "contract_obligation": {"ГК", "ГПК", "АПК"},
    "state_fee_costs": {"НК", "ГПК", "АПК", "КАС"},
    "consumer_protection": {"ГК", "ЗОЗПП", "ГПК", "АПК"},
    "property_housing": {"ГК", "ЖК", "ЗК", "ГПК", "АПК"},
    "labor": {"ТК", "ГПК", "КАС"},
    "family": {"СК", "ГПК"},
    "substantive_law": {"ГК", "НК", "ЖК", "СК", "ТК", "ЗК", "УК", "КоАП"},
    "general_legal_reference": set(),
}


@dataclass
class ParsedCitation:
    raw: str
    code: str
    article: str
    part: str | None = None
    point: str | None = None
    paragraph: str | None = None
    start: int = 0
    end: int = 0
    as_of: date | None = None
    context: str = ""

    def key(self) -> tuple[str, str, str | None, str | None]:
        return (self.code, self.article, self.part, self.point)


@dataclass
class CitationVerdict:
    citation: ParsedCitation
    existence_status: str  # exists | missing | unknown
    edition_status: (
        str  # resolved | edition_unverified | date_unresolved | source_conflict | not_applicable
    )
    applicability_status: (
        str  # applicable | likely_applicable | not_applicable | insufficient_context
    )
    support_status: str  # supported | contradicted | insufficient_context | not_applicable
    coverage_status: str  # covered | partial | missing | not_applicable
    process_status: str  # ok | mismatch | insufficient_context
    issue_tags: list[str] = field(default_factory=list)
    verdict: str = "needs_review"  # pass | needs_review | fail
    reasons: list[str] = field(default_factory=list)
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # ParsedCitation nested dataclass becomes dict via asdict
        return d


def _normalize_code(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    upper = text.upper().replace("Ё", "Е")
    for pattern, code in _CODE_ABBR_PATTERNS:
        if pattern.search(text) or pattern.search(upper):
            return code
    for pattern, code in _CODE_NAME_PATTERNS:
        if pattern.search(text):
            return code
    cleaned = re.sub(r"\s*РФ\s*$", "", upper).strip()
    return cleaned


def _code_from_tail(text: str, start: int) -> str:
    tail = text[start : start + 100]
    cut = re.search(r"[.;\n]", tail)
    if cut:
        tail = tail[: cut.start()]
    for pattern, code in _CODE_NAME_PATTERNS:
        if pattern.search(tail):
            return code
    for pattern, code in _CODE_ABBR_PATTERNS:
        if pattern.search(tail):
            return code
    return ""


def _article_numbers(raw: str) -> list[str]:
    # keep ranges explicit by expanding small ranges; large ranges kept as endpoints to avoid noise
    parts = [p.strip() for p in re.split(r"\s*(?:,|и)\s*", raw) if p.strip()]
    out: list[str] = []
    for p in parts:
        m = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", p)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if 0 <= b - a <= 20:
                out.extend(str(x) for x in range(a, b + 1))
            else:
                out.extend([str(a), str(b)])
        else:
            out.append(p.replace(" ", ""))
    return out


def parse_citations(
    text: str, *, as_of: date | None = None, context_window: int = 120
) -> list[ParsedCitation]:
    citations: list[ParsedCitation] = []
    for m in _CIT_RE.finditer(text or ""):
        code = _code_from_tail(text, m.end())
        if not code:
            # try a bit earlier window for "ст. X ГК РФ п. Y" odd forms
            code = _code_from_tail(text, m.start())
        point = m.group("point")
        part = m.group("part")
        for article in _article_numbers(m.group("article")):
            ctx_start = max(0, m.start() - context_window)
            ctx_end = min(len(text), m.end() + context_window)
            citations.append(
                ParsedCitation(
                    raw=m.group(0),
                    code=_normalize_code(code),
                    article=article,
                    part=part,
                    point=point,
                    start=m.start(),
                    end=m.end(),
                    as_of=as_of,
                    context=(text[ctx_start:ctx_end] if text else ""),
                )
            )
    # de-dup preserving order
    seen: set[tuple[Any, ...]] = set()
    uniq: list[ParsedCitation] = []
    for c in citations:
        k = c.key() + (c.start, c.end)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(c)
    return uniq


def classify_issues(citation: ParsedCitation, *, section: str = "") -> list[str]:
    tags: list[str] = []
    hay = f"{section} {citation.context} {citation.raw}".lower()
    for tag, kws in _ISSUE_KEYWORDS:
        if any(kw in hay for kw in kws):
            tags.append(tag)
    if not tags:
        # fallback by code
        if citation.code in {"ГПК", "АПК", "КАС", "УПК"}:
            tags.append("procedure")
        elif citation.code in {"ГК", "НК", "ЖК", "СК", "ТК", "ЗК"}:
            tags.append("substantive_law")
        else:
            tags.append("general_legal_reference")
    return tags


def process_gate(citation: ParsedCitation, case_jurisdiction: str | None) -> tuple[str, list[str]]:
    reasons: list[str] = []
    j = (case_jurisdiction or "").strip().lower()
    if not j or not citation.code:
        return "insufficient_context", ["case jurisdiction or code unknown"]
    foreign = _FOREIGN_BY_JURISDICTION.get(j)
    expected = _PROCESS_CODES.get(j)
    if citation.code in {"ГПК", "АПК"}:
        if foreign and citation.code in foreign:
            reasons.append(
                f"process mismatch: case={j}, cited={citation.code}, expected={expected}"
            )
            return "mismatch", reasons
        if expected and citation.code == expected:
            return "ok", reasons
    return "ok", reasons


def _nli_support_status(thesis: str, provision_text: str, *, settings: Settings) -> tuple[str, str]:
    if not getattr(settings, "legal_nli_enabled", False):
        return "insufficient_context", "nli_disabled"
    # Stage 3.x: include NLI only when enabled and a local model is available.
    # No local NLI backend is wired yet, so retain an honest deterministic fallback.
    _ = (thesis, provision_text)
    return "insufficient_context", "nli_local_model_unavailable"


def evaluate_citation(
    citation: ParsedCitation,
    *,
    resolver: EditionResolver,
    case_jurisdiction: str | None,
    section: str = "",
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
) -> CitationVerdict:
    cfg = settings or get_settings()
    tags = classify_issues(citation, section=section)
    process_status, process_reasons = process_gate(citation, case_jurisdiction)

    reasons: list[str] = []
    provenance: dict[str, Any] = {}

    if not citation.code or not citation.article:
        return CitationVerdict(
            citation=citation,
            existence_status="unknown",
            edition_status="not_applicable",
            applicability_status="insufficient_context",
            support_status="insufficient_context",
            coverage_status="not_applicable",
            process_status=process_status,
            issue_tags=tags,
            verdict="needs_review",
            reasons=["citation incomplete (code/article missing)"],
            provenance={},
        )

    resolution = resolver.resolve_sync(
        citation.code,
        citation.article,
        as_of=citation.as_of,
        part=citation.part,
        point=citation.point,
    )
    hit = resolution.provision
    provenance = {
        "resolution_status": resolution.status,
        "history_available": resolution.history_available,
        "limitations": list(resolution.limitations),
        "details": dict(resolution.details),
    }
    if hit:
        provenance.update(
            {
                "source_name": hit.source_name,
                "source_status": hit.source_status,
                "consolidation_status": hit.consolidation_status,
                "effective_from": hit.effective_from.isoformat() if hit.effective_from else None,
                "effective_to": hit.effective_to.isoformat() if hit.effective_to else None,
                "snapshot_id": (hit.metadata or {}).get("snapshot_id"),
            }
        )
        hmeta = hit.metadata or {}
        if hmeta.get("history_variants"):
            # expose compact history variant info (rdk/date/hash) for audit/traceability
            provenance["history_variants"] = hmeta.get("history_variants")
            provenance["history_variants_count"] = hmeta.get("history_variants_count")
            provenance["history_variants_available"] = True
        if hmeta.get("selected_variant"):
            provenance["selected_variant"] = hmeta.get("selected_variant")

    existence_status = "exists" if hit is not None else "missing"
    edition_status = resolution.status if hit is not None else "not_applicable"

    # Issue↔norm domain mapping (heuristic, explainable)
    expected_domains = sorted(
        {code for tag in tags for code in ISSUE_NORM_DOMAINS.get(tag, set()) if code}
    )
    norm_domain_match = bool(citation.code) and (
        not expected_domains or citation.code in expected_domains
    )
    provenance["expected_norm_domains"] = expected_domains
    provenance["norm_domain_match"] = norm_domain_match
    if expected_domains and citation.code and not norm_domain_match:
        reasons.append(
            f"issue_norm_mapping: cited code {citation.code} "
            f"outside expected domains {expected_domains}"
        )

    # Bind to traceable case evidence/ledger context (Stage 4, additive, honest)
    trace_evidence_refs: list[dict[str, Any]] = []
    if trace_context and isinstance(trace_context, dict):
        # link evidence spans/facts loosely by issue tags and presence of trace
        spans = (trace_context.get("evidence_spans") or [])[:10]
        facts = trace_context.get("facts") or []
        amounts = (trace_context.get("amount_ledger") or {}).get("items") or []
        issue_set = set(tags)
        if "state_fee_costs" in issue_set or "contract_obligation" in issue_set:
            for it in amounts[:10]:
                trace_evidence_refs.append(
                    {
                        "kind": "amount_item",
                        "amount_item_id": it.get("amount_item_id"),
                        "amount_type": it.get("amount_type"),
                        "status": it.get("status"),
                        "has_trace": it.get("has_trace"),
                        "conflict": it.get("conflict"),
                        "evidence_span_ids": it.get("evidence_span_ids", []),
                    }
                )
        for f in facts[:10]:
            if f.get("fact_type") in {
                "claim",
                "amount",
                "payment",
                "obligation",
                "court_fee",
                "costs",
            } or f.get("evidence_span_ids"):
                trace_evidence_refs.append(
                    {
                        "kind": "fact",
                        "fact_id": f.get("fact_id"),
                        "fact_type": f.get("fact_type"),
                        "status": f.get("status"),
                        "evidence_span_ids": f.get("evidence_span_ids", []),
                    }
                )
        for s in spans[:5]:
            trace_evidence_refs.append(
                {
                    "kind": "evidence_span",
                    "evidence_span_id": s.get("evidence_span_id"),
                    "document_id": s.get("document_id"),
                    "page_number": s.get("page_number"),
                    "status": s.get("status"),
                }
            )
        provenance["trace_context"] = {
            "traceable": bool((trace_context.get("provenance") or {}).get("traceable")),
            "spans_count": (trace_context.get("provenance") or {}).get("spans_count", 0),
            "facts_count": (trace_context.get("provenance") or {}).get("facts_count", 0),
            "amount_items_count": (trace_context.get("provenance") or {}).get(
                "amount_items_count", 0
            ),
            "amount_conflicts": bool(
                (trace_context.get("amount_conflicts") or {}).get("has_conflicts")
            ),
        }
        if trace_evidence_refs:
            provenance["linked_trace_refs"] = trace_evidence_refs[:12]
        elif not (trace_context.get("provenance") or {}).get("traceable"):
            reasons.append("no traceable case evidence/ledger linked for this citation context")

    # Applicability/support/coverage are intentionally conservative/honest.
    if existence_status == "missing":
        applicability_status = "not_applicable"
        support_status = "insufficient_context"
        coverage_status = "missing"
        reasons.append("provision not found in available legal sources")
    else:
        # Applicability requires a verified edition/history and issue mapping;
        # lexical citation matching alone is insufficient.
        if resolution.status == "resolved" and process_status == "ok" and norm_domain_match:
            applicability_status = "likely_applicable"
        elif process_status == "mismatch":
            applicability_status = "not_applicable"
            reasons.extend(process_reasons)
        else:
            applicability_status = "insufficient_context"
            reasons.extend(process_reasons)
            if resolution.status in {"edition_unverified", "date_unresolved"}:
                reasons.append(f"edition not verified for as_of ({resolution.status})")
            if expected_domains and not norm_domain_match:
                reasons.append("norm may be weakly related to classified issue (domain mismatch)")

        support_text = hit.text if hit else ""
        support_status, nli_reason = _nli_support_status(
            citation.context or citation.raw, support_text, settings=cfg
        )
        if support_status == "insufficient_context":
            reasons.append(f"support check: {nli_reason}")
            if not support_text:
                reasons.append("provision text unavailable in local source")

        # coverage: heuristic issue-mapped estimate (not a proof of completeness)
        if applicability_status == "not_applicable":
            coverage_status = "not_applicable"
        elif (
            applicability_status in {"applicable", "likely_applicable"}
            and support_status == "supported"
            and edition_status == "resolved"
            and norm_domain_match
        ):
            coverage_status = "covered"
        elif applicability_status in {"applicable", "likely_applicable"} and norm_domain_match:
            coverage_status = "partial"
        else:
            coverage_status = "partial"
        # fail-closed hints from traceable ledger conflicts/untraced evidence for amount/cost issues
        if trace_context and isinstance(trace_context, dict):
            has_amt_conf = bool((trace_context.get("amount_conflicts") or {}).get("has_conflicts"))
            has_untraced = bool((trace_context.get("provenance") or {}).get("has_untraced_amounts"))
            if ("state_fee_costs" in set(tags) or "contract_obligation" in set(tags)) and (
                has_amt_conf or has_untraced
            ):
                if support_status != "contradicted":
                    support_status = "insufficient_context"
                if coverage_status == "covered":
                    coverage_status = "partial"
                if has_amt_conf:
                    reasons.append(
                        "traceable amount ledger has conflicts; support/coverage require review"
                    )
                if has_untraced:
                    reasons.append("some ledger amounts lack traceable evidence spans")
        reasons.append(
            "coverage check heuristic (issue↔norm mapped), not proof of full legal coverage"
        )

    # Fail on hard negatives; otherwise require review unless every check is clear.
    if existence_status == "missing" or process_status == "mismatch":
        verdict = "fail"
    elif (
        applicability_status == "likely_applicable"
        and support_status == "supported"
        and edition_status == "resolved"
    ):
        verdict = "pass"
    else:
        verdict = "needs_review"

    return CitationVerdict(
        citation=citation,
        existence_status=existence_status,
        edition_status=edition_status,
        applicability_status=applicability_status,
        support_status=support_status,
        coverage_status=coverage_status,
        process_status=process_status,
        issue_tags=tags,
        verdict=verdict,
        reasons=reasons,
        provenance=provenance,
    )


def _compute_issue_coverage(verdicts: list[CitationVerdict]) -> dict[str, Any]:
    by_issue: dict[str, list[CitationVerdict]] = {}
    for v in verdicts:
        for tag in v.issue_tags or ["general_legal_reference"]:
            by_issue.setdefault(tag, []).append(v)

    issue_coverage: dict[str, Any] = {}
    for tag, items in sorted(by_issue.items()):
        domains = sorted({c for c in ISSUE_NORM_DOMAINS.get(tag, set()) if c})
        cited_codes = sorted({v.citation.code for v in items if v.citation.code})
        matching = [v for v in items if (v.provenance or {}).get("norm_domain_match", True)]
        existing = [
            v for v in matching if v.existence_status == "exists" and v.process_status != "mismatch"
        ]
        strong = [
            v for v in existing if v.applicability_status in {"applicable", "likely_applicable"}
        ]
        covered = [v for v in strong if v.coverage_status == "covered"]
        missing_like = [
            v for v in items if v.existence_status == "missing" or v.process_status == "mismatch"
        ]

        if covered:
            status = "covered"
        elif strong or existing:
            status = "partial"
        elif items and all(
            v.existence_status == "missing" or v.process_status == "mismatch" for v in items
        ):
            status = "missing"
        elif items:
            status = "insufficient_context"
        else:
            status = "missing"

        issue_coverage[tag] = {
            "status": status,
            "expected_norm_domains": domains,
            "cited_codes": cited_codes,
            "citations_total": len(items),
            "existing_norms": len(existing),
            "domain_matched_norms": len(matching),
            "applicable_or_likely": len(strong),
            "missing_or_mismatch": len(missing_like),
            "notes": (
                "Heuristic issue↔norm mapping based on cited provisions and local "
                "snapshot/registry resolution; not proof of complete legal coverage."
            ),
        }
    return {
        "by_issue": issue_coverage,
        "issues_detected": sorted(by_issue.keys()),
        "mapping_mode": "heuristic_code_domain_v1",
        "honest": True,
    }


def _build_summary(verdicts: list[CitationVerdict]) -> dict[str, Any]:
    return {
        "total": len(verdicts),
        "pass": sum(1 for v in verdicts if v.verdict == "pass"),
        "needs_review": sum(1 for v in verdicts if v.verdict == "needs_review"),
        "fail": sum(1 for v in verdicts if v.verdict == "fail"),
        "edition_unverified": sum(1 for v in verdicts if v.edition_status == "edition_unverified"),
        "date_unresolved": sum(1 for v in verdicts if v.edition_status == "date_unresolved"),
        "insufficient_context": sum(
            1
            for v in verdicts
            if "insufficient_context"
            in {v.applicability_status, v.support_status, v.coverage_status}
        ),
        "process_mismatch": sum(1 for v in verdicts if v.process_status == "mismatch"),
        "coverage": {
            "covered": sum(1 for v in verdicts if v.coverage_status == "covered"),
            "partial": sum(1 for v in verdicts if v.coverage_status == "partial"),
            "missing": sum(1 for v in verdicts if v.coverage_status == "missing"),
            "not_applicable": sum(1 for v in verdicts if v.coverage_status == "not_applicable"),
        },
    }


async def build_legal_audit_report(
    text: str,
    *,
    as_of: date | None = None,
    case_jurisdiction: str | None = None,
    section: str = "",
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build structured legal audit report for a text block (deterministic + resolver-backed)."""
    cfg = settings or get_settings()
    if not getattr(cfg, "legal_verification_enabled", False):
        return {"enabled": False, "citations": [], "summary": {"total": 0}}

    adapter = await get_default_legal_adapter()
    resolver = EditionResolver(adapter)
    snapshot_meta = {}
    try:
        if hasattr(adapter, "get_source_metadata"):
            snapshot_meta = await adapter.get_source_metadata()
        if (
            hasattr(adapter, "db")
            and hasattr(adapter.db, "latest_snapshot_meta_sync")
            and not snapshot_meta.get("snapshot_id")
        ):
            snapshot_meta = adapter.db.latest_snapshot_meta_sync(provider="local") or snapshot_meta
    except Exception:
        snapshot_meta = {}
    citations = parse_citations(text, as_of=as_of)
    verdicts = []
    for c in citations:
        citation_as_of = c.as_of
        as_of_decision = None
        if citation_as_of is None:
            from app.verification.norm_date import resolve_norm_as_of_from_trace

            norm_ref = f"ст. {c.article} {c.code}".strip()
            as_of_decision = resolve_norm_as_of_from_trace(norm_ref, trace_context)
            citation_as_of = as_of_decision.as_of
            c = ParsedCitation(
                raw=c.raw,
                code=c.code,
                article=c.article,
                part=c.part,
                point=c.point,
                paragraph=c.paragraph,
                start=c.start,
                end=c.end,
                as_of=citation_as_of,
                context=c.context,
            )
        verdict = evaluate_citation(
            c,
            resolver=resolver,
            case_jurisdiction=case_jurisdiction,
            section=section,
            settings=cfg,
            trace_context=trace_context,
        )
        # Явный fail-closed маркер для нерешённой даты/редакции (п.16 ТЗ).
        # Включаем только когда есть trace_context/явный контекст, чтобы не ломать
        # legacy-вызовы без контекста дела.
        if (
            as_of_decision is not None
            and as_of_decision.as_of is None
            and (trace_context is not None or as_of is not None)
        ):
            verdict.reasons.append(
                "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена "
                f"(norm={c.code} ст.{c.article}, kind={as_of_decision.kind}, "
                f"reason={as_of_decision.reason})"
            )
            verdict.provenance["norm_as_of"] = {
                "status": as_of_decision.status,
                "kind": as_of_decision.kind,
                "source": as_of_decision.source,
                "reason": as_of_decision.reason,
                "candidates": list(as_of_decision.candidates),
            }
            if verdict.verdict == "pass":
                verdict.verdict = "needs_review"
        elif as_of_decision is not None and as_of_decision.as_of is not None:
            verdict.provenance["norm_as_of"] = {
                "status": as_of_decision.status,
                "kind": as_of_decision.kind,
                "source": as_of_decision.source,
                "reason": as_of_decision.reason,
                "as_of": as_of_decision.as_of.isoformat(),
            }
        verdicts.append(verdict)

    summary = _build_summary(verdicts)
    snapshot_meta = {}
    try:
        if hasattr(adapter, "db") and hasattr(adapter.db, "latest_snapshot_meta_sync"):
            snapshot_meta = adapter.db.latest_snapshot_meta_sync(provider="local") or {}
    except Exception:
        snapshot_meta = {}
    fail_closed = {
        "needs_review": any(
            v.verdict in {"needs_review", "fail"}
            or v.existence_status == "missing"
            or v.process_status == "mismatch"
            or v.edition_status in {"edition_unverified", "date_unresolved", "source_conflict"}
            for v in verdicts
        ),
        "has_blocking": any(
            v.verdict == "fail"
            or v.existence_status == "missing"
            or v.process_status == "mismatch"
            or v.edition_status == "source_conflict"
            for v in verdicts
        ),
        "blocking_reasons": sorted(
            {
                r
                for v in verdicts
                for r in v.reasons
                if v.verdict == "fail"
                or v.existence_status == "missing"
                or v.process_status == "mismatch"
            }
        ),
    }
    return {
        "enabled": True,
        "as_of": as_of.isoformat() if as_of else None,
        "case_jurisdiction": case_jurisdiction,
        "section": section,
        "summary": summary,
        "fail_closed": fail_closed,
        "trace_context": {
            "provided": bool(trace_context),
            "provenance": (trace_context or {}).get("provenance", {})
            if isinstance(trace_context, dict)
            else {},
            "amount_conflicts": (trace_context or {}).get("amount_conflicts", {})
            if isinstance(trace_context, dict)
            else {},
        },
        "snapshot": {
            "snapshot_id": snapshot_meta.get("snapshot_id"),
            "manifest_hash": snapshot_meta.get("manifest_hash"),
            "provider": snapshot_meta.get("provider"),
            "coverage_stats": snapshot_meta.get("coverage_stats"),
            "limitations": snapshot_meta.get("limitations", []),
        },
        "issue_coverage": _compute_issue_coverage(verdicts),
        "issue_norm_mapping": {k: sorted(v) for k, v in ISSUE_NORM_DOMAINS.items()},
        "citations": [v.to_dict() for v in verdicts],
        "nli": {
            "enabled": bool(getattr(cfg, "legal_nli_enabled", False)),
            "mode": "local_model_required_when_enabled",
            "status": "insufficient_context_if_unavailable",
        },
    }


def build_legal_audit_report_sync(
    text: str,
    *,
    as_of: date | None = None,
    case_jurisdiction: str | None = None,
    section: str = "",
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    if not getattr(cfg, "legal_verification_enabled", False):
        return {"enabled": False, "citations": [], "summary": {"total": 0}}
    adapter = LocalLegalAdapter(cfg.laws_dir)
    resolver = EditionResolver(adapter)
    citations = parse_citations(text, as_of=as_of)
    verdicts = []
    for c in citations:
        citation_as_of = c.as_of
        as_of_decision = None
        if citation_as_of is None:
            from app.verification.norm_date import resolve_norm_as_of_from_trace

            norm_ref = f"ст. {c.article} {c.code}".strip()
            as_of_decision = resolve_norm_as_of_from_trace(norm_ref, trace_context)
            citation_as_of = as_of_decision.as_of
            c = ParsedCitation(
                raw=c.raw,
                code=c.code,
                article=c.article,
                part=c.part,
                point=c.point,
                paragraph=c.paragraph,
                start=c.start,
                end=c.end,
                as_of=citation_as_of,
                context=c.context,
            )
        verdict = evaluate_citation(
            c,
            resolver=resolver,
            case_jurisdiction=case_jurisdiction,
            section=section,
            settings=cfg,
            trace_context=trace_context,
        )
        # Явный fail-closed маркер для нерешённой даты/редакции (п.16 ТЗ).
        # Включаем только когда есть trace_context/явный контекст, чтобы не ломать
        # legacy-вызовы без контекста дела.
        if (
            as_of_decision is not None
            and as_of_decision.as_of is None
            and (trace_context is not None or as_of is not None)
        ):
            verdict.reasons.append(
                "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена "
                f"(norm={c.code} ст.{c.article}, kind={as_of_decision.kind}, "
                f"reason={as_of_decision.reason})"
            )
            verdict.provenance["norm_as_of"] = {
                "status": as_of_decision.status,
                "kind": as_of_decision.kind,
                "source": as_of_decision.source,
                "reason": as_of_decision.reason,
                "candidates": list(as_of_decision.candidates),
            }
            if verdict.verdict == "pass":
                verdict.verdict = "needs_review"
        elif as_of_decision is not None and as_of_decision.as_of is not None:
            verdict.provenance["norm_as_of"] = {
                "status": as_of_decision.status,
                "kind": as_of_decision.kind,
                "source": as_of_decision.source,
                "reason": as_of_decision.reason,
                "as_of": as_of_decision.as_of.isoformat(),
            }
        verdicts.append(verdict)
    summary = _build_summary(verdicts)
    snapshot_meta = {}
    try:
        if hasattr(adapter, "db") and hasattr(adapter.db, "latest_snapshot_meta_sync"):
            snapshot_meta = adapter.db.latest_snapshot_meta_sync(provider="local") or {}
    except Exception:
        snapshot_meta = {}
    fail_closed = {
        "needs_review": any(
            v.verdict in {"needs_review", "fail"}
            or v.existence_status == "missing"
            or v.process_status == "mismatch"
            or v.edition_status in {"edition_unverified", "date_unresolved", "source_conflict"}
            for v in verdicts
        ),
        "has_blocking": any(
            v.verdict == "fail"
            or v.existence_status == "missing"
            or v.process_status == "mismatch"
            or v.edition_status == "source_conflict"
            for v in verdicts
        ),
        "blocking_reasons": sorted(
            {
                r
                for v in verdicts
                for r in v.reasons
                if v.verdict == "fail"
                or v.existence_status == "missing"
                or v.process_status == "mismatch"
            }
        ),
    }
    return {
        "enabled": True,
        "as_of": as_of.isoformat() if as_of else None,
        "case_jurisdiction": case_jurisdiction,
        "section": section,
        "summary": summary,
        "fail_closed": fail_closed,
        "trace_context": {
            "provided": bool(trace_context),
            "provenance": (trace_context or {}).get("provenance", {})
            if isinstance(trace_context, dict)
            else {},
            "amount_conflicts": (trace_context or {}).get("amount_conflicts", {})
            if isinstance(trace_context, dict)
            else {},
        },
        "snapshot": {
            "snapshot_id": snapshot_meta.get("snapshot_id"),
            "manifest_hash": snapshot_meta.get("manifest_hash"),
            "provider": snapshot_meta.get("provider"),
            "coverage_stats": snapshot_meta.get("coverage_stats"),
            "limitations": snapshot_meta.get("limitations", []),
        },
        "issue_coverage": _compute_issue_coverage(verdicts),
        "issue_norm_mapping": {k: sorted(v) for k, v in ISSUE_NORM_DOMAINS.items()},
        "citations": [v.to_dict() for v in verdicts],
        "nli": {
            "enabled": bool(getattr(cfg, "legal_nli_enabled", False)),
            "mode": "local_model_required_when_enabled",
            "status": "insufficient_context_if_unavailable",
        },
    }
