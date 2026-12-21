"""Deterministic contradiction detector (Phase 5).

Pure functions only: no DB, no LLM, no network. The detector compares
already-extracted facts/events/evidence and emits reviewable contradiction
candidates with explicit anchors.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

CONTRADICTION_TYPES: tuple[str, ...] = (
    "DIRECT",
    "TEMPORAL",
    "QUANTITATIVE",
    "ROLE",
    "ATTRIBUTIVE",
    "LEGAL_REFERENCE",
    "NORMATIVE",
)

DEFAULT_STATUS = "candidate"
DEFAULT_CONFIDENCE = 0.7
_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s\-./]+", flags=re.UNICODE)


class FactLike(Protocol):
    id: Any
    case_id: Any
    fact_type: str
    normalized_value: dict[str, Any]
    party_role: str | None
    event_date: date | None
    status: str
    confidence: float | None
    source: str | None
    evidence_span_ids: list[Any]
    legacy_source: dict[str, Any]
    metadata_json: dict[str, Any]


class EventLike(Protocol):
    id: Any
    case_id: Any
    event_type: str
    title: str
    normalized_summary: str
    status: str
    confidence: float | None
    primary_date: date | None
    primary_amount_minor_units: int | None
    primary_currency: str | None
    location_text: str | None
    participant_ids: list[Any]
    attributes_json: dict[str, Any]


class EvidenceLike(Protocol):
    id: Any
    case_id: Any
    document_id: Any
    quote: str
    source_ref: str
    page_number: int | None
    metadata_json: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ContradictionCandidate:
    """Deterministic contradiction candidate.

    The shape is aligned with DISPUTE_MODEL (Phase 1, D3) but kept lightweight
    so it can be used before ORM persistence lands.
    """

    contradiction_key: str
    case_id: str
    relation_type: str
    detection_method: str
    status: str
    confidence: float
    fact_id_a: str | None
    fact_id_b: str | None
    evidence_id_a: str | None
    evidence_id_b: str | None
    event_id_a: str | None
    event_id_b: str | None
    explanation_human: str
    review_required: bool = True
    source_a_ref: dict[str, Any] = field(default_factory=dict)
    source_b_ref: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contradiction_key": self.contradiction_key,
            "case_id": self.case_id,
            "relation_type": self.relation_type,
            "detection_method": self.detection_method,
            "status": self.status,
            "confidence": self.confidence,
            "fact_id_a": self.fact_id_a,
            "fact_id_b": self.fact_id_b,
            "evidence_id_a": self.evidence_id_a,
            "evidence_id_b": self.evidence_id_b,
            "event_id_a": self.event_id_a,
            "event_id_b": self.event_id_b,
            "explanation_human": self.explanation_human,
            "review_required": self.review_required,
            "source_a_ref": dict(self.source_a_ref),
            "source_b_ref": dict(self.source_b_ref),
            "metadata": dict(self.metadata),
        }


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    normalized = value.replace("ё", "е").replace("Ё", "Е").casefold().strip()
    normalized = _PUNCT_RE.sub(" ", normalized)
    normalized = _SPACE_RE.sub(" ", normalized).strip()
    return normalized


def _norm_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _case_id(value: Any) -> str:
    return _norm_id(getattr(value, "case_id", None)) or ""


def _fact_anchors(fact: Any) -> list[str]:
    anchors: list[str] = []
    for raw in _as_list(getattr(fact, "evidence_span_ids", None)):
        anchor = _norm_id(raw)
        if anchor and anchor not in anchors:
            anchors.append(anchor)
    meta = _as_dict(getattr(fact, "metadata_json", None))
    for key in ("evidence_span_id", "source_span_id", "anchor_id"):
        anchor = _norm_id(meta.get(key))
        if anchor and anchor not in anchors:
            anchors.append(anchor)
    legacy = _as_dict(getattr(fact, "legacy_source", None))
    for key in ("evidence_span_id", "span_id", "source_ref"):
        anchor = _norm_id(legacy.get(key))
        if anchor and anchor not in anchors:
            anchors.append(anchor)
    # source_ref is a weak anchor but better than nothing only when paired with document/span;
    # keep evidence anchors only to satisfy "no contradiction without two sources/anchors".
    return anchors


def _event_anchors(event: Any) -> list[str]:
    anchors: list[str] = []
    attrs = _as_dict(getattr(event, "attributes_json", None))
    for key in ("evidence_span_ids", "evidence_ids", "source_evidence_ids"):
        for raw in _as_list(attrs.get(key)):
            anchor = _norm_id(raw)
            if anchor and anchor not in anchors:
                anchors.append(anchor)
    for key in ("evidence_span_id", "source_evidence_id", "primary_evidence_span_id"):
        anchor = _norm_id(attrs.get(key))
        if anchor and anchor not in anchors:
            anchors.append(anchor)
    return anchors


def _evidence_anchor(evidence: Any) -> str | None:
    anchor = _norm_id(getattr(evidence, "id", None))
    if anchor:
        return anchor
    meta = _as_dict(getattr(evidence, "metadata_json", None))
    return _norm_id(meta.get("span_id"))


def _has_anchor_pair(left: Sequence[str], right: Sequence[str]) -> bool:
    return bool(left) and bool(right)


def _stable_key(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return digest


def _contradiction_key(case_id: str, relation_type: str, method: str, *parts: Any) -> str:
    base = _stable_key(case_id, relation_type, method, *parts)
    return f"ctr:{case_id}:{relation_type.lower()}:{method}:{base}"


def _date_value(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def _amount_minor_units_from_fact(fact: Any) -> int | None:
    nv = _as_dict(getattr(fact, "normalized_value", None))
    meta = _as_dict(getattr(fact, "metadata_json", None))
    legacy = _as_dict(getattr(fact, "legacy_source", None))
    for source in (nv, meta, legacy):
        for key in ("amount_minor_units", "value_minor_units", "minor_units"):
            raw = source.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool):
                return raw
            if isinstance(raw, str) and raw.strip().lstrip("-").isdigit():
                return int(raw.strip())
        for key in ("amount", "sum", "total", "value_amount"):
            raw = source.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool):
                # ambiguous integer: major units only when money context is explicit
                if key == "amount" and not _looks_like_amount_fact(fact):
                    continue
                return raw * 100
            if isinstance(raw, float) and raw.is_integer():
                return int(raw) * 100
            if isinstance(raw, str):
                m = re.search(r"(?<!\d)(\d[\d\s\u00a0]*)(?:[.,](\d{1,2}))?(?!\d)", raw)
                if m:
                    whole = int(m.group(1).replace(" ", "").replace("\u00a0", ""))
                    frac = int((m.group(2) or "0").ljust(2, "0")[:2])
                    return whole * 100 + frac
    return None


def _looks_like_amount_fact(fact: Any) -> bool:
    fact_type = _clean_text(getattr(fact, "fact_type", ""))
    if any(
        token in fact_type
        for token in ("amount", "sum", "payment", "debt", "price", "cost", "refund")
    ):
        return True
    nv = _as_dict(getattr(fact, "normalized_value", None))
    return any(
        k in nv for k in ("amount", "amount_minor_units", "sum", "currency", "value_minor_units")
    )


def _currency_from_fact(fact: Any) -> str:
    for source in (
        _as_dict(getattr(fact, "normalized_value", None)),
        _as_dict(getattr(fact, "metadata_json", None)),
        _as_dict(getattr(fact, "legacy_source", None)),
    ):
        raw = _clean_text(source.get("currency") or source.get("ccy"))
        if raw:
            return raw.upper()
    return ""


def _fact_subject_key(fact: Any) -> str:
    nv = _as_dict(getattr(fact, "normalized_value", None))
    meta = _as_dict(getattr(fact, "metadata_json", None))
    # explicit stable keys first
    for source in (nv, meta, _as_dict(getattr(fact, "legacy_source", None))):
        for key in ("claim_key", "subject_key", "fact_key", "issue_key", "predicate", "subject"):
            val = _clean_text(source.get(key))
            if val:
                party = _clean_text(getattr(fact, "party_role", None))
                return f"{val}|party={party}" if party else val
    # fallback: normalized statement/text but only when non-empty and specific
    for source in (nv, meta):
        for key in ("normalized_statement", "text", "value", "description"):
            val = _clean_text(source.get(key))
            if val and len(val) >= 8:
                party = _clean_text(getattr(fact, "party_role", None))
                return f"{val}|party={party}" if party else val
    return ""


def _fact_date(fact: Any) -> date | None:
    direct = _date_value(getattr(fact, "event_date", None))
    if direct is not None:
        return direct
    nv = _as_dict(getattr(fact, "normalized_value", None))
    for key in ("event_date", "date", "factual_action_date", "primary_date"):
        parsed = _date_value(nv.get(key))
        if parsed is not None:
            return parsed
    return None


def _sorted_pair(left: Any, right: Any) -> tuple[Any, Any]:
    return (
        (left, right)
        if str(getattr(left, "id", "")) <= str(getattr(right, "id", ""))
        else (right, left)
    )


def _source_ref(obj: Any, *, kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": _norm_id(getattr(obj, "id", None)),
        "case_id": _norm_id(getattr(obj, "case_id", None)),
    }


def _detect_temporal_fact_conflicts(facts: Sequence[Any]) -> list[ContradictionCandidate]:
    out: list[ContradictionCandidate] = []
    seen: set[str] = set()
    for i, left in enumerate(facts):
        for right in facts[i + 1 :]:
            lcase, rcase = _case_id(left), _case_id(right)
            if not lcase or not rcase or lcase != rcase:
                continue  # cross-case forbidden / missing case scope
            ltype = _clean_text(getattr(left, "fact_type", ""))
            rtype = _clean_text(getattr(right, "fact_type", ""))
            if not ltype or ltype != rtype:
                continue
            lsubj = _fact_subject_key(left)
            rsubj = _fact_subject_key(right)
            if not lsubj or lsubj != rsubj:
                continue
            ldate = _fact_date(left)
            rdate = _fact_date(right)
            if ldate is None or rdate is None or ldate == rdate:
                continue
            lanchors = _fact_anchors(left)
            ranchors = _fact_anchors(right)
            if not _has_anchor_pair(lanchors, ranchors):
                continue
            left_n, right_n = _sorted_pair(left, right)
            left_n_date = _fact_date(left_n)
            right_n_date = _fact_date(right_n)
            key = _contradiction_key(
                lcase,
                "TEMPORAL",
                "rule_temporal_fact_date",
                _norm_id(getattr(left_n, "id", None)),
                _norm_id(getattr(right_n, "id", None)),
                ltype,
                lsubj,
                ldate.isoformat(),
                rdate.isoformat(),
            )
            if key in seen:
                continue
            seen.add(key)
            out.append(
                ContradictionCandidate(
                    contradiction_key=key,
                    case_id=lcase,
                    relation_type="TEMPORAL",
                    detection_method="rule_temporal_fact_date",
                    status=DEFAULT_STATUS,
                    confidence=DEFAULT_CONFIDENCE,
                    fact_id_a=_norm_id(getattr(left_n, "id", None)),
                    fact_id_b=_norm_id(getattr(right_n, "id", None)),
                    evidence_id_a=lanchors[0]
                    if str(getattr(left_n, "id", "")) == str(getattr(left, "id", ""))
                    else ranchors[0],
                    evidence_id_b=ranchors[0]
                    if str(getattr(left_n, "id", "")) == str(getattr(left, "id", ""))
                    else lanchors[0],
                    event_id_a=None,
                    event_id_b=None,
                    explanation_human=(
                        "Темпоральное противоречие: факты одного типа "
                        f"'{ltype}' по одному субъекту имеют разные даты "
                        f"({ldate.isoformat()} vs {rdate.isoformat()})."
                    ),
                    source_a_ref=_source_ref(left_n, kind="fact"),
                    source_b_ref=_source_ref(right_n, kind="fact"),
                    metadata={
                        "fact_type": ltype,
                        "subject_key": lsubj,
                        "date_a": (
                            left_n_date.isoformat() if left_n_date is not None else None
                        ),
                        "date_b": (
                            right_n_date.isoformat() if right_n_date is not None else None
                        ),
                    },
                )
            )
    return out


def _detect_quantitative_amount_conflicts(facts: Sequence[Any]) -> list[ContradictionCandidate]:
    out: list[ContradictionCandidate] = []
    seen: set[str] = set()
    for i, left in enumerate(facts):
        for right in facts[i + 1 :]:
            lcase, rcase = _case_id(left), _case_id(right)
            if not lcase or not rcase or lcase != rcase:
                continue
            if not _looks_like_amount_fact(left) or not _looks_like_amount_fact(right):
                continue
            ltype = _clean_text(getattr(left, "fact_type", ""))
            rtype = _clean_text(getattr(right, "fact_type", ""))
            if not ltype or not rtype or ltype != rtype:
                continue
            lsubj = _fact_subject_key(left)
            rsubj = _fact_subject_key(right)
            if not lsubj or lsubj != rsubj:
                continue
            lamount = _amount_minor_units_from_fact(left)
            ramount = _amount_minor_units_from_fact(right)
            if lamount is None or ramount is None or lamount == ramount:
                continue
            lcur = _currency_from_fact(left)
            rcur = _currency_from_fact(right)
            if lcur and rcur and lcur != rcur:
                # Different currencies are not an amount contradiction by themselves.
                continue
            lanchors = _fact_anchors(left)
            ranchors = _fact_anchors(right)
            if not _has_anchor_pair(lanchors, ranchors):
                continue
            left_n, right_n = _sorted_pair(left, right)
            # keep anchor mapping aligned with sorted pair
            if str(getattr(left_n, "id", "")) == str(getattr(left, "id", "")):
                left_anchor, right_anchor = lanchors[0], ranchors[0]
                amount_a, amount_b = lamount, ramount
            else:
                left_anchor, right_anchor = ranchors[0], lanchors[0]
                amount_a, amount_b = ramount, lamount
            key = _contradiction_key(
                lcase,
                "QUANTITATIVE",
                "rule_amount_conflict",
                _norm_id(getattr(left_n, "id", None)),
                _norm_id(getattr(right_n, "id", None)),
                ltype,
                lsubj,
                amount_a,
                amount_b,
                lcur or rcur,
            )
            if key in seen:
                continue
            seen.add(key)
            out.append(
                ContradictionCandidate(
                    contradiction_key=key,
                    case_id=lcase,
                    relation_type="QUANTITATIVE",
                    detection_method="rule_amount_conflict",
                    status=DEFAULT_STATUS,
                    confidence=DEFAULT_CONFIDENCE,
                    fact_id_a=_norm_id(getattr(left_n, "id", None)),
                    fact_id_b=_norm_id(getattr(right_n, "id", None)),
                    evidence_id_a=left_anchor,
                    evidence_id_b=right_anchor,
                    event_id_a=None,
                    event_id_b=None,
                    explanation_human=(
                        f"Количественное противоречие: факты типа '{ltype}' по одному субъекту "
                        f"содержат разные суммы ({amount_a} vs {amount_b} minor units)."
                    ),
                    source_a_ref=_source_ref(left_n, kind="fact"),
                    source_b_ref=_source_ref(right_n, kind="fact"),
                    metadata={
                        "fact_type": ltype,
                        "subject_key": lsubj,
                        "amount_a_minor_units": amount_a,
                        "amount_b_minor_units": amount_b,
                        "currency": lcur or rcur or None,
                    },
                )
            )
    return out


def _event_actor_set(event: Any) -> set[str]:
    actors: set[str] = set()
    attrs = _as_dict(getattr(event, "attributes_json", None))
    for key in ("actor", "actor_text", "counterparty", "counterparty_text", "participant", "party"):
        val = _clean_text(attrs.get(key))
        if val:
            actors.add(val)
    for key in ("actors", "participants", "participant_names"):
        for raw in _as_list(attrs.get(key)):
            val = _clean_text(raw)
            if val:
                actors.add(val)
    # participant_ids are identifiers, not names; use only if no text actors found.
    if not actors:
        for raw in _as_list(getattr(event, "participant_ids", None)):
            val = _clean_text(raw)
            if val:
                actors.add(f"id:{val}")
    return actors


def _event_amount(event: Any) -> int | None:
    raw = getattr(event, "primary_amount_minor_units", None)
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    attrs = _as_dict(getattr(event, "attributes_json", None))
    raw = attrs.get("amount_minor_units")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return None


def _event_date_value(event: Any) -> date | None:
    return _date_value(getattr(event, "primary_date", None))


def _detect_event_actor_conflicts(events: Sequence[Any]) -> list[ContradictionCandidate]:
    out: list[ContradictionCandidate] = []
    seen: set[str] = set()
    for i, left in enumerate(events):
        for right in events[i + 1 :]:
            lcase, rcase = _case_id(left), _case_id(right)
            if not lcase or not rcase or lcase != rcase:
                continue
            ltype = _clean_text(getattr(left, "event_type", ""))
            rtype = _clean_text(getattr(right, "event_type", ""))
            if not ltype or ltype != rtype:
                continue
            ldate = _event_date_value(left)
            rdate = _event_date_value(right)
            if ldate is None or rdate is None or ldate != rdate:
                continue
            lamount = _event_amount(left)
            ramount = _event_amount(right)
            if lamount is not None and ramount is not None and lamount != ramount:
                continue
            lactors = _event_actor_set(left)
            ractors = _event_actor_set(right)
            if not lactors or not ractors:
                continue
            if lactors == ractors:
                continue
            # False-positive guard: disjoint actors only.
            # Partial overlap may mean incomplete extraction.
            if lactors & ractors:
                continue
            lanchors = _event_anchors(left)
            ranchors = _event_anchors(right)
            if not _has_anchor_pair(lanchors, ranchors):
                continue
            left_n, right_n = _sorted_pair(left, right)
            if str(getattr(left_n, "id", "")) == str(getattr(left, "id", "")):
                left_anchor, right_anchor = lanchors[0], ranchors[0]
                actors_a, actors_b = sorted(lactors), sorted(ractors)
            else:
                left_anchor, right_anchor = ranchors[0], lanchors[0]
                actors_a, actors_b = sorted(ractors), sorted(lactors)
            key = _contradiction_key(
                lcase,
                "ROLE",
                "rule_event_actor_conflict",
                _norm_id(getattr(left_n, "id", None)),
                _norm_id(getattr(right_n, "id", None)),
                ltype,
                ldate.isoformat(),
                "|".join(actors_a),
                "|".join(actors_b),
            )
            if key in seen:
                continue
            seen.add(key)
            out.append(
                ContradictionCandidate(
                    contradiction_key=key,
                    case_id=lcase,
                    relation_type="ROLE",
                    detection_method="rule_event_actor_conflict",
                    status=DEFAULT_STATUS,
                    confidence=DEFAULT_CONFIDENCE,
                    fact_id_a=None,
                    fact_id_b=None,
                    evidence_id_a=left_anchor,
                    evidence_id_b=right_anchor,
                    event_id_a=_norm_id(getattr(left_n, "id", None)),
                    event_id_b=_norm_id(getattr(right_n, "id", None)),
                    explanation_human=(
                        f"Ролевое противоречие: события типа '{ltype}' "
                        f"на дату {ldate.isoformat()} указывают разных участников "
                        f"({', '.join(actors_a)} vs {', '.join(actors_b)})."
                    ),
                    source_a_ref=_source_ref(left_n, kind="event"),
                    source_b_ref=_source_ref(right_n, kind="event"),
                    metadata={
                        "event_type": ltype,
                        "date": ldate.isoformat(),
                        "actors_a": actors_a,
                        "actors_b": actors_b,
                    },
                )
            )
    return out


def _detect_direct_fact_conflicts(facts: Sequence[Any]) -> list[ContradictionCandidate]:
    out: list[ContradictionCandidate] = []
    seen: set[str] = set()
    for i, left in enumerate(facts):
        for right in facts[i + 1 :]:
            lcase, rcase = _case_id(left), _case_id(right)
            if not lcase or not rcase or lcase != rcase:
                continue
            ltype = _clean_text(getattr(left, "fact_type", ""))
            rtype = _clean_text(getattr(right, "fact_type", ""))
            if not ltype or ltype != rtype:
                continue
            if _looks_like_amount_fact(left) or _looks_like_amount_fact(right):
                continue  # amount handled by quantitative rule
            lsubj = _fact_subject_key(left)
            rsubj = _fact_subject_key(right)
            if not lsubj or lsubj != rsubj:
                continue
            # avoid duplicating temporal conflicts
            ldate = _fact_date(left)
            rdate = _fact_date(right)
            if ldate is not None and rdate is not None and ldate != rdate:
                continue
            lnv = _as_dict(getattr(left, "normalized_value", None))
            rnv = _as_dict(getattr(right, "normalized_value", None))
            # compare explicit value/object fields only (conservative)
            value_keys = ("value", "object", "answer", "flag", "status_value")
            lval = ""
            rval = ""
            used_key = ""
            for k in value_keys:
                lv = lnv.get(k)
                rv = rnv.get(k)
                if isinstance(lv, (str, int, float, bool)) and isinstance(
                    rv, (str, int, float, bool)
                ):
                    lval = _clean_text(lv)
                    rval = _clean_text(rv)
                    if lval and rval:
                        used_key = k
                        break
            if not used_key or not lval or not rval or lval == rval:
                continue
            # false positive guard: ignore very generic statements
            if len(lval) < 3 or len(rval) < 3:
                continue
            lanchors = _fact_anchors(left)
            ranchors = _fact_anchors(right)
            if not _has_anchor_pair(lanchors, ranchors):
                continue
            left_n, right_n = _sorted_pair(left, right)
            if str(getattr(left_n, "id", "")) == str(getattr(left, "id", "")):
                a_anchor, b_anchor, val_a, val_b = lanchors[0], ranchors[0], lval, rval
            else:
                a_anchor, b_anchor, val_a, val_b = ranchors[0], lanchors[0], rval, lval
            key = _contradiction_key(
                lcase,
                "DIRECT",
                "rule_direct_value_conflict",
                _norm_id(getattr(left_n, "id", None)),
                _norm_id(getattr(right_n, "id", None)),
                ltype,
                lsubj,
                used_key,
                val_a,
                val_b,
            )
            if key in seen:
                continue
            seen.add(key)
            out.append(
                ContradictionCandidate(
                    contradiction_key=key,
                    case_id=lcase,
                    relation_type="DIRECT",
                    detection_method="rule_direct_value_conflict",
                    status=DEFAULT_STATUS,
                    confidence=DEFAULT_CONFIDENCE,
                    fact_id_a=_norm_id(getattr(left_n, "id", None)),
                    fact_id_b=_norm_id(getattr(right_n, "id", None)),
                    evidence_id_a=a_anchor,
                    evidence_id_b=b_anchor,
                    event_id_a=None,
                    event_id_b=None,
                    explanation_human=(
                        f"Прямое противоречие: факты типа '{ltype}' по одному субъекту "
                        f"имеют разные значения поля '{used_key}'."
                    ),
                    source_a_ref=_source_ref(left_n, kind="fact"),
                    source_b_ref=_source_ref(right_n, kind="fact"),
                    metadata={
                        "fact_type": ltype,
                        "subject_key": lsubj,
                        "field": used_key,
                        "value_a": val_a,
                        "value_b": val_b,
                    },
                )
            )
    return out


def _detect_attributive_location_conflicts(events: Sequence[Any]) -> list[ContradictionCandidate]:
    out: list[ContradictionCandidate] = []
    seen: set[str] = set()
    for i, left in enumerate(events):
        for right in events[i + 1 :]:
            lcase, rcase = _case_id(left), _case_id(right)
            if not lcase or not rcase or lcase != rcase:
                continue
            ltype = _clean_text(getattr(left, "event_type", ""))
            rtype = _clean_text(getattr(right, "event_type", ""))
            if not ltype or ltype != rtype:
                continue
            ldate = _event_date_value(left)
            rdate = _event_date_value(right)
            if ldate is None or rdate is None or ldate != rdate:
                continue
            lamount = _event_amount(left)
            ramount = _event_amount(right)
            if lamount is not None and ramount is not None and lamount != ramount:
                continue
            lloc = _clean_text(getattr(left, "location_text", None))
            rloc = _clean_text(getattr(right, "location_text", None))
            if not lloc or not rloc or lloc == rloc:
                continue
            # require same actors context when available to avoid unrelated events
            lactors = _event_actor_set(left)
            ractors = _event_actor_set(right)
            # actor conflict handled separately; skip mixed case
            if lactors and ractors and not (lactors & ractors) and lactors != ractors:
                continue
            lanchors = _event_anchors(left)
            ranchors = _event_anchors(right)
            if not _has_anchor_pair(lanchors, ranchors):
                continue
            left_n, right_n = _sorted_pair(left, right)
            if str(getattr(left_n, "id", "")) == str(getattr(left, "id", "")):
                a_anchor, b_anchor, loc_a, loc_b = lanchors[0], ranchors[0], lloc, rloc
            else:
                a_anchor, b_anchor, loc_a, loc_b = ranchors[0], lanchors[0], rloc, lloc
            key = _contradiction_key(
                lcase,
                "ATTRIBUTIVE",
                "rule_location_conflict",
                _norm_id(getattr(left_n, "id", None)),
                _norm_id(getattr(right_n, "id", None)),
                ltype,
                ldate.isoformat(),
                loc_a,
                loc_b,
            )
            if key in seen:
                continue
            seen.add(key)
            out.append(
                ContradictionCandidate(
                    contradiction_key=key,
                    case_id=lcase,
                    relation_type="ATTRIBUTIVE",
                    detection_method="rule_location_conflict",
                    status=DEFAULT_STATUS,
                    confidence=DEFAULT_CONFIDENCE,
                    fact_id_a=None,
                    fact_id_b=None,
                    evidence_id_a=a_anchor,
                    evidence_id_b=b_anchor,
                    event_id_a=_norm_id(getattr(left_n, "id", None)),
                    event_id_b=_norm_id(getattr(right_n, "id", None)),
                    explanation_human=(
                        "Атрибутивное противоречие: события типа "
                        f"'{ltype}' на {ldate.isoformat()} имеют разные места "
                        f"({loc_a} vs {loc_b})."
                    ),
                    source_a_ref=_source_ref(left_n, kind="event"),
                    source_b_ref=_source_ref(right_n, kind="event"),
                    metadata={
                        "event_type": ltype,
                        "date": ldate.isoformat(),
                        "location_a": loc_a,
                        "location_b": loc_b,
                    },
                )
            )
    return out


def _legal_ref_from_obj(obj: Any) -> dict[str, str]:
    sources = [
        _as_dict(getattr(obj, "normalized_value", None)),
        _as_dict(getattr(obj, "metadata_json", None)),
        _as_dict(getattr(obj, "legacy_source", None)),
        _as_dict(getattr(obj, "legal_basis", None)),
        _as_dict(getattr(obj, "attributes_json", None)),
    ]
    ref: dict[str, str] = {}
    keys = {
        "act": ("act", "law", "act_name", "code"),
        "article": ("article", "art", "article_number"),
        "point": ("point", "item", "paragraph", "part"),
        "edition": ("edition_id", "edition", "version_id", "version"),
        "text_hash": ("text_hash", "norm_hash", "hash"),
        "effective_from": ("effective_from", "date_from", "valid_from"),
        "applicability": ("applicability", "is_in_force", "applies", "status_norm"),
    }
    for out_key, in_keys in keys.items():
        for source in sources:
            for in_key in in_keys:
                val = source.get(in_key)
                if val is None:
                    continue
                if isinstance(val, bool):
                    ref[out_key] = "true" if val else "false"
                    break
                text = _clean_text(val)
                if text:
                    ref[out_key] = text
                    break
            if out_key in ref:
                break
    return ref


def _detect_legal_reference_conflicts(
    facts: Sequence[Any], evidence: Sequence[Any]
) -> list[ContradictionCandidate]:
    # Use facts as primary carriers; evidence can be used as anchors/reference carriers.
    items: list[Any] = [*facts, *evidence]
    out: list[ContradictionCandidate] = []
    seen: set[str] = set()
    for i, left in enumerate(items):
        for right in items[i + 1 :]:
            lcase, rcase = _case_id(left), _case_id(right)
            if not lcase or not rcase or lcase != rcase:
                continue
            lref = _legal_ref_from_obj(left)
            rref = _legal_ref_from_obj(right)
            if not lref.get("act") or not lref.get("article"):
                continue
            if lref.get("act") != rref.get("act") or lref.get("article") != rref.get("article"):
                continue
            if (lref.get("point") or "") != (rref.get("point") or ""):
                continue
            # anchors
            lanchors = (
                _fact_anchors(left)
                if hasattr(left, "fact_type")
                else ([_evidence_anchor(left)] if _evidence_anchor(left) else [])
            )
            ranchors = (
                _fact_anchors(right)
                if hasattr(right, "fact_type")
                else ([_evidence_anchor(right)] if _evidence_anchor(right) else [])
            )
            lanchors = [a for a in lanchors if a]
            ranchors = [a for a in ranchors if a]
            if not _has_anchor_pair(lanchors, ranchors):
                continue

            # LEGAL_REFERENCE: different edition/version/hash
            lver = lref.get("edition") or lref.get("text_hash") or lref.get("effective_from")
            rver = rref.get("edition") or rref.get("text_hash") or rref.get("effective_from")
            if lver and rver and lver != rver:
                rel = "LEGAL_REFERENCE"
                method = "rule_legal_reference_conflict"
                explanation = (
                    "Ссылочное противоречие: одна и та же норма "
                    f"{lref.get('act')} ст. {lref.get('article')} указана с разными "
                    f"версиями/редакциями ({lver} vs {rver})."
                )
                meta = {
                    "act": lref.get("act"),
                    "article": lref.get("article"),
                    "point": lref.get("point"),
                    "version_a": lver,
                    "version_b": rver,
                }
                left_n, right_n = _sorted_pair(left, right)
                key = _contradiction_key(
                    lcase,
                    rel,
                    method,
                    _norm_id(left_n.id),
                    _norm_id(right_n.id),
                    meta["act"],
                    meta["article"],
                    meta.get("point") or "",
                    lver,
                    rver,
                )
                if key not in seen:
                    seen.add(key)
                    out.append(
                        ContradictionCandidate(
                            contradiction_key=key,
                            case_id=lcase,
                            relation_type=rel,
                            detection_method=method,
                            status=DEFAULT_STATUS,
                            confidence=DEFAULT_CONFIDENCE,
                            fact_id_a=_norm_id(left_n.id)
                            if hasattr(left_n, "fact_type")
                            else None,
                            fact_id_b=_norm_id(right_n.id)
                            if hasattr(right_n, "fact_type")
                            else None,
                            evidence_id_a=lanchors[0]
                            if str(getattr(left_n, "id", "")) == str(getattr(left, "id", ""))
                            else ranchors[0],
                            evidence_id_b=ranchors[0]
                            if str(getattr(left_n, "id", "")) == str(getattr(left, "id", ""))
                            else lanchors[0],
                            event_id_a=None,
                            event_id_b=None,
                            explanation_human=explanation,
                            source_a_ref=_source_ref(
                                left_n, kind="fact" if hasattr(left_n, "fact_type") else "evidence"
                            ),
                            source_b_ref=_source_ref(
                                right_n,
                                kind="fact" if hasattr(right_n, "fact_type") else "evidence",
                            ),
                            metadata=meta,
                        )
                    )
                continue

            # NORMATIVE: conflicting applicability
            lapp = lref.get("applicability")
            rapp = rref.get("applicability")
            if lapp and rapp and lapp != rapp:
                rel = "NORMATIVE"
                method = "rule_normative_applicability_conflict"
                explanation = (
                    "Нормативное противоречие: для нормы "
                    f"{lref.get('act')} ст. {lref.get('article')} указаны разные "
                    f"статусы применимости ({lapp} vs {rapp})."
                )
                meta = {
                    "act": lref.get("act"),
                    "article": lref.get("article"),
                    "point": lref.get("point"),
                    "applicability_a": lapp,
                    "applicability_b": rapp,
                }
                left_n, right_n = _sorted_pair(left, right)
                key = _contradiction_key(
                    lcase,
                    rel,
                    method,
                    _norm_id(left_n.id),
                    _norm_id(right_n.id),
                    meta["act"],
                    meta["article"],
                    meta.get("point") or "",
                    lapp,
                    rapp,
                )
                if key in seen:
                    continue
                seen.add(key)
                out.append(
                    ContradictionCandidate(
                        contradiction_key=key,
                        case_id=lcase,
                        relation_type=rel,
                        detection_method=method,
                        status=DEFAULT_STATUS,
                        confidence=DEFAULT_CONFIDENCE,
                        fact_id_a=_norm_id(left_n.id)
                        if hasattr(left_n, "fact_type")
                        else None,
                        fact_id_b=_norm_id(right_n.id)
                        if hasattr(right_n, "fact_type")
                        else None,
                        evidence_id_a=lanchors[0]
                        if str(getattr(left_n, "id", "")) == str(getattr(left, "id", ""))
                        else ranchors[0],
                        evidence_id_b=ranchors[0]
                        if str(getattr(left_n, "id", "")) == str(getattr(left, "id", ""))
                        else lanchors[0],
                        event_id_a=None,
                        event_id_b=None,
                        explanation_human=explanation,
                        source_a_ref=_source_ref(
                            left_n, kind="fact" if hasattr(left_n, "fact_type") else "evidence"
                        ),
                        source_b_ref=_source_ref(
                            right_n, kind="fact" if hasattr(right_n, "fact_type") else "evidence"
                        ),
                        metadata=meta,
                    )
                )
    return out


def detect_contradictions(
    facts: Sequence[Any] = (),
    events: Sequence[Any] = (),
    evidence: Sequence[Any] = (),
) -> list[ContradictionCandidate]:
    """Detect deterministic contradiction candidates.

    Invariants:
    - no contradiction without two anchors/sources;
    - cross-case contradictions are forbidden;
    - conservative false-positive guards (require comparable keys).
    """

    contradictions: list[ContradictionCandidate] = []
    contradictions.extend(_detect_temporal_fact_conflicts(facts))
    contradictions.extend(_detect_quantitative_amount_conflicts(facts))
    contradictions.extend(_detect_direct_fact_conflicts(facts))
    contradictions.extend(_detect_event_actor_conflicts(events))
    contradictions.extend(_detect_attributive_location_conflicts(events))
    contradictions.extend(_detect_legal_reference_conflicts(facts, evidence))

    # Deterministic order
    contradictions.sort(
        key=lambda c: (
            c.case_id,
            c.relation_type,
            c.detection_method,
            c.fact_id_a or "",
            c.fact_id_b or "",
            c.event_id_a or "",
            c.event_id_b or "",
            c.contradiction_key,
        )
    )
    return contradictions


__all__ = [
    "CONTRADICTION_TYPES",
    "ContradictionCandidate",
    "detect_contradictions",
]
