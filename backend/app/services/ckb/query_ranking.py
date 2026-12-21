"""Deterministic CKB query ranking (pure, no DB/LLM/side effects).

This module ranks CKB records for read-only query use cases. It is intentionally
independent from query_service wiring and production RAG.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Normalization / tokenization
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[0-9]+(?:[./:-][0-9]+)*|[^\W\d_]+", re.UNICODE)


def normalize_text(text: str) -> str:
    """Deterministic lexical normalization.

    - Unicode NFKC
    - casefold (better than lower for unicode)
    - whitespace collapse
    Numbers/dates are preserved as tokens by the tokenizer, not stripped here.
    """

    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.casefold()
    normalized = " ".join(normalized.split())
    return normalized


def tokenize(text: str) -> list[str]:
    """Tokenize text into lexical tokens.

    Preserves numeric tokens and date-like tokens (e.g. 12.03.2024, 2024-03-12,
    5/12, 123). Word tokens are normalized/casefolded.
    """

    normalized = normalize_text(text)
    if not normalized:
        return []
    return _WORD_RE.findall(normalized)


def _token_counts(tokens: Sequence[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

Record = Mapping[str, Any]


def _get(record: Record, *names: str, default: Any = None) -> Any:
    for name in names:
        if name in record and record[name] is not None:
            return record[name]
    return default


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            s = _as_str(item)
            if s is not None:
                out.append(s)
        return out
    s = _as_str(value)
    return [s] if s is not None else []


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def _record_kind(record: Record) -> str:
    kind = _as_str(_get(record, "record_kind", "kind", "entity_type_kind"))
    if kind:
        return kind.lower()
    # Infer from id fields.
    for key, inferred in (
        ("assertion_id", "assertion"),
        ("event_id", "event"),
        ("entity_id", "entity"),
        ("source_span_id", "source_span"),
        ("contradiction_id", "contradiction"),
        ("question_id", "question"),
    ):
        if _as_str(record.get(key)):
            # Ambiguous if multiple ids present; prefer explicit kind.
            # Use a simple heuristic: if it looks like a record payload, use it.
            if key == "event_id" and _as_str(record.get("event_mention_id")):
                continue
            return inferred
    return "record"


def _record_id(record: Record) -> str:
    for key in (
        "record_id",
        "id",
        "assertion_id",
        "event_id",
        "event_mention_id",
        "entity_id",
        "source_span_id",
        "contradiction_id",
        "question_id",
    ):
        value = _as_str(record.get(key))
        if value:
            return value
    return ""


def _case_id(record: Record) -> str | None:
    return _as_str(_get(record, "case_id"))


def _verification_status(record: Record) -> str | None:
    return _as_str(_get(record, "verification_status", "validation_status"))


def _review_status(record: Record) -> str | None:
    return _as_str(_get(record, "review_status"))


def _publication_status(record: Record) -> str | None:
    return _as_str(_get(record, "publication_status"))


def _is_current(record: Record) -> bool | None:
    return _as_bool(_get(record, "is_current"))


def _is_superseded(record: Record) -> bool:
    # Explicit supersession markers.
    if _as_bool(_get(record, "is_superseded")) is True:
        return True
    for key in ("superseded_by_id", "superseded_by_assertion_id", "superseded_by_event_id"):
        if _as_str(record.get(key)):
            return True
    status = _as_str(_get(record, "status", "lifecycle_status", "review_status"))
    return bool(status and status.lower() in {"superseded", "retracted"})


def _conflict_ids(record: Record) -> list[str]:
    ids = _as_str_list(_get(record, "blocking_conflict_ids", "conflict_ids", "linked_conflict_ids"))
    # A contradiction record is itself a conflict surface.
    if _record_kind(record) == "contradiction":
        rid = _record_id(record)
        if rid and rid not in ids:
            ids = [rid, *ids]
    return ids


def _question_ids(record: Record) -> list[str]:
    ids = _as_str_list(_get(record, "blocking_question_ids", "question_ids", "linked_question_ids"))
    if _record_kind(record) == "question":
        rid = _record_id(record)
        if rid and rid not in ids:
            ids = [rid, *ids]
    return ids


def _is_conflict_unresolved(record: Record) -> bool:
    kind = _record_kind(record)
    status = (_as_str(_get(record, "status", "resolution_status")) or "").lower()
    if kind == "contradiction":
        return status not in {"resolved", "dismissed", "closed", "superseded"}
    # Linked conflict markers on non-conflict records.
    if _conflict_ids(record):
        # If the record carries explicit conflict resolution, respect it.
        conflict_status = (_as_str(_get(record, "conflict_status")) or "").lower()
        return conflict_status not in {"resolved", "dismissed", "closed"}
    return False


def _is_question_unresolved(record: Record) -> bool:
    kind = _record_kind(record)
    status = (_as_str(_get(record, "status", "question_status")) or "").lower()
    if kind == "question":
        return status not in {"answered", "closed", "resolved", "deferred_resolved"}
    if _question_ids(record):
        qstatus = (_as_str(_get(record, "question_status")) or "").lower()
        return qstatus not in {"answered", "closed", "resolved"}
    return False


def _anchor_quality(record: Record) -> int:
    """Higher is better. Verified anchors outrank ambiguous/unverified/missing."""

    status = (_verification_status(record) or "").lower()
    if status == "verified":
        base = 400
    elif status == "ambiguous":
        base = 200
    elif status in {"unverified", ""}:
        base = 100
    elif status in {"stale", "contradicted"}:
        base = 50
    elif status in {"invalid", "rejected"}:
        base = 0
    else:
        base = 100

    # Bonus for explicit anchor/provenance presence.
    has_anchor = bool(
        _as_str(_get(record, "source_span_id", "anchor_id", "locator_hash"))
        or _as_str_list(_get(record, "source_evidence_ids", "evidence_ids"))
    )
    if has_anchor:
        base += 10
    return base


def _status_quality(record: Record) -> int:
    """Higher is better. Conservative, deterministic status ordering."""

    score = 0
    review = (_review_status(record) or "").lower()
    if review in {"accepted", "approved"}:
        score += 100
    elif review in {"needs_review", "pending", ""}:
        score += 40
    elif review in {"rejected", "superseded"}:
        score -= 100

    lifecycle = (_as_str(_get(record, "status", "lifecycle_status")) or "").lower()
    if lifecycle in {"active", "published", "confirmed", "open"}:
        score += 20
    elif lifecycle in {"candidate", "draft"}:
        score += 5
    elif lifecycle in {"superseded", "rejected", "invalid", "rolled_back"}:
        score -= 100

    truth = (_as_str(_get(record, "truth_status")) or "").lower()
    if truth == "undetermined":
        score += 5  # conservative known state
    # No auto-promotion; other truth values are not rewarded.
    return score


def _time_sort_key(record: Record) -> tuple[int, str]:
    """Return sortable key; missing times sort last."""

    for key in (
        "time_start",
        "valid_time",
        "recorded_at",
        "document_date",
        "created_at",
        "updated_at",
    ):
        value = _as_str(record.get(key))
        if value:
            # ISO-like strings sort lexicographically; this is deterministic.
            return (0, value)
    return (1, "")


def _text_fields(record: Record) -> list[str]:
    # Ordered by usefulness; only string/scalar values are included.
    names = [
        "title",
        "canonical_name",
        "normalized_name",
        "subject",
        "predicate",
        "object",
        "question_text",
        "blocking_reason",
        "recommended_action",
        "anchor_text",
        "quote_normalized",
        "quote_exact",
        "mention_text",
        "action",
        "actor",
        "location",
        "time_label",
        "time_expression_raw",
        "assertion_type",
        "event_type",
        "entity_type",
        "contradiction_type",
        "question_type",
        "status",
        "review_status",
        "verification_status",
        "validation_status",
    ]
    out: list[str] = []
    for name in names:
        value = record.get(name)
        if isinstance(value, str) and value.strip():
            out.append(value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(str(value))
    # Include selected list fields (IDs/names) as lexical surface.
    for name in (
        "aliases_json",
        "source_evidence_ids",
        "related_assertion_ids",
        "related_event_ids",
    ):
        for item in _as_str_list(record.get(name)):
            out.append(item)
    return out


def _record_text(record: Record) -> str:
    return "\n".join(_text_fields(record))


# ---------------------------------------------------------------------------
# BM25-like scorer
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Bm25Index:
    docs_tokens: list[list[str]]
    doc_freq: dict[str, int]
    avgdl: float
    k1: float = 1.5
    b: float = 0.75

    @classmethod
    def build(cls, docs: Sequence[str], *, k1: float = 1.5, b: float = 0.75) -> _Bm25Index:
        docs_tokens = [tokenize(doc) for doc in docs]
        doc_freq: dict[str, int] = {}
        total_len = 0
        for tokens in docs_tokens:
            total_len += len(tokens)
            seen: set[str] = set()
            for token in tokens:
                if token not in seen:
                    doc_freq[token] = doc_freq.get(token, 0) + 1
                    seen.add(token)
        avgdl = (total_len / len(docs_tokens)) if docs_tokens else 0.0
        return cls(docs_tokens=docs_tokens, doc_freq=doc_freq, avgdl=avgdl, k1=k1, b=b)

    def score(self, query_tokens: Sequence[str], doc_index: int) -> float:
        tokens = self.docs_tokens[doc_index]
        if not tokens or not query_tokens:
            return 0.0
        tf = _token_counts(tokens)
        dl = len(tokens)
        n_docs = len(self.docs_tokens)
        score = 0.0
        seen: set[str] = set()
        for term in query_tokens:
            if term in seen:
                continue
            seen.add(term)
            freq = tf.get(term)
            if not freq:
                continue
            df = self.doc_freq.get(term, 0)
            # Standard BM25 idf with +1 smoothing; always >= 0.
            idf = math.log(1.0 + ((n_docs - df + 0.5) / (df + 0.5)))
            denom = freq + self.k1 * (1.0 - self.b + self.b * (dl / (self.avgdl or 1.0)))
            score += idf * ((freq * (self.k1 + 1.0)) / denom)
        return score


def _exact_anchor_match(record: Record, query: str, query_tokens: Sequence[str]) -> bool:
    if not query_tokens:
        return False
    q_norm = normalize_text(query)
    # Exact normalized phrase match in anchor-like fields is strongest.
    anchor_fields = [
        "source_span_id",
        "anchor_id",
        "locator_hash",
        "quote_normalized",
        "quote_exact",
        "anchor_text",
        "title",
        "canonical_name",
        "subject",
        "question_text",
    ]
    for name in anchor_fields:
        value = record.get(name)
        if not isinstance(value, str) or not value.strip():
            continue
        v_norm = normalize_text(value)
        if not v_norm:
            continue
        if q_norm and (q_norm == v_norm or q_norm in v_norm):
            return True
        # Token-set equality for short anchor identifiers/numbers is also exact-enough.
        v_tokens = tokenize(value)
        if v_tokens and v_tokens == list(query_tokens):
            return True
    # ID exact match.
    rid = _record_id(record)
    return bool(rid and q_norm == normalize_text(rid))


# ---------------------------------------------------------------------------
# Public ranking API
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RankFilters:
    case_id: str
    require_published: bool = True
    require_current: bool = False
    require_verified: bool = True
    exclude_superseded: bool = True
    wiki_version_id: str | None = None
    allowed_record_kinds: tuple[str, ...] | None = None


@dataclass(slots=True)
class RankedHit:
    record_id: str
    record_kind: str
    case_id: str
    score: float
    rank: int
    lexical_score: float
    anchor_quality: int
    status_quality: int
    exact_anchor_match: bool
    tie_break: dict[str, Any]
    reasons: list[str]
    provenance: dict[str, Any]
    warnings: list[str]
    flags: dict[str, Any]
    record: dict[str, Any]


@dataclass(slots=True)
class RankResult:
    hits: list[RankedHit]
    excluded: list[dict[str, Any]]
    stats: dict[str, Any]


def _exclude(reason: str, record: Record, *, record_kind: str | None = None) -> dict[str, Any]:
    return {
        "record_id": _record_id(record),
        "record_kind": record_kind or _record_kind(record),
        "case_id": _case_id(record),
        "reason": reason,
    }


def _hard_filter(record: Record, filters: RankFilters) -> tuple[bool, str | None]:
    case_id = _case_id(record)
    if case_id is None or case_id != filters.case_id:
        return False, "cross_case_or_missing_case_id"

    kind = _record_kind(record)

    if filters.allowed_record_kinds is not None and kind not in filters.allowed_record_kinds:
        return False, "record_kind_not_allowed"

    if filters.exclude_superseded and _is_superseded(record):
        return False, "superseded"

    # Published/current constraints apply when fields are present / requested.
    pub_status = _publication_status(record)
    if filters.require_published:
        if pub_status is not None and pub_status.lower() != "published":
            return False, "not_published"
        # Snapshot-level marker used by some callers.
        snapshot_pub = _as_str(_get(record, "snapshot_publication_status"))
        if snapshot_pub is not None and snapshot_pub.lower() != "published":
            return False, "not_published"

    if filters.require_current:
        is_current = _is_current(record)
        if is_current is False:
            return False, "not_current"
        snapshot_current = _as_bool(_get(record, "snapshot_is_current"))
        if snapshot_current is False:
            return False, "not_current"

    if filters.wiki_version_id is not None:
        record_version = _as_str(_get(record, "wiki_version_id", "snapshot_wiki_version_id"))
        if record_version is not None and record_version != filters.wiki_version_id:
            return False, "wiki_version_mismatch"

    # Validation/verification hard filter.
    if filters.require_verified:
        validation = _as_str(_get(record, "validation_status"))
        if validation is not None and validation.lower() != "verified":
            return False, "validation_not_verified"
        verification = _as_str(_get(record, "verification_status"))
        if verification is not None and verification.lower() != "verified":
            return False, "verification_not_verified"
        # Source spans are evidence anchors: always require verified when filter is on.
        if kind == "source_span":
            v = (validation or verification or "").lower()
            if v != "verified":
                return False, "validation_not_verified"

    return True, None


def _provenance(record: Record) -> dict[str, Any]:
    prov: dict[str, Any] = {
        "record_id": _record_id(record),
        "record_kind": _record_kind(record),
        "case_id": _case_id(record),
    }
    for key in (
        "document_id",
        "document_version_id",
        "source_span_id",
        "source_evidence_ids",
        "evidence_ids",
        "locator_hash",
        "quote_sha256",
        "page_no",
        "char_start",
        "char_end",
        "wiki_version_id",
        "build_id",
        "snapshot_path",
        "publication_status",
        "is_current",
        "verification_status",
        "validation_status",
        "review_status",
        "truth_status",
        "status",
    ):
        value = record.get(key)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, tuple)) and len(value) == 0:
            continue
        prov[key] = value
    # Preserve nested provenance_json ids only (no raw text blobs).
    nested = record.get("provenance_json")
    if isinstance(nested, Mapping):
        nested_ids: dict[str, Any] = {}
        for key, value in nested.items():
            if key.endswith(("_id", "_ids", "_hash", "_version", "_status")):
                nested_ids[key] = value
        if nested_ids:
            prov["provenance_refs"] = nested_ids
    return prov


def rank_records(
    records: Sequence[Record],
    *,
    case_id: str,
    query: str,
    require_published: bool = True,
    require_current: bool = False,
    require_verified: bool = True,
    exclude_superseded: bool = True,
    wiki_version_id: str | None = None,
    allowed_record_kinds: Sequence[str] | None = None,
    limit: int | None = None,
) -> RankResult:
    """Rank CKB records deterministically.

    Hard filters exclude cross-case, superseded, and (by default) non-verified /
    non-published records when those fields are present. Conflict/question flags
    are surfaced on hits and never silently hidden.
    """

    filters = RankFilters(
        case_id=str(case_id),
        require_published=require_published,
        require_current=require_current,
        require_verified=require_verified,
        exclude_superseded=exclude_superseded,
        wiki_version_id=str(wiki_version_id) if wiki_version_id is not None else None,
        allowed_record_kinds=(
            tuple(allowed_record_kinds) if allowed_record_kinds is not None else None
        ),
    )

    query_tokens = tokenize(query)
    candidates: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    for record in records:
        ok, reason = _hard_filter(record, filters)
        if not ok:
            excluded.append(_exclude(reason or "filtered", record))
            continue
        text = _record_text(record)
        candidates.append({"record": dict(record), "text": text})

    index = _Bm25Index.build([c["text"] for c in candidates])
    scored: list[RankedHit] = []

    for i, candidate in enumerate(candidates):
        record_item: dict[str, Any] = candidate["record"]
        lexical = index.score(query_tokens, i)
        anchor_q = _anchor_quality(record_item)
        status_q = _status_quality(record_item)
        exact = _exact_anchor_match(record_item, query, query_tokens)
        time_missing, time_value = _time_sort_key(record_item)
        rid = _record_id(record_item)
        kind = _record_kind(record_item)

        warnings: list[str] = []
        flags: dict[str, Any] = {
            "has_unresolved_conflict": _is_conflict_unresolved(record_item),
            "has_unresolved_question": _is_question_unresolved(record_item),
        }
        conflict_ids = _conflict_ids(record_item)
        question_ids = _question_ids(record_item)
        if conflict_ids:
            flags["conflict_ids"] = conflict_ids
        if question_ids:
            flags["question_ids"] = question_ids
        if flags["has_unresolved_conflict"]:
            warnings.append("conflict_unresolved")
        if flags["has_unresolved_question"]:
            warnings.append("question_unresolved")

        # Do not hide conflict/question records; mark them explicitly.
        if kind == "contradiction":
            warnings.append("conflict_record")
        if kind == "question":
            warnings.append("question_record")

        # Low-quality anchor is not citable as verified evidence.
        vstatus = (_verification_status(record_item) or "").lower()
        if vstatus and vstatus != "verified":
            warnings.append(f"anchor_{vstatus}")
            flags["citable"] = False
        else:
            flags["citable"] = vstatus == "verified"

        reasons: list[str] = []
        if exact:
            reasons.append("exact_anchor_match")
        if lexical > 0:
            reasons.append("lexical_overlap")
        if anchor_q >= 400:
            reasons.append("verified_anchor")
        if status_q >= 100:
            reasons.append("review_accepted")
        if not reasons:
            reasons.append("structural_candidate")

        # Composite score keeps lexical dominant within same anchor/status class but
        # preserves deterministic class ordering.
        composite = (
            (anchor_q * 1_000_000)
            + (status_q * 10_000)
            + (lexical * 100)
            + (10 if exact else 0)
        )

        scored.append(
            RankedHit(
                record_id=rid,
                record_kind=kind,
                case_id=_case_id(record) or filters.case_id,
                score=composite,
                rank=0,
                lexical_score=lexical,
                anchor_quality=anchor_q,
                status_quality=status_q,
                exact_anchor_match=exact,
                tie_break={
                    "anchor_quality": anchor_q,
                    "status_quality": status_q,
                    "lexical_score": round(lexical, 8),
                    "exact_anchor_match": 1 if exact else 0,
                    "time_missing": time_missing,
                    "time_value": time_value,
                    "record_id": rid,
                },
                reasons=reasons,
                provenance=_provenance(record_item),
                warnings=warnings,
                flags=flags,
                record=record_item,
            )
        )

    # Stable ranking with explicit tie-break.
    scored.sort(
        key=lambda hit: (
            -hit.anchor_quality,
            -hit.status_quality,
            -hit.lexical_score,
            -1 if hit.exact_anchor_match else 0,
            hit.tie_break["time_missing"],
            hit.tie_break["time_value"],
            hit.record_id,
        )
    )

    limited = scored[:limit] if limit is not None else scored
    hits: list[RankedHit] = []
    for idx, hit in enumerate(limited, start=1):
        hit.rank = idx
        hits.append(hit)

    stats = {
        "total_records": len(records),
        "candidate_count": len(candidates),
        "excluded_count": len(excluded),
        "returned_count": len(hits),
        "query_tokens": query_tokens,
        "case_id": filters.case_id,
        "require_published": filters.require_published,
        "require_current": filters.require_current,
        "require_verified": filters.require_verified,
        "exclude_superseded": filters.exclude_superseded,
    }
    return RankResult(hits=hits, excluded=excluded, stats=stats)
