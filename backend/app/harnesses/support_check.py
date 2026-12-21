"""Claim support check: deterministic rules + optional local NLI backend.

Answers: does the evidence actually support the claim/тhesis?

Deterministic rules (always available, local):
- content-token coverage (stemmed) of thesis by evidence;
- numeric/date literals in the thesis must appear in the evidence;
- negation mismatch with high overlap -> `contradicted`.

Optional NLI backend (local model):
- if provided, its entailment/contradiction labels take precedence above a score
  threshold; otherwise the deterministic result is used.

This is a SIGNAL, not a legal determination and not `verified`. Missing evidence
yields `insufficient_context`, never `supported`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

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
_ENDINGS: tuple[str, ...] = (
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
)
_ENDINGS = tuple(sorted(_ENDINGS, key=len, reverse=True))
_NEG = (
    "не ",
    "нет ",
    "нельзя",
    "запрещ",
    "отсутств",
    "недопустим",
    "неправомерн",
    "не обязан",
    "не подлежит",
)
_NUM_RE = re.compile(r"\d[\d\s\u00a0]*(?:[.,]\d+)?")
_DATE_RE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")


class NLIBackend(Protocol):
    def predict(self, premise: str, hypothesis: str) -> dict[str, Any]: ...


@dataclass(slots=True)
class SupportResult:
    status: str  # supported | contradicted | insufficient_context | not_applicable
    score: float = 0.0
    method: str = "deterministic"
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "score": round(float(self.score), 4),
            "method": self.method,
            "reasons": list(self.reasons),
            "details": dict(self.details),
        }


def _stem(w: str) -> str:
    w = (w or "").lower().replace("ё", "е")
    for end in _ENDINGS:
        if len(w) - len(end) >= 4 and w.endswith(end):
            return w[: -len(end)]
    return w


def _tokens(s: str) -> list[str]:
    return [_stem(w) for w in _TOKEN_RE.findall((s or "").lower()) if len(w) > 2 and w not in _STOP]


def _numbers(s: str) -> set[str]:
    out = {re.sub(r"\s+", "", m.group(0)) for m in _NUM_RE.finditer(s or "")}
    out |= set(_DATE_RE.findall(s or ""))
    return {x for x in out if x}


def _has_negation(s: str) -> bool:
    low = (s or "").lower()
    return any(n in low for n in _NEG)


def check_support(thesis: str, evidence: str, *, nli: NLIBackend | None = None) -> SupportResult:
    """Check whether `evidence` supports `thesis`. Deterministic; optional NLI refines."""
    thesis = (thesis or "").strip()
    evidence = (evidence or "").strip()
    if not thesis:
        return SupportResult(status="not_applicable", reasons=["empty thesis"])
    if not evidence:
        return SupportResult(status="insufficient_context", reasons=["no evidence provided"])

    t_tokens = _tokens(thesis)
    e_tokens = set(_tokens(evidence))
    details: dict[str, Any] = {}
    method = "deterministic"

    # Optional NLI refinement first (can judge short theses too).
    if nli is not None:
        try:
            pred = nli.predict(evidence, thesis) or {}
            label = str(pred.get("label", "")).lower()
            score = float(pred.get("score", 0.0) or 0.0)
            details["nli"] = {"label": label, "score": score}
            if label in {"entailment", "entailed", "supported"} and score >= 0.6:
                return SupportResult(
                    status="supported",
                    score=score,
                    method="nli",
                    reasons=["nli entailment"],
                    details=details,
                )
            if label in {"contradiction", "contradicted"} and score >= 0.6:
                return SupportResult(
                    status="contradicted",
                    score=score,
                    method="nli",
                    reasons=["nli contradiction"],
                    details=details,
                )
            method = "nli+deterministic"
        except Exception as exc:  # noqa: BLE001
            details["nli_error"] = f"{type(exc).__name__}: {exc}"
            method = "deterministic"

    if len(t_tokens) < 4:
        return SupportResult(
            status="insufficient_context",
            method=method,
            reasons=["thesis too short to judge"],
            details=details,
        )

    covered = sum(1 for w in t_tokens if w in e_tokens)
    coverage = covered / max(1, len(t_tokens))
    details.update(
        {"coverage": round(coverage, 4), "thesis_tokens": len(t_tokens), "covered": covered}
    )

    t_nums = _numbers(thesis)
    e_nums = _numbers(evidence)
    missing_numbers = sorted(x for x in t_nums if x not in e_nums)
    details["missing_numbers"] = missing_numbers

    neg_t = _has_negation(thesis)
    neg_e = _has_negation(evidence)

    # Negation mismatch is only a contradiction when the texts are near-identical
    # (a short explicit claim), not merely because one long document contains "не".
    t_set, e_set = set(t_tokens), e_tokens
    union = t_set | e_set
    jaccard = (len(t_set & e_set) / len(union)) if union else 0.0
    short_evidence = len(e_tokens) <= max(20, 2 * len(t_set))
    details["jaccard"] = round(jaccard, 4)
    if (
        coverage >= 0.6
        and neg_t != neg_e
        and (jaccard >= 0.7 or (coverage >= 0.85 and short_evidence))
    ):
        return SupportResult(
            status="contradicted",
            score=coverage,
            method=method,
            reasons=["negation mismatch between near-identical thesis and evidence"],
            details=details,
        )

    if missing_numbers:
        return SupportResult(
            status="insufficient_context",
            score=coverage,
            method=method,
            reasons=[f"thesis numbers/dates not found in evidence: {missing_numbers[:5]}"],
            details=details,
        )

    if coverage >= 0.65:
        return SupportResult(
            status="supported",
            score=coverage,
            method=method,
            reasons=["substantive token coverage"],
            details=details,
        )
    return SupportResult(
        status="insufficient_context",
        score=coverage,
        method=method,
        reasons=[f"low coverage {coverage:.2f}"],
        details=details,
    )


def check_claims(
    text: str, documents: dict[str, str] | None = None, *, nli: NLIBackend | None = None
) -> dict[str, Any]:
    """Split a text into claims and check each against concatenated evidence documents."""
    try:
        from app.verification.claims import split_claims

        claims = split_claims(text or "")
    except Exception:  # noqa: BLE001
        claims = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if len(s.strip()) >= 40]
    evidence = "\n".join((documents or {}).values()).strip()
    results = []
    for c in claims:
        r = check_support(c, evidence, nli=nli)
        results.append({"claim": c[:300], **r.to_dict()})
    statuses = [r["status"] for r in results]
    return {
        "claims": results,
        "claims_total": len(results),
        "supported": statuses.count("supported"),
        "contradicted": statuses.count("contradicted"),
        "insufficient_context": statuses.count("insufficient_context"),
        "not_applicable": statuses.count("not_applicable"),
        "nli_available": nli is not None,
        "note": "claim-support signals; not verified law",
    }
