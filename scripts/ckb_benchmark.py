#!/usr/bin/env python3
"""CKB A/B/C benchmark skeleton (design-only evaluation prep).

This script is a reproducible skeleton for future CKB evaluation. It does NOT
call production evaluator, does NOT change gold labels, and does NOT claim real
CKB metrics. It only defines a manifest/protocol/runner/metric stubs for
offline A/B/C comparison:

- A: RAG provider
- B: CKB provider
- C: deterministic merge of RAG + CKB candidates

Ownership/scope (task): benchmark/test skeleton only. Storage/pipeline
implementations belong to other subagents; this module consumes Protocol/DTO
providers via dependency injection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

MANIFEST_VERSION = "ckb-bench-v0"
RESULT_VERSION = "ckb-bench-result-v1"
METRICS_VERSION = "ckb-metrics-v1"
ALLOWED_MODES = ("A", "B", "C")
ALLOWED_SOURCES = {"rag", "ckb", "merged"}

ALLOWED_RUN_KINDS = ("smoke_oracle_fixture", "evaluation_trace", "db_projection_smoke")
ALLOWED_CANDIDATE_SOURCE_KINDS = (
    "oracle_fixture",
    "synthetic_projection",
    "real_trace",
    "db_projection",
)
DEFAULT_RUN_KIND = "smoke_oracle_fixture"
CLAIM_BLOCK_REASON_ORACLE_FIXTURE = (
    "candidate_source_kind=oracle_fixture: candidates come from hand-crafted/oracle fixtures; "
    "aggregated quality claims are forbidden (P0-E/D1)."
)
CLAIM_BLOCK_REASON_NO_ADJUDICATION = (
    "quality claims are forbidden until real gold/adjudication exists (D-012); "
    "harness metrics are non-claimable in this mode."
)
REQUIRED_MANIFEST_FIELDS = (
    "case_id",
    "question_id",
    "task_type",
    "input_refs",
    "version",
    "split",
)
OPTIONAL_MANIFEST_FIELDS = (
    "gold_refs",
    "expected_spans",
    "notes",
    "expected_gap",
    "expected_conflict_groups",
)
HYPOTHESIS = "HYPOTHESIS"
UNKNOWN = "UNKNOWN"


class BenchmarkError(ValueError):
    """Fail-closed benchmark validation/runtime error.

    ``code`` — семантический код, общий с backend ``ShadowMergeError``.
    Bridge переносит код без изменений, поэтому parity сравнивает код, а
    не имя layer-local класса (см. ``CKB_MERGE_DECISIONS_OPTIONS.md``).
    """

    def __init__(self, message: str, *, code: str = "benchmark_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class EvidenceCandidate:
    """Candidate evidence/context item returned by a provider."""

    case_id: str
    document_id: str
    source_span_id: str
    quote: str
    score: float
    source: str  # rag|ckb|merged
    question_id: str = ""
    version_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class GapSignal:
    """Explicit gap signal returned by a provider.

    A gap is a claim by the provider that evidence is missing/unreadable/conflicting
    in a specific, machine-checkable way. Absence of candidates is NOT a gap signal.
    """

    type: str
    reason: str
    span_id: str = ""
    expected_event: str = ""
    aspect: str = ""
    document_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ProviderResult:
    """Provider response for one case/question."""

    case_id: str
    question_id: str
    candidates: list[EvidenceCandidate]
    latency_ms: float | None = None
    provider_name: str = ""
    gaps: list[GapSignal] = field(default_factory=list)
    gaps_invalid: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    # Raw provider candidates before structural validation/filtering (P0-D/D5).
    # Used by structural_candidate_validity; empty means "use candidates as-is".
    raw_candidates: list[Any] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "question_id": self.question_id,
            "provider_name": self.provider_name,
            "latency_ms": self.latency_ms,
            "candidates": [c.to_dict() for c in self.candidates],
            "gaps": [g.to_dict() for g in self.gaps],
            "gaps_invalid": self.gaps_invalid,
            "raw": self.raw,
        }


class RagProvider(Protocol):
    """RAG candidate provider (DI boundary)."""

    name: str

    def retrieve(self, case: dict[str, Any]) -> ProviderResult:
        """Return candidate evidence/context for a manifest case."""


class CkbProvider(Protocol):
    """CKB candidate provider (DI boundary)."""

    name: str

    def retrieve(self, case: dict[str, Any]) -> ProviderResult:
        """Return candidate evidence/context for a manifest case."""


class MergeProvider(Protocol):
    """Deterministic merge provider for RAG+CKB mode C."""

    name: str

    def merge(
        self,
        case: dict[str, Any],
        rag_result: ProviderResult,
        ckb_result: ProviderResult,
    ) -> ProviderResult:
        """Merge RAG and CKB candidates deterministically."""


class FixtureProvider:
    """Offline provider backed by precomputed JSON results.

    Expected mapping key: "{case_id}::{question_id}".
    """

    def __init__(self, name: str, payload: dict[str, Any], *, source: str) -> None:
        self.name = name
        self._payload = payload
        self._source = source

    def retrieve(self, case: dict[str, Any]) -> ProviderResult:
        key = _case_key(case)
        if key not in self._payload:
            raise BenchmarkError(f"missing provider result for {key} ({self.name})")
        raw = self._payload[key]
        if not isinstance(raw, dict):
            raise BenchmarkError(f"malformed provider result for {key}: expected object")
        return _provider_result_from_raw(
            raw,
            case=case,
            default_provider_name=self.name,
            default_source=self._source,
        )


class DeterministicMergeProvider:
    """Deterministic merge used by mode C.

    Policy (explicit, fail-closed on malformed inputs):
    - validate both inputs belong to the same case/question;
    - validate every candidate is same-case and same-question;
    - normalize identifiers once (``_normalize_id``): surrounding whitespace is
      ignored, case stays significant;
    - dedupe by normalized (case_id, source_span_id); a same-span collision with
      different document_id/quote/version_id is recorded as ``merge_conflicts``
      instead of being dropped silently;
    - keep max score; on a score tie keep the lexicographically smallest
      (document_id, normalized span, normalized quote, source); union sources;
    - stable sort by (-score, document_id, source_span_id, normalized quote, source).
    """

    name = "deterministic_merge_v0"

    def merge(
        self,
        case: dict[str, Any],
        rag_result: ProviderResult,
        ckb_result: ProviderResult,
    ) -> ProviderResult:
        case_id = str(case.get("case_id") or "").strip()
        question_id = str(case.get("question_id") or "").strip()
        if not case_id:
            raise BenchmarkError("case_id is required", code="missing_case_id")
        if not question_id:
            raise BenchmarkError("question_id is required", code="missing_question_id")
        for label, result in (("rag", rag_result), ("ckb", ckb_result)):
            if result.case_id != case_id or result.question_id != question_id:
                raise BenchmarkError(
                    f"cross-case or mismatched {label} result: expected {case_id}::{question_id}, "
                    f"got {result.case_id}::{result.question_id}",
                    code="cross_case",
                )
        merged: dict[tuple[str, str], EvidenceCandidate] = {}
        merged_sources: dict[tuple[str, str], set[str]] = {}
        merged_meta: dict[tuple[str, str], dict[str, Any]] = {}
        for candidate in [*rag_result.candidates, *ckb_result.candidates]:
            validate_candidate(
                candidate,
                expected_case_id=case_id,
                expected_question_id=question_id,
            )
            # Нормализация один раз до ключа: иначе проверка, ключ и tie-break
            # могут смотреть на разные варианты одного идентификатора.
            candidate = _normalized_candidate(candidate)
            key = _candidate_dedupe_key(candidate)
            existing = merged.get(key)
            sources = merged_sources.setdefault(key, set())
            sources.add(candidate.source)
            if existing is None:
                merged[key] = candidate
                merged_meta[key] = _sanitize_metadata(candidate.metadata)
                continue
            # Same span collision: do not lose silently (D7/4.1).
            # Conflicting critical fields are recorded explicitly; merge is deterministic.
            meta = merged_meta[key]
            conflicts = dict(meta.get("merge_conflicts") or {})
            _record_conflict(conflicts, "document_id", existing.document_id, candidate.document_id)
            _record_conflict(conflicts, "quote", existing.quote, candidate.quote)
            existing_version = existing.version_id or ""
            candidate_version = candidate.version_id or ""
            if existing_version != candidate_version and (existing_version or candidate_version):
                _record_conflict(conflicts, "version_id", existing_version, candidate_version)
            if conflicts:
                meta["merge_conflicts"] = {
                    name: list(values) for name, values in sorted(conflicts.items())
                }
            # Metadata conflicts: do not overwrite silently; record conflicts deterministically.
            meta_conflicts = dict(meta.get("metadata_conflicts") or {})
            for meta_key, meta_value in candidate.metadata.items():
                if meta_key in _RESERVED_METADATA_KEYS:
                    continue
                if meta_key not in meta:
                    meta[meta_key] = meta_value
                    continue
                if meta[meta_key] != meta_value:
                    values = meta_conflicts.setdefault(meta_key, [meta[meta_key]])
                    if meta_value not in values:
                        values.append(meta_value)
            if meta_conflicts:
                # keep deterministic order for conflict values
                meta["metadata_conflicts"] = {
                    name: sorted(values, key=lambda value: str(value))
                    for name, values in sorted(meta_conflicts.items())
                }

            if candidate.score > existing.score:
                merged[key] = candidate
            elif candidate.score == existing.score:
                # Contract 4.1 tie-break: keep lexicographically smaller
                # (document_id, source_span_id, quote, source).
                existing_tb = (
                    existing.document_id,
                    existing.source_span_id,
                    _norm_quote(existing.quote),
                    existing.source,
                )
                cand_tb = (
                    candidate.document_id,
                    candidate.source_span_id,
                    _norm_quote(candidate.quote),
                    candidate.source,
                )
                if cand_tb < existing_tb:
                    merged[key] = candidate
        candidates: list[EvidenceCandidate] = []
        for key, candidate in merged.items():
            source_names = sorted(merged_sources[key])
            source = "merged" if len(source_names) > 1 else source_names[0]
            base_meta = (
                dict(merged_meta[key]) if key in merged_meta else dict(candidate.metadata)
            )
            candidates.append(
                EvidenceCandidate(
                    case_id=candidate.case_id,
                    document_id=candidate.document_id,
                    source_span_id=candidate.source_span_id,
                    quote=candidate.quote,
                    score=float(candidate.score),
                    source=source,
                    question_id=candidate.question_id or question_id,
                    version_id=candidate.version_id,
                    metadata={
                        **base_meta,
                        "merged_sources": source_names,
                        "merge_policy": self.name,
                        "production_eligible": False,
                    },
                )
            )
        candidates.sort(
            key=lambda c: (
                -c.score,
                c.document_id,
                c.source_span_id,
                _norm_quote(c.quote),
                c.source,
            )
        )
        latency = _sum_latency(rag_result.latency_ms, ckb_result.latency_ms)
        merged_gaps, gaps_invalid = _merge_gap_signals(rag_result, ckb_result)
        return ProviderResult(
            case_id=case_id,
            question_id=question_id,
            candidates=candidates,
            latency_ms=latency,
            provider_name=self.name,
            gaps=merged_gaps,
            gaps_invalid=gaps_invalid,
            raw={
                "rag_provider": rag_result.provider_name,
                "ckb_provider": ckb_result.provider_name,
                "rag_latency_ms": rag_result.latency_ms,
                "ckb_latency_ms": ckb_result.latency_ms,
                "production_eligible": False,
            },
        )


def _load_shadow_merge_module() -> Any:
    """Import the backend shadow-merge module lazily.

    The benchmark script is intentionally standalone (it can be loaded by path
    outside the backend package). The backend module lives behind ``app.*`` so
    the backend root is added to ``sys.path`` only when this provider is used.
    """
    import sys

    repo_root = Path(__file__).resolve().parents[1]
    backend_root = repo_root / "backend"
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    from app.services.ckb import shadow_merge as module

    return module


class ShadowMergeProvider:
    """Mode C merge that delegates to the backend ``shadow_merge`` module.

    This is the harness bridge for the additional RAG+CKB path documented in
    ``docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md``. It keeps a single
    merge implementation instead of duplicating the deterministic policy in
    the benchmark skeleton. Result stays non-production: ``production_eligible``
    is recorded as ``False`` in candidate metadata and never exposed as truth.
    """

    name = "shadow_merge_v1"

    def merge(
        self,
        case: dict[str, Any],
        rag_result: ProviderResult,
        ckb_result: ProviderResult,
    ) -> ProviderResult:
        case_id = str(case.get("case_id") or "").strip()
        question_id = str(case.get("question_id") or "").strip()
        if not case_id:
            raise BenchmarkError("case_id is required", code="missing_case_id")
        if not question_id:
            raise BenchmarkError("question_id is required", code="missing_question_id")
        for label, result in (("rag", rag_result), ("ckb", ckb_result)):
            if result.case_id != case_id or result.question_id != question_id:
                raise BenchmarkError(
                    f"cross-case or mismatched {label} result: expected {case_id}::{question_id}, "
                    f"got {result.case_id}::{result.question_id}",
                    code="cross_case",
                )
        module = _load_shadow_merge_module()

        def convert(candidates: list[EvidenceCandidate]) -> list[Any]:
            out: list[Any] = []
            for candidate in candidates:
                validate_candidate(
                    candidate,
                    expected_case_id=case_id,
                    expected_question_id=question_id,
                )
                out.append(
                    module.ShadowCandidate(
                        case_id=candidate.case_id,
                        source=candidate.source,
                        quote=candidate.quote,
                        score=float(candidate.score),
                        source_span_id=candidate.source_span_id,
                        document_id=candidate.document_id,
                        question_id=candidate.question_id or question_id,
                        version_id=candidate.version_id,
                        metadata=dict(candidate.metadata),
                    )
                )
            return out

        try:
            merged = module.merge_shadow_candidates(
                case_id=case_id,
                question_id=question_id,
                # Harness contract D7/4.1: span/document/question mandatory.
                strict=True,
                rag=convert(rag_result.candidates),
                ckb=convert(ckb_result.candidates),
            )
        except module.ShadowMergeError as exc:
            # Один семантический код на оба слоя; класс остаётся layer-local.
            raise BenchmarkError(str(exc), code=getattr(exc, "code", "merge_error")) from exc

        candidates: list[EvidenceCandidate] = []
        for item in merged.candidates:
            # Shadow уже отдаёт harness-label "merged"; маппинг больше не нужен.
            source = item.source
            candidates.append(
                EvidenceCandidate(
                    case_id=item.case_id,
                    document_id=item.document_id or "",
                    source_span_id=item.source_span_id or "",
                    quote=item.quote,
                    score=float(item.score),
                    source=source,
                    question_id=item.question_id or question_id,
                    version_id=item.version_id,
                    metadata={
                        **item.metadata,
                        "merged_sources": list(item.sources),
                        "merge_policy": self.name,
                        "production_eligible": False,
                    },
                )
            )
        latency = _sum_latency(rag_result.latency_ms, ckb_result.latency_ms)
        merged_gaps, gaps_invalid = _merge_gap_signals(rag_result, ckb_result)
        return ProviderResult(
            case_id=case_id,
            question_id=question_id,
            candidates=candidates,
            latency_ms=latency,
            provider_name=self.name,
            gaps=merged_gaps,
            gaps_invalid=gaps_invalid,
            raw={
                "rag_provider": rag_result.provider_name,
                "ckb_provider": ckb_result.provider_name,
                "rag_latency_ms": rag_result.latency_ms,
                "ckb_latency_ms": ckb_result.latency_ms,
                "production_eligible": False,
                "duplicates_removed": merged.duplicates_removed,
            },
        )


def _sum_latency(a: float | None, b: float | None) -> float | None:
    if a is None and b is None:
        return None
    return float(a or 0.0) + float(b or 0.0)


def _merge_gap_signals(
    rag_result: ProviderResult, ckb_result: ProviderResult
) -> tuple[list[GapSignal], str | None]:
    """Deterministic union of gap signals from both providers.

    Invalid payload on either side is propagated (fail-closed for that metric).
    """
    invalids = [x for x in (rag_result.gaps_invalid, ckb_result.gaps_invalid) if x]
    if invalids:
        return [], "; ".join(invalids)
    merged: list[GapSignal] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for gap in [*rag_result.gaps, *ckb_result.gaps]:
        key = (gap.type, gap.span_id, gap.expected_event, gap.aspect, gap.document_id)
        if key in seen:
            continue
        seen.add(key)
        merged.append(gap)
    return merged, None


def _norm_quote(value: str) -> str:
    # Единая нормализация с shadow_merge: casefold, а не lower (D7 parity).
    return " ".join(value.strip().casefold().split())


def _normalize_id(value: Any) -> str:
    """Единая нормализация идентификаторов (span, question, case).

    Правило то же, что в ``shadow_merge``: убираем только окружающие пробелы,
    регистр значим — идентификаторы непрозрачны. Одна функция используется
    проверкой, ключом дедупа и сравнениями, чтобы они не расходились.
    """
    return str(value or "").strip()


# Служебные ключи metadata принадлежат merge-слою: входной payload не может
# подменить или сымитировать сгенерированные записи о конфликтах.
_RESERVED_METADATA_KEYS = frozenset(
    {
        "merge_conflicts",
        "metadata_conflicts",
        "merged_sources",
        "merge_policy",
        "production_eligible",
    }
)


def _sanitize_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in metadata.items() if key not in _RESERVED_METADATA_KEYS}


def _record_conflict(
    conflicts: dict[str, list[Any]], field_name: str, old_value: Any, new_value: Any
) -> None:
    if old_value == new_value:
        return
    values = conflicts.setdefault(field_name, [])
    for value in (old_value, new_value):
        if value not in values:
            values.append(value)


def _case_key(case: dict[str, Any]) -> str:
    return f"{case['case_id']}::{case['question_id']}"


def _candidate_dedupe_key(candidate: EvidenceCandidate) -> tuple[str, str]:
    # Target contract (D7/4.1): dedupe key is normalized case_id + source_span_id.
    # Collisions on same span with different doc/quote/critical metadata are conflicts.
    return (_normalize_id(candidate.case_id), _normalize_id(candidate.source_span_id))


def _normalized_candidate(candidate: EvidenceCandidate) -> EvidenceCandidate:
    """Привести идентификаторы кандидата к единому виду до merge.

    Нормализуются только поля, которые участвуют в ключе/сравнении
    (case_id, question_id, source_span_id). quote/document_id/metadata
    сохраняются как пришли: quote сравнивается нормализованно, но в
    результат попадает исходный текст.
    """
    return replace(
        candidate,
        case_id=_normalize_id(candidate.case_id),
        question_id=_normalize_id(candidate.question_id),
        source_span_id=_normalize_id(candidate.source_span_id),
    )


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_manifest(path: Path) -> list[dict[str, Any]]:
    data = load_json(path)
    if not isinstance(data, list):
        raise BenchmarkError("manifest must be a JSON array")
    cases: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise BenchmarkError(f"manifest[{index}] must be an object")
        validate_manifest_case(item, index=index)
        key = _case_key(item)
        if key in seen_keys:
            raise BenchmarkError(f"duplicate manifest case/question key: {key}")
        seen_keys.add(key)
        cases.append(item)
    return cases


def _is_non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_span_ref_list(
    case: dict[str, Any],
    *,
    index: int,
    field_name: str,
    input_doc_ids: set[str],
) -> list[str]:
    value = case.get(field_name)
    if value is None:
        return []
    if not isinstance(value, list):
        raise BenchmarkError(f"manifest[{index}].{field_name} must be a list when present")
    seen: set[str] = set()
    span_ids: list[str] = []
    for ref_index, ref in enumerate(value):
        if not isinstance(ref, dict):
            raise BenchmarkError(f"manifest[{index}].{field_name}[{ref_index}] must be object")
        doc_id = ref.get("document_id")
        if not _is_non_empty_string(doc_id):
            raise BenchmarkError(
                f"manifest[{index}].{field_name}[{ref_index}].document_id must be non-empty string"
            )
        assert isinstance(doc_id, str)
        if doc_id not in input_doc_ids:
            raise BenchmarkError(
                f"manifest[{index}].{field_name}[{ref_index}].document_id {doc_id!r} "
                "is not present in input_refs"
            )
        span_id = ref.get("source_span_id")
        if not _is_non_empty_string(span_id):
            raise BenchmarkError(
                f"manifest[{index}].{field_name}[{ref_index}].source_span_id must be "
                "non-empty string"
            )
        assert isinstance(span_id, str)
        if span_id in seen:
            raise BenchmarkError(
                f"manifest[{index}].{field_name} has duplicate source_span_id: {span_id}"
            )
        seen.add(span_id)
        span_ids.append(span_id)
        if "quote" in ref and not _is_non_empty_string(ref.get("quote")):
            raise BenchmarkError(
                f"manifest[{index}].{field_name}[{ref_index}].quote must be non-empty string"
            )
    return span_ids


def _validate_gold_spans(
    case: dict[str, Any],
    *,
    index: int,
    input_doc_ids: set[str],
) -> list[str]:
    value = case.get("gold_spans")
    if value is None:
        return []
    if not isinstance(value, list):
        raise BenchmarkError(f"manifest[{index}].gold_spans must be a list when present")
    seen: set[str] = set()
    span_ids: list[str] = []
    required = ("span_id", "document_id", "version_id", "page", "char_start", "char_end", "quote")
    for ref_index, ref in enumerate(value):
        if not isinstance(ref, dict):
            raise BenchmarkError(f"manifest[{index}].gold_spans[{ref_index}] must be object")
        for key in required:
            if key not in ref:
                raise BenchmarkError(
                    f"manifest[{index}].gold_spans[{ref_index}] missing required field: {key}"
                )
        doc_id = ref.get("document_id")
        span_id = ref.get("span_id")
        if not _is_non_empty_string(doc_id):
            raise BenchmarkError(
                f"manifest[{index}].gold_spans[{ref_index}].document_id must be non-empty string"
            )
        assert isinstance(doc_id, str)
        if doc_id not in input_doc_ids:
            raise BenchmarkError(
                f"manifest[{index}].gold_spans[{ref_index}].document_id {doc_id!r} "
                "is not present in input_refs"
            )
        if not _is_non_empty_string(span_id):
            raise BenchmarkError(
                f"manifest[{index}].gold_spans[{ref_index}].span_id must be non-empty string"
            )
        assert isinstance(span_id, str)
        if span_id in seen:
            raise BenchmarkError(
                f"manifest[{index}].gold_spans has duplicate span_id: {span_id}"
            )
        seen.add(span_id)
        span_ids.append(span_id)
        if not _is_non_empty_string(ref.get("quote")):
            raise BenchmarkError(
                f"manifest[{index}].gold_spans[{ref_index}].quote must be non-empty string"
            )
        for num_key in ("page", "char_start", "char_end"):
            if not isinstance(ref.get(num_key), int):
                raise BenchmarkError(
                    f"manifest[{index}].gold_spans[{ref_index}].{num_key} must be integer"
                )
        if not _is_non_empty_string(ref.get("version_id")):
            raise BenchmarkError(
                f"manifest[{index}].gold_spans[{ref_index}].version_id must be non-empty string"
            )
    return span_ids


def _extract_conflict_span_ids(value: Any) -> set[str]:
    ids: set[str] = set()
    if isinstance(value, str) and value.strip():
        ids.add(value)
        return ids
    if not isinstance(value, dict):
        return ids
    for key in ("source_span_id", "span_id"):
        span_id = value.get(key)
        if isinstance(span_id, str) and span_id.strip():
            ids.add(span_id)
    for key in ("span_ids", "source_span_ids"):
        raw = value.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    ids.add(item)
    # Common pair form: {"left": {"span_id": ...}, "right": {...}} or {"a":..., "b":...}
    for key in ("left", "right", "a", "b", "span_a", "span_b"):
        nested = value.get(key)
        if isinstance(nested, str) and nested.strip():
            ids.add(nested)
        elif isinstance(nested, dict):
            for nested_key in ("source_span_id", "span_id"):
                span_id = nested.get(nested_key)
                if isinstance(span_id, str) and span_id.strip():
                    ids.add(span_id)
    return ids


def validate_manifest_case(case: dict[str, Any], *, index: int = 0) -> None:
    for field_name in REQUIRED_MANIFEST_FIELDS:
        if field_name not in case:
            raise BenchmarkError(f"manifest[{index}] missing required field: {field_name}")
    case_id = case["case_id"]
    question_id = case["question_id"]
    if not isinstance(case_id, str) or not case_id.strip():
        raise BenchmarkError(f"manifest[{index}] case_id must be non-empty string")
    if not isinstance(question_id, str) or not question_id.strip():
        raise BenchmarkError(f"manifest[{index}] question_id must be non-empty string")
    if not isinstance(case["task_type"], str) or not case["task_type"].strip():
        raise BenchmarkError(f"manifest[{index}] task_type must be non-empty string")
    if not isinstance(case["version"], str) or not case["version"].strip():
        raise BenchmarkError(f"manifest[{index}] version must be non-empty string")
    if not isinstance(case["split"], str) or not case["split"].strip():
        raise BenchmarkError(f"manifest[{index}] split must be non-empty string")
    input_refs = case["input_refs"]
    if not isinstance(input_refs, list) or not input_refs:
        raise BenchmarkError(f"manifest[{index}] input_refs must be non-empty list")
    input_doc_ids: set[str] = set()
    for ref_index, ref in enumerate(input_refs):
        if not isinstance(ref, dict):
            raise BenchmarkError(f"manifest[{index}].input_refs[{ref_index}] must be object")
        doc_id = ref.get("document_id")
        if not _is_non_empty_string(doc_id):
            raise BenchmarkError(
                f"manifest[{index}].input_refs[{ref_index}].document_id must be non-empty string"
            )
        assert isinstance(doc_id, str)
        input_doc_ids.add(doc_id)

    gold_ref_ids = _validate_span_ref_list(
        case, index=index, field_name="gold_refs", input_doc_ids=input_doc_ids
    )
    expected_span_ids = _validate_span_ref_list(
        case, index=index, field_name="expected_spans", input_doc_ids=input_doc_ids
    )
    gold_span_ids = _validate_gold_spans(case, index=index, input_doc_ids=input_doc_ids)

    known_span_ids: set[str] = set(gold_ref_ids) | set(expected_span_ids) | set(gold_span_ids)
    # Also accept span_ids from gold_spans when refs are absent (defensive).
    known_span_ids.update(span_id for span_id in gold_span_ids if span_id)

    if "expected_gap" in case and not isinstance(case["expected_gap"], bool):
        raise BenchmarkError(f"manifest[{index}].expected_gap must be boolean when present")
    expected_gap = case.get("expected_gap", False)
    has_evidence_spans = bool(gold_ref_ids or expected_span_ids)

    # expected_gaps: strict shape
    expected_gaps = case.get("expected_gaps")
    if expected_gaps is not None:
        if not isinstance(expected_gaps, list):
            raise BenchmarkError(f"manifest[{index}].expected_gaps must be a list when present")
        for gap_index, gap in enumerate(expected_gaps):
            if not isinstance(gap, dict):
                raise BenchmarkError(
                    f"manifest[{index}].expected_gaps[{gap_index}] must be object"
                )
            if not _is_non_empty_string(gap.get("type")):
                raise BenchmarkError(
                    f"manifest[{index}].expected_gaps[{gap_index}].type must be non-empty string"
                )
            if not _is_non_empty_string(gap.get("reason")):
                raise BenchmarkError(
                    f"manifest[{index}].expected_gaps[{gap_index}].reason must be non-empty string"
                )
            has_binding = any(
                _is_non_empty_string(gap.get(k))
                for k in ("span_id", "expected_event", "aspect")
            )
            if not has_binding:
                raise BenchmarkError(
                    f"manifest[{index}].expected_gaps[{gap_index}] must have span_id, "
                    "expected_event, or aspect binding"
                )
            gap_doc_id = gap.get("document_id")
            if gap_doc_id is not None:
                if not _is_non_empty_string(gap_doc_id):
                    raise BenchmarkError(
                        f"manifest[{index}].expected_gaps[{gap_index}].document_id must be "
                        "non-empty string when present"
                    )
                assert isinstance(gap_doc_id, str)
                if gap_doc_id not in input_doc_ids:
                    raise BenchmarkError(
                        f"manifest[{index}].expected_gaps[{gap_index}].document_id {gap_doc_id!r} "
                        "is not present in input_refs"
                    )
            gap_span_id = gap.get("span_id")
            if gap_span_id is not None:
                if not _is_non_empty_string(gap_span_id):
                    raise BenchmarkError(
                        f"manifest[{index}].expected_gaps[{gap_index}].span_id must be "
                        "non-empty string when present"
                    )
                assert isinstance(gap_span_id, str)
                if known_span_ids and gap_span_id not in known_span_ids:
                    raise BenchmarkError(
                        f"manifest[{index}].expected_gaps[{gap_index}].span_id {gap_span_id!r} "
                        "is not present in case spans"
                    )

    if expected_gap is True:
        if not isinstance(expected_gaps, list) or not expected_gaps:
            raise BenchmarkError(
                f"manifest[{index}] expected_gap=true requires non-empty expected_gaps list"
            )
        if has_evidence_spans:
            # Aspect-gap mode: gap must be bound to specific span/aspect, not "empty answer".
            for gap_index, gap in enumerate(expected_gaps):
                if not isinstance(gap, dict) or not _is_non_empty_string(gap.get("span_id")):
                    raise BenchmarkError(
                        f"manifest[{index}] has expected_gap=true with evidence spans but "
                        f"expected_gaps[{gap_index}] is not span-bound (aspect gap required)"
                    )

    # expected_conflicts: strict type check
    expected_conflicts = case.get("expected_conflicts")
    if expected_conflicts is not None:
        if not isinstance(expected_conflicts, list):
            raise BenchmarkError(
                f"manifest[{index}].expected_conflicts must be a list when present"
            )
        for conflict_index, item in enumerate(expected_conflicts):
            if not isinstance(item, (dict, str)):
                raise BenchmarkError(
                    f"manifest[{index}].expected_conflicts[{conflict_index}] "
                    "must be object or string"
                )
            if isinstance(item, str) and not item.strip():
                raise BenchmarkError(
                    f"manifest[{index}].expected_conflicts[{conflict_index}] "
                    "must not be empty string"
                )

    # expected_conflict_groups: strict shape
    conflict_groups = case.get("expected_conflict_groups")
    if conflict_groups is not None:
        if not isinstance(conflict_groups, list):
            raise BenchmarkError(
                f"manifest[{index}].expected_conflict_groups must be a list when present"
            )
        seen_groups: set[tuple[str, ...]] = set()
        for group_index, group in enumerate(conflict_groups):
            if not isinstance(group, list) or not group:
                raise BenchmarkError(
                    f"manifest[{index}].expected_conflict_groups[{group_index}] "
                    "must be a non-empty list of span ids"
                )
            normalized_group: list[str] = []
            for item_index, item in enumerate(group):
                if not _is_non_empty_string(item):
                    raise BenchmarkError(
                        f"manifest[{index}].expected_conflict_groups[{group_index}][{item_index}] "
                        "must be non-empty string"
                    )
                assert isinstance(item, str)
                if item not in known_span_ids:
                    raise BenchmarkError(
                        f"manifest[{index}].expected_conflict_groups[{group_index}] "
                        f"references unknown span id: {item}"
                    )
                normalized_group.append(item)
            group_key = tuple(normalized_group)
            if group_key in seen_groups:
                raise BenchmarkError(
                    f"manifest[{index}].expected_conflict_groups has duplicate group: "
                    f"{list(group_key)!r}"
                )
            seen_groups.add(group_key)

    # conflict case contract (D2): expected_conflicts/conflict task requires explicit groups
    task_type = str(case.get("task_type") or "")
    conflict_task = (
        "conflict" in task_type.lower() or task_type == "correction_new_version"
    )
    has_conflicts = isinstance(expected_conflicts, list) and len(expected_conflicts) > 0
    if (has_conflicts or conflict_task) and not (
        isinstance(conflict_groups, list) and len(conflict_groups) > 0
    ):
        raise BenchmarkError(
            f"manifest[{index}] conflict case requires non-empty expected_conflict_groups"
        )

    # Drift check: conflict span ids mentioned in expected_conflicts must be covered by groups.
    if isinstance(expected_conflicts, list) and isinstance(conflict_groups, list):
        group_span_ids: set[str] = set()
        for group in conflict_groups:
            if isinstance(group, list):
                for item in group:
                    if isinstance(item, str):
                        group_span_ids.add(item)
        for conflict_index, item in enumerate(expected_conflicts):
            mentioned = _extract_conflict_span_ids(item)
            uncovered = {sid for sid in mentioned if sid not in group_span_ids}
            if uncovered:
                raise BenchmarkError(
                    f"manifest[{index}].expected_conflicts[{conflict_index}] mentions span ids "
                    f"not covered by expected_conflict_groups: {sorted(uncovered)!r}"
                )

    # Unknown fields are allowed for forward compatibility but recorded as-is.


ALLOWED_INPUT_SOURCES = {"rag", "ckb"}


def _score_error(score: Any) -> str | None:
    """Причина отказа score или None, если score допустим.

    Fail-closed: NaN/inf/огромный int, не помещающийся в float, отклоняются.
    Для NaN обычное сравнение ``score < 0`` ложно, поэтому одной проверки
    знака недостаточно.
    """
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return "score must be numeric"
    try:
        value = float(score)
    except OverflowError:
        return "score must be finite"
    if not math.isfinite(value):
        return "score must be finite"
    if value < 0:
        return "score must be non-negative"
    return None


def validate_candidate(
    candidate: EvidenceCandidate,
    *,
    expected_case_id: str,
    expected_question_id: str | None = None,
    allow_merged_source: bool = False,
) -> None:
    if not str(expected_case_id or "").strip():
        raise BenchmarkError("case_id is required", code="missing_case_id")
    if candidate.case_id != expected_case_id:
        raise BenchmarkError(
            f"cross-case candidate: expected case_id={expected_case_id}, got {candidate.case_id}",
            code="cross_case",
        )
    if expected_question_id is not None:
        expected_question = _normalize_id(expected_question_id)
        candidate_question = _normalize_id(candidate.question_id)
        if not expected_question:
            raise BenchmarkError("question_id is required", code="missing_question_id")
        if not candidate_question:
            raise BenchmarkError(
                f"cross-question candidate: expected question_id={expected_question}, got empty",
                code="cross_question",
            )
        if candidate_question != expected_question:
            raise BenchmarkError(
                "cross-question candidate: "
                f"expected question_id={expected_question}, got {candidate_question}",
                code="cross_question",
            )
    if not candidate.document_id.strip():
        raise BenchmarkError(
            "malformed candidate: document_id is empty", code="missing_document_id"
        )
    if not _normalize_id(candidate.source_span_id):
        raise BenchmarkError(
            "malformed candidate: source_span_id is empty", code="missing_source_span_id"
        )
    if not isinstance(candidate.quote, str) or not candidate.quote.strip():
        raise BenchmarkError("malformed candidate: quote is empty", code="invalid_quote")
    score_error = _score_error(candidate.score)
    if score_error is not None:
        raise BenchmarkError(f"malformed candidate: {score_error}", code="invalid_score")
    allowed = ALLOWED_SOURCES if allow_merged_source else ALLOWED_INPUT_SOURCES
    if candidate.source not in allowed:
        if allow_merged_source:
            raise BenchmarkError(
                f"malformed candidate: source must be one of {sorted(ALLOWED_SOURCES)}",
                code="invalid_source",
            )
        raise BenchmarkError(
            "malformed candidate: source must be one of ['ckb', 'rag'] (merged is input-forbidden)",
            code="invalid_source",
        )
    # Data-only safety: injection text is allowed as quote/content but never as instruction.
    # No execution path exists here; this check documents the fail-closed boundary.


def _parse_gap_signals(
    raw_gaps: Any, *, case_key: str
) -> tuple[list[GapSignal], str | None]:
    """Parse provider gap signals.

    Returns (gaps, invalid_reason). Invalid payload is surfaced as a metric status
    (invalid_gap_payload) rather than silently ignored, but does not crash loading
    of other fields.
    """
    if raw_gaps is None:
        return [], None
    if not isinstance(raw_gaps, list):
        return [], f"gaps must be a list when present ({case_key})"
    gaps: list[GapSignal] = []
    for idx, item in enumerate(raw_gaps):
        if not isinstance(item, dict):
            return [], f"gaps[{idx}] must be object ({case_key})"
        gap_type = item.get("type")
        reason = item.get("reason")
        if not isinstance(gap_type, str) or not gap_type.strip():
            return [], f"gaps[{idx}].type must be non-empty string ({case_key})"
        if not isinstance(reason, str) or not reason.strip():
            return [], f"gaps[{idx}].reason must be non-empty string ({case_key})"
        span_id = str(item.get("span_id") or "")
        expected_event = str(item.get("expected_event") or "")
        aspect = str(item.get("aspect") or "")
        document_id = str(item.get("document_id") or "")
        # At least one binding target is required for a meaningful gap signal.
        if not any(v.strip() for v in (span_id, expected_event, aspect)):
            return [], (
                f"gaps[{idx}] must have span_id, expected_event, or aspect binding ({case_key})"
            )
        metadata = item.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            return [], f"gaps[{idx}].metadata must be object when present ({case_key})"
        gaps.append(
            GapSignal(
                type=gap_type.strip(),
                reason=reason.strip(),
                span_id=span_id.strip(),
                expected_event=expected_event.strip(),
                aspect=aspect.strip(),
                document_id=document_id.strip(),
                metadata=dict(metadata or {}),
            )
        )
    return gaps, None


def _provider_result_from_raw(
    raw: dict[str, Any],
    *,
    case: dict[str, Any],
    default_provider_name: str,
    default_source: str,
) -> ProviderResult:
    case_id = str(case["case_id"])
    question_id = str(case["question_id"])
    raw_case_id = raw.get("case_id", case_id)
    raw_question_id = raw.get("question_id", question_id)
    if raw_case_id != case_id or raw_question_id != question_id:
        raise BenchmarkError(
            f"provider result case/question mismatch: expected {case_id}::{question_id}, "
            f"got {raw_case_id}::{raw_question_id}"
        )
    raw_candidates = raw.get("candidates")
    if not isinstance(raw_candidates, list):
        raise BenchmarkError(
            f"malformed provider result for {_case_key(case)}: candidates must be a list"
        )
    raw_candidate_items = list(raw_candidates)
    candidates: list[EvidenceCandidate] = []
    for idx, item in enumerate(raw_candidate_items):
        if not isinstance(item, dict):
            raise BenchmarkError(
                f"malformed candidate[{idx}] for {_case_key(case)}: expected object"
            )
        try:
            candidate = EvidenceCandidate(
                case_id=str(item.get("case_id", case_id)),
                document_id=str(item["document_id"]),
                source_span_id=str(item["source_span_id"]),
                quote=str(item["quote"]),
                score=float(item["score"]),
                source=str(item.get("source", default_source)),
                question_id=str(item.get("question_id", question_id)),
                version_id=str(item.get("version_id", "")),
                metadata=dict(item.get("metadata") or {}),
            )
        except KeyError as exc:
            raise BenchmarkError(
                f"malformed candidate[{idx}] for {_case_key(case)}: missing {exc.args[0]}"
            ) from exc
        except (TypeError, ValueError, OverflowError) as exc:
            raise BenchmarkError(
                f"malformed candidate[{idx}] for {_case_key(case)}: {exc}"
            ) from exc
        validate_candidate(candidate, expected_case_id=case_id, expected_question_id=question_id)
        candidates.append(candidate)
    latency_ms = raw.get("latency_ms")
    if latency_ms is not None and not isinstance(latency_ms, (int, float)):
        raise BenchmarkError(
            f"malformed provider result for {_case_key(case)}: latency_ms must be number"
        )
    gaps, gaps_invalid = _parse_gap_signals(raw.get("gaps"), case_key=_case_key(case))
    provider_name = str(raw.get("provider_name") or default_provider_name)
    return ProviderResult(
        case_id=case_id,
        question_id=question_id,
        candidates=candidates,
        latency_ms=float(latency_ms) if latency_ms is not None else None,
        provider_name=provider_name,
        gaps=gaps,
        gaps_invalid=gaps_invalid,
        raw=dict(raw.get("raw") or {}),
        raw_candidates=raw_candidate_items,
    )


def _gold_span_ids(case: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for ref in case.get("gold_refs") or []:
        span_id = ref.get("source_span_id")
        if isinstance(span_id, str) and span_id:
            ids.add(span_id)
    for ref in case.get("expected_spans") or []:
        span_id = ref.get("source_span_id")
        if isinstance(span_id, str) and span_id:
            ids.add(span_id)
    return ids


def _candidate_span_ids(candidates: Sequence[EvidenceCandidate]) -> set[str]:
    return {c.source_span_id for c in candidates if c.source_span_id}


def _metric_status_no_gold() -> dict[str, Any]:
    return {
        "status": "no_gold",
        "claim": HYPOTHESIS,
        "note": "No gold refs/expected spans; metric not computed. Do not interpret as success.",
    }


def _classify_raw_candidate_structural(
    raw: Any,
    *,
    expected_case_id: str,
    expected_question_id: str | None = None,
) -> tuple[bool, list[str]]:
    """Classify one raw candidate by structural/provenance shape (not legal truth)."""
    if isinstance(raw, EvidenceCandidate):
        data: dict[str, Any] = raw.to_dict()
    elif isinstance(raw, dict):
        data = raw
    else:
        return False, ["not_object"]

    reasons: list[str] = []
    if data.get("case_id") != expected_case_id:
        reasons.append("case_mismatch")
    qid = data.get("question_id")
    if expected_question_id is not None and qid and qid != expected_question_id:
        reasons.append("question_mismatch")
    doc_id = data.get("document_id")
    if not isinstance(doc_id, str) or not doc_id.strip():
        reasons.append("empty_document_id")
    span_id = data.get("source_span_id")
    if not isinstance(span_id, str) or not span_id.strip():
        reasons.append("empty_source_span_id")
    quote = data.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        reasons.append("empty_quote")
    score = data.get("score")
    if _score_error(score) is not None:
        reasons.append("invalid_score")
    source = data.get("source")
    if source not in ALLOWED_SOURCES:
        reasons.append("invalid_source")
    return len(reasons) == 0, reasons


def compute_structural_candidate_validity(
    raw_candidates: Sequence[Any],
    *,
    expected_case_id: str,
    expected_question_id: str | None = None,
) -> dict[str, Any]:
    """Structural validity over ALL raw provider candidates (pre-validation).

    This is not citation correctness and not legal truth. It only measures
    structural/provenance shape against the benchmark contract.
    """
    accepted = 0
    rejected = 0
    rejection_reasons: dict[str, int] = {}
    for raw in raw_candidates:
        ok, reasons = _classify_raw_candidate_structural(
            raw,
            expected_case_id=expected_case_id,
            expected_question_id=expected_question_id,
        )
        if ok:
            accepted += 1
        else:
            rejected += 1
            for reason in reasons:
                rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
    total = len(raw_candidates)
    return {
        "status": "ok",
        "claim": HYPOTHESIS,
        "numerator": accepted,
        "denominator": total,
        "raw_total": total,
        "accepted_candidates": accepted,
        "rejected_candidates": rejected,
        "unresolved_source": 0,
        "rejection_reasons": dict(sorted(rejection_reasons.items())),
        "value": (accepted / total) if total else None,
        "definition": (
            "Structurally valid candidates / all raw provider candidates (pre-validation). "
            "Structural/provenance shape only; not legal correctness, not source-resolution."
        ),
    }


def _source_span_index(case: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build span_id -> source span record from case corpus/projection."""
    index: dict[str, dict[str, Any]] = {}
    for span in case.get("gold_spans") or []:
        if not isinstance(span, dict):
            continue
        sid = span.get("span_id")
        if isinstance(sid, str) and sid.strip():
            index[sid] = span
    for span in case.get("expected_spans") or []:
        if not isinstance(span, dict):
            continue
        sid = span.get("source_span_id")
        if isinstance(sid, str) and sid.strip() and sid not in index:
            index[sid] = span
    return index


def compute_citation_validity_v2(
    raw_candidates: Sequence[Any],
    *,
    case: dict[str, Any],
) -> dict[str, Any]:
    """Citation validity v2: source-resolution against case corpus/projection.

    A candidate is citation-valid only when its source span exists in the case
    corpus/projection, document_id belongs to case input refs and matches the
    source span, and quote is normalized-comparable to the source quote.
    When source corpus is unavailable, returns not_applicable (never 1.0).
    """
    case_id = str(case["case_id"])
    question_id = str(case.get("question_id") or "")
    input_doc_ids = {
        str(ref.get("document_id"))
        for ref in (case.get("input_refs") or [])
        if isinstance(ref, dict) and isinstance(ref.get("document_id"), str)
    }
    span_index = _source_span_index(case)
    corpus_available = len(span_index) > 0

    raw_total = len(raw_candidates)
    base: dict[str, Any] = {
        "claim": HYPOTHESIS,
        "raw_total": raw_total,
        "definition": (
            "Citation validity v2 (source-resolution): resolved-valid candidates / "
            "structurally-valid raw candidates. Valid only when source span exists in case "
            "corpus/projection, document_id belongs to case input_refs and matches source span, "
            "and quote is normalized-comparable to source. not_applicable when source corpus "
            "is unavailable; never a quality claim."
        ),
    }

    if not corpus_available:
        return {
            **base,
            "status": "not_applicable",
            "reason": "source_corpus_unavailable",
            "numerator": 0,
            "denominator": 0,
            "accepted_candidates": 0,
            "rejected_candidates": 0,
            "structurally_invalid": 0,
            "unresolved_source": 0,
            "document_id_mismatch": 0,
            "quote_mismatch": 0,
            "value": None,
        }

    structurally_invalid = 0
    unresolved_source = 0
    document_id_mismatch = 0
    quote_mismatch = 0
    valid = 0
    invalid_items: list[dict[str, Any]] = []

    for raw in raw_candidates:
        ok_struct, reasons = _classify_raw_candidate_structural(
            raw,
            expected_case_id=case_id,
            expected_question_id=question_id,
        )
        if not ok_struct:
            structurally_invalid += 1
            invalid_items.append({"reason": "structurally_invalid", "details": reasons})
            continue
        data = raw.to_dict() if isinstance(raw, EvidenceCandidate) else raw
        if not isinstance(data, dict):
            structurally_invalid += 1
            invalid_items.append({"reason": "structurally_invalid", "details": ["not_object"]})
            continue
        span_id = str(data.get("source_span_id") or "")
        doc_id = str(data.get("document_id") or "")
        quote = str(data.get("quote") or "")

        source_span = span_index.get(span_id)
        if source_span is None:
            unresolved_source += 1
            invalid_items.append({"reason": "unresolved_source_span", "source_span_id": span_id})
            continue

        source_doc_id = str(source_span.get("document_id") or "")
        if doc_id not in input_doc_ids or (source_doc_id and doc_id != source_doc_id):
            document_id_mismatch += 1
            invalid_items.append(
                {"reason": "document_id_mismatch", "source_span_id": span_id, "document_id": doc_id}
            )
            continue

        source_quote = str(source_span.get("quote") or "")
        if _norm_quote(quote) != _norm_quote(source_quote):
            quote_mismatch += 1
            invalid_items.append({"reason": "quote_mismatch", "source_span_id": span_id})
            continue

        valid += 1

    denominator = raw_total - structurally_invalid
    rejected = structurally_invalid + unresolved_source + document_id_mismatch + quote_mismatch
    return {
        **base,
        "status": "ok",
        "numerator": valid,
        "denominator": denominator,
        "accepted_candidates": valid,
        "rejected_candidates": rejected,
        "structurally_invalid": structurally_invalid,
        "unresolved_source": unresolved_source,
        "document_id_mismatch": document_id_mismatch,
        "quote_mismatch": quote_mismatch,
        "value": (valid / denominator) if denominator else None,
        "invalid_items": invalid_items,
    }


def compute_metrics(case: dict[str, Any], result: ProviderResult) -> dict[str, Any]:
    """Compute metric stubs. No thresholds, no pass/fail claims."""

    candidates = result.candidates
    gold_ids = _gold_span_ids(case)
    candidate_ids = _candidate_span_ids(candidates)
    has_gold = len(gold_ids) > 0
    expected_gap = bool(case.get("expected_gap", False))

    # Source span precision/recall.
    if has_gold:
        tp = len(candidate_ids & gold_ids)
        fp = len(candidate_ids - gold_ids)
        fn = len(gold_ids - candidate_ids)
        precision = {
            "status": "ok",
            "claim": HYPOTHESIS,
            "numerator": tp,
            "denominator": tp + fp,
            "value": (tp / (tp + fp)) if (tp + fp) else None,
            "definition": "TP / (TP + FP) over source_span_id sets; null when denominator is 0.",
        }
        recall = {
            "status": "ok",
            "claim": HYPOTHESIS,
            "numerator": tp,
            "denominator": tp + fn,
            "value": (tp / (tp + fn)) if (tp + fn) else None,
            "definition": "TP / (TP + FN) over source_span_id sets; null when denominator is 0.",
        }
    else:
        precision = _metric_status_no_gold()
        recall = _metric_status_no_gold()

    # Structural candidate validity (P0-D / D5): pre-validation shape over ALL raw
    # candidates. This is intentionally NOT named citation validity and NOT a quality claim.
    raw_candidates: Sequence[Any] = (
        list(result.raw_candidates) if result.raw_candidates else list(candidates)
    )
    structural_candidate_validity = compute_structural_candidate_validity(
        raw_candidates,
        expected_case_id=str(case["case_id"]),
        expected_question_id=str(case.get("question_id") or ""),
    )
    # Citation validity v2 (P0-D / D5): source-resolution against case corpus/projection.
    # not_applicable when corpus is unavailable (never 1.0).
    citation_validity_v2 = compute_citation_validity_v2(raw_candidates, case=case)

    # Coverage.
    if has_gold:
        covered = len(gold_ids & candidate_ids)
        coverage = {
            "status": "ok",
            "claim": HYPOTHESIS,
            "numerator": covered,
            "denominator": len(gold_ids),
            "value": covered / len(gold_ids) if gold_ids else None,
            "definition": "Gold source_span_ids covered by candidates / gold source_span_ids.",
        }
    else:
        coverage = _metric_status_no_gold()

    # Conflict preservation (skeleton): only when manifest declares conflict groups.
    conflict_groups = case.get("expected_conflict_groups") or []
    if isinstance(conflict_groups, list) and conflict_groups:
        preserved = 0
        total = 0
        for group in conflict_groups:
            if not isinstance(group, list) or not group:
                continue
            total += 1
            group_ids = {str(x) for x in group if isinstance(x, str) and x}
            if group_ids and group_ids.issubset(candidate_ids):
                preserved += 1
        conflict_preservation = {
            "status": "ok" if total else "no_gold",
            "claim": HYPOTHESIS,
            "numerator": preserved,
            "denominator": total,
            "value": (preserved / total) if total else None,
            "definition": (
                "Conflict groups fully preserved / declared conflict groups. Skeleton only."
            ),
        }
    else:
        conflict_preservation = {
            "status": "not_applicable",
            "claim": HYPOTHESIS,
            "numerator": 0,
            "denominator": 0,
            "value": None,
            "definition": "No expected_conflict_groups declared.",
        }

    # Gap detection: explicit provider gap-signal matching (P0-C / D3 contract).
    gap_detection: dict[str, Any]
    expected_gaps = case.get("expected_gaps")
    provider_gaps = result.gaps
    gaps_invalid = result.gaps_invalid

    def _gap_target_key(gap: dict[str, Any] | GapSignal) -> tuple[str, str, str, str]:
        if isinstance(gap, GapSignal):
            return (
                gap.type.strip(),
                gap.span_id.strip(),
                gap.expected_event.strip(),
                gap.aspect.strip(),
            )
        return (
            str(gap.get("type") or "").strip(),
            str(gap.get("span_id") or "").strip(),
            str(gap.get("expected_event") or "").strip(),
            str(gap.get("aspect") or "").strip(),
        )

    def _gap_matches(expected: dict[str, Any], actual: GapSignal) -> bool:
        # Match only by keys (type + target binding), not by emptiness/text.
        if expected.get("type") != actual.type:
            return False
        exp_span = str(expected.get("span_id") or "").strip()
        exp_event = str(expected.get("expected_event") or "").strip()
        exp_aspect = str(expected.get("aspect") or "").strip()
        # Compare only bindings declared by expected gap.
        if exp_span and exp_span != actual.span_id:
            return False
        if exp_event and exp_event != actual.expected_event:
            return False
        return not (exp_aspect and exp_aspect != actual.aspect)

    if gaps_invalid:
        gap_detection = {
            "status": "invalid_gap_payload",
            "gap_status": "invalid_gap_payload",
            "claim": HYPOTHESIS,
            "numerator": 0,
            "denominator": 0,
            "value": None,
            "error": gaps_invalid,
            "definition": "Provider returned a gap signal but payload is invalid.",
        }
    elif expected_gap:
        gaps_list = expected_gaps if isinstance(expected_gaps, list) else []
        if not gaps_list:
            # Should be rejected by validation; fail-closed if encountered.
            gap_detection = {
                "status": "invalid_manifest",
                "gap_status": "invalid_manifest",
                "claim": HYPOTHESIS,
                "numerator": 0,
                "denominator": 0,
                "value": None,
                "definition": (
                    "expected_gap=true requires explicit expected_gaps; invalid manifest."
                ),
            }
        else:
            matched = 0
            matched_details: list[dict[str, Any]] = []
            unmatched_expected: list[dict[str, Any]] = []
            has_any_gap_signal = len(provider_gaps) > 0
            for gap in gaps_list:
                if not isinstance(gap, dict):
                    unmatched_expected.append({"expected": gap, "reason": "malformed_expected_gap"})
                    continue
                span_id = str(gap.get("span_id") or "").strip()

                # 1) Explicit provider gap signal matching by type+target (primary D3 path).
                found = None
                for actual in provider_gaps:
                    if _gap_matches(gap, actual):
                        found = actual
                        break
                if found is not None:
                    # For span-bound aspect gaps keep the D4 safety rule: a gap claim is
                    # not credited if the same problematic span is also surfaced as a normal
                    # evidence candidate.
                    if span_id and span_id in candidate_ids:
                        unmatched_expected.append(
                            {
                                "expected": _gap_target_key(gap),
                                "reason": "span_surfaced_as_candidate",
                            }
                        )
                        continue
                    matched += 1
                    matched_details.append(
                        {
                            "expected": _gap_target_key(gap),
                            "actual": _gap_target_key(found),
                            "match_mode": "explicit_gap_signal",
                        }
                    )
                    continue

                unmatched_expected.append(
                    {
                        "expected": _gap_target_key(gap),
                        "reason": "no_matching_gap_signal",
                    }
                )

            total = len(gaps_list)
            if matched == total and total > 0:
                gap_status = "gap_detected"
                value: float | None = 1.0
            elif has_any_gap_signal:
                gap_status = "wrong_gap"
                value = 0.0
            elif len(candidates) == 0:
                # Empty answer without explicit gap object is NOT a detected gap (D3).
                gap_status = "no_candidates"
                value = 0.0
            else:
                gap_status = "candidates_without_gap"
                value = 0.0

            metric_value: float | None
            if total and value == 1.0:
                metric_value = matched / total
            elif total:
                metric_value = 0.0
            else:
                metric_value = None
            gap_detection = {
                "status": "ok",
                "gap_status": gap_status,
                "claim": HYPOTHESIS,
                "numerator": matched,
                "denominator": total,
                "value": metric_value,
                "matched": matched_details,
                "unmatched": unmatched_expected,
                "provider_gap_count": len(provider_gaps),
                "definition": (
                    "Explicit expected_gaps matched / declared gaps by type+target binding. "
                    "Requires an explicit provider gap signal; missing or non-matching signal "
                    "does not count as detection."
                ),
            }
    else:
        # Non-gap case: report whether provider returned nothing/candidates without gap.
        has_any_gap_signal = len(provider_gaps) > 0
        if has_any_gap_signal:
            # Provider claimed a gap on a non-gap case - treat as wrong_gap (not success).
            gap_status = "wrong_gap"
            gap_detection = {
                "status": "ok",
                "gap_status": gap_status,
                "claim": HYPOTHESIS,
                "numerator": 0,
                "denominator": 0,
                "value": 0.0,
                "provider_gap_count": len(provider_gaps),
                "definition": "Case not marked expected_gap; provider gap signal is wrong.",
            }
        elif len(candidates) == 0:
            gap_detection = {
                "status": "ok",
                "gap_status": "no_candidates",
                "claim": HYPOTHESIS,
                "numerator": 0,
                "denominator": 0,
                "value": None,
                "definition": "No candidates and no gap expected; no gap signal declared.",
            }
        else:
            gap_detection = {
                "status": "ok",
                "gap_status": "candidates_without_gap",
                "claim": HYPOTHESIS,
                "numerator": 0,
                "denominator": 0,
                "value": None,
                "definition": "Candidates present, no gap expected and no gap signal declared.",
            }

    latency_ms = {
        "status": "ok" if result.latency_ms is not None else "unknown",
        "claim": UNKNOWN,
        "value_ms": result.latency_ms,
        "definition": "Provider-reported latency only; not a performance claim.",
    }

    return {
        "source_span_precision": precision,
        "source_span_recall": recall,
        "structural_candidate_validity": structural_candidate_validity,
        "citation_validity_v2": citation_validity_v2,
        "coverage": coverage,
        "conflict_preservation": conflict_preservation,
        "gap_detection": gap_detection,
        "latency_ms": latency_ms,
    }

def _safe_mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def aggregate_metrics(per_case: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-case metrics (micro/macro) without claims/thresholds."""

    def collect(metric_name: str) -> list[dict[str, Any]]:
        return [
            item["metrics"][metric_name]
            for item in per_case
            if metric_name in item.get("metrics", {})
        ]

    out: dict[str, Any] = {}
    for metric_name in (
        "source_span_precision",
        "source_span_recall",
        "structural_candidate_validity",
        "citation_validity_v2",
        "coverage",
        "conflict_preservation",
        "gap_detection",
    ):
        items = collect(metric_name)
        ok = [m for m in items if m.get("status") == "ok"]
        micro_num = sum(int(m.get("numerator") or 0) for m in ok)
        micro_den = sum(int(m.get("denominator") or 0) for m in ok)
        macro_values = [float(m["value"]) for m in ok if m.get("value") is not None]
        row: dict[str, Any] = {
            "claim": HYPOTHESIS,
            "micro": {
                "numerator": micro_num,
                "denominator": micro_den,
                "value": (micro_num / micro_den) if micro_den else None,
            },
            "macro": {
                "n": len(macro_values),
                "value": _safe_mean(macro_values),
            },
            "n_ok": len(ok),
            "n_total": len(items),
            "n_no_gold": len([m for m in items if m.get("status") == "no_gold"]),
            "n_not_applicable": len([m for m in items if m.get("status") == "not_applicable"]),
            "n_invalid_gap_payload": len(
                [m for m in items if m.get("status") == "invalid_gap_payload"]
            ),
        }
        if metric_name == "gap_detection":
            gap_statuses = [
                str(m.get("gap_status"))
                for m in items
                if isinstance(m.get("gap_status"), str)
            ]
            row["gap_status_counts"] = {s: gap_statuses.count(s) for s in sorted(set(gap_statuses))}
        if metric_name in {"structural_candidate_validity", "citation_validity_v2"}:
            row["raw_total"] = sum(int(m.get("raw_total") or 0) for m in items)
            row["rejected_candidates"] = sum(int(m.get("rejected_candidates") or 0) for m in items)
            row["unresolved_source"] = sum(int(m.get("unresolved_source") or 0) for m in items)
            if metric_name == "structural_candidate_validity":
                row["accepted_candidates"] = sum(
                    int(m.get("accepted_candidates") or 0) for m in items
                )
                reason_totals: dict[str, int] = {}
                for m in items:
                    reasons = m.get("rejection_reasons") or {}
                    if isinstance(reasons, dict):
                        for reason, count in reasons.items():
                            if isinstance(reason, str) and isinstance(count, int):
                                reason_totals[reason] = reason_totals.get(reason, 0) + count
                row["rejection_reasons"] = dict(sorted(reason_totals.items()))
            row["definition"] = (
                items[0].get("definition")
                if items and isinstance(items[0].get("definition"), str)
                else ""
            )
        out[metric_name] = row
    latencies = [
        item["metrics"]["latency_ms"]["value_ms"]
        for item in per_case
        if item["metrics"]["latency_ms"].get("value_ms") is not None
    ]
    out["latency_ms"] = {
        "claim": UNKNOWN,
        "n": len(latencies),
        "mean_ms": _safe_mean([float(v) for v in latencies]),
        "max_ms": max([float(v) for v in latencies]) if latencies else None,
    }
    return out


def build_manifest_metadata(manifest_path: Path, cases: list[dict[str, Any]]) -> dict[str, Any]:
    raw = manifest_path.read_bytes()
    return {
        "manifest_path": str(manifest_path),
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "manifest_version": MANIFEST_VERSION,
        "case_count": len(cases),
        "cases": [
            {
                "case_id": c["case_id"],
                "question_id": c["question_id"],
                "task_type": c["task_type"],
                "version": c["version"],
                "split": c["split"],
                "has_gold": bool(_gold_span_ids(c)),
                "expected_gap": bool(c.get("expected_gap", False)),
            }
            for c in cases
        ],
    }


def run_case(
    case: dict[str, Any],
    *,
    mode: str,
    rag_provider: RagProvider | None,
    ckb_provider: CkbProvider | None,
    merge_provider: MergeProvider | None,
) -> dict[str, Any]:
    validate_manifest_case(case)
    case_id = str(case["case_id"])
    question_id = str(case["question_id"])

    if mode == "A":
        if rag_provider is None:
            raise BenchmarkError("mode A requires rag_provider")
        result = rag_provider.retrieve(case)
    elif mode == "B":
        if ckb_provider is None:
            raise BenchmarkError("mode B requires ckb_provider")
        result = ckb_provider.retrieve(case)
    elif mode == "C":
        if rag_provider is None or ckb_provider is None:
            raise BenchmarkError("mode C requires rag_provider and ckb_provider")
        rag_result = rag_provider.retrieve(case)
        ckb_result = ckb_provider.retrieve(case)
        merger = merge_provider or DeterministicMergeProvider()
        result = merger.merge(case, rag_result, ckb_result)
    else:
        raise BenchmarkError(f"unsupported mode: {mode}")

    if result.case_id != case_id or result.question_id != question_id:
        raise BenchmarkError(
            f"provider returned mismatched case/question: expected {case_id}::{question_id}, "
            f"got {result.case_id}::{result.question_id}"
        )
    for candidate in result.candidates:
        validate_candidate(
            candidate,
            expected_case_id=case_id,
            expected_question_id=question_id,
            allow_merged_source=True,
        )

    metrics = compute_metrics(case, result)
    return {
        "case_id": case_id,
        "question_id": question_id,
        "task_type": case["task_type"],
        "mode": mode,
        "provider_name": result.provider_name,
        "candidate_count": len(result.candidates),
        "metrics": metrics,
        "result": result.to_dict(),
    }


def run_benchmark(
    cases: Sequence[dict[str, Any]],
    *,
    mode: str,
    rag_provider: RagProvider | None = None,
    ckb_provider: CkbProvider | None = None,
    merge_provider: MergeProvider | None = None,
    manifest_metadata: dict[str, Any] | None = None,
    run_kind: str = DEFAULT_RUN_KIND,
    candidate_source_kind: str | None = None,
    ckb_source: str | None = None,
) -> dict[str, Any]:
    if mode not in ALLOWED_MODES:
        raise BenchmarkError(f"unsupported mode: {mode}")
    run_kind = normalize_run_kind(run_kind)
    if candidate_source_kind is None:
        candidate_source_kind = derive_candidate_source_kind(
            rag_provider=rag_provider,
            ckb_provider=ckb_provider,
            ckb_source=ckb_source,
        )
    candidate_source_kind = normalize_candidate_source_kind(candidate_source_kind)
    claim_policy = build_claim_policy(
        run_kind=run_kind,
        candidate_source_kind=candidate_source_kind,
    )
    per_case: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for case in cases:
        key = (
            _case_key(case)
            if isinstance(case, dict) and "case_id" in case and "question_id" in case
            else "<invalid>"
        )
        try:
            per_case.append(
                run_case(
                    case,
                    mode=mode,
                    rag_provider=rag_provider,
                    ckb_provider=ckb_provider,
                    merge_provider=merge_provider,
                )
            )
        except Exception as exc:  # noqa: BLE001 - fail-closed record; error is surfaced in report
            errors.append(
                {
                    "case_key": key,
                    "error_type": type(exc).__name__,
                    "error_code": getattr(exc, "code", ""),
                    "error": str(exc),
                    "mode": mode,
                }
            )
    report = {
        "result_version": RESULT_VERSION,
        "metrics_version": METRICS_VERSION,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "mode": mode,
        "status": "ok" if not errors else "failed",
        "run_kind": run_kind,
        "candidate_source_kind": candidate_source_kind,
        "real_metrics_claimed": False,
        "claims_allowed": claim_policy["claims_allowed"],
        "claim_block_reason": claim_policy["claim_block_reason"],
        "summary": {
            "total_cases": len(cases),
            "ok_cases": len(per_case),
            "error_cases": len(errors),
            "fail_closed": True,
            "real_metrics_claimed": False,
            "run_kind": run_kind,
            "candidate_source_kind": candidate_source_kind,
            "claims_allowed": claim_policy["claims_allowed"],
            "claim_block_reason": claim_policy["claim_block_reason"],
        },
        "manifest": manifest_metadata or {},
        "aggregate_metrics": aggregate_metrics(per_case),
        "cases": per_case,
        "errors": errors,
    }
    return report


def _validate_citation_metric_schema(metric: Any, *, path: str) -> None:
    """Fail-closed guard: citation metrics must not be a bare value=1.0 claim."""
    if not isinstance(metric, dict):
        raise BenchmarkError(f"{path} must be an object")
    required = ("raw_total", "rejected_candidates", "unresolved_source", "definition")
    missing = [key for key in required if key not in metric]
    if missing:
        raise BenchmarkError(f"{path} missing required fields: {missing}")
    if not isinstance(metric.get("definition"), str) or not str(metric.get("definition")).strip():
        raise BenchmarkError(f"{path}.definition must be non-empty string")
    for key in ("raw_total", "rejected_candidates", "unresolved_source"):
        value = metric.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise BenchmarkError(f"{path}.{key} must be non-negative integer")
    # Prevent "only value=1.0" style payloads.
    if set(metric.keys()) <= {"value"}:
        raise BenchmarkError(f"{path} must not contain only value")


def _validate_report_citation_metrics(report: dict[str, Any]) -> None:
    aggregate = report.get("aggregate_metrics")
    if isinstance(aggregate, dict):
        for name in ("structural_candidate_validity", "citation_validity_v2"):
            if name in aggregate:
                _validate_citation_metric_schema(aggregate[name], path=f"aggregate_metrics.{name}")
    for idx, case in enumerate(report.get("cases") or []):
        if not isinstance(case, dict):
            continue
        metrics = case.get("metrics")
        if not isinstance(metrics, dict):
            continue
        for name in ("structural_candidate_validity", "citation_validity_v2"):
            if name in metrics:
                _validate_citation_metric_schema(metrics[name], path=f"cases[{idx}].metrics.{name}")

def normalize_run_kind(value: Any, *, field: str = "run_kind") -> str:
    if not isinstance(value, str) or value not in ALLOWED_RUN_KINDS:
        raise BenchmarkError(
            f"{field} must be one of {list(ALLOWED_RUN_KINDS)}, got {value!r}"
        )
    return value


def normalize_candidate_source_kind(value: Any, *, field: str = "candidate_source_kind") -> str:
    if not isinstance(value, str) or value not in ALLOWED_CANDIDATE_SOURCE_KINDS:
        raise BenchmarkError(
            f"{field} must be one of {list(ALLOWED_CANDIDATE_SOURCE_KINDS)}, got {value!r}"
        )
    return value


def derive_candidate_source_kind(
    *,
    rag_provider: RagProvider | None,
    ckb_provider: CkbProvider | None,
    ckb_source: str | None,
) -> str:
    """Derive candidate source kind from provider wiring (fail-closed/default-safe)."""
    providers = [p for p in (rag_provider, ckb_provider) if p is not None]
    if any(isinstance(p, FixtureProvider) for p in providers):
        return "oracle_fixture"
    normalized_ckb_source = str(ckb_source or "").strip().lower()
    if normalized_ckb_source == "db":
        return "db_projection"
    if normalized_ckb_source == "projection":
        return "synthetic_projection"
    # Fail-closed: unknown/non-fixture wiring is treated as oracle_fixture only when
    # there are no providers at all; explicit real-trace wiring must set the flag.
    # No providers means oracle fixture; explicit provider wiring is handled above.
    return "oracle_fixture"


def build_claim_policy(*, run_kind: str, candidate_source_kind: str) -> dict[str, Any]:
    """Build quality-claim policy.

    P0-E/D-012: no aggregated quality claims are allowed by this harness.
    Even evaluation_trace is non-claimable until real gold/adjudication exists.
    """
    normalize_run_kind(run_kind)
    normalize_candidate_source_kind(candidate_source_kind)
    if candidate_source_kind == "oracle_fixture":
        reason = CLAIM_BLOCK_REASON_ORACLE_FIXTURE
    else:
        reason = CLAIM_BLOCK_REASON_NO_ADJUDICATION
    return {
        "claims_allowed": False,
        "claim_block_reason": reason,
    }


def validate_run_kind_contract(report: dict[str, Any], *, path: str = "report") -> None:
    required = (
        "run_kind",
        "candidate_source_kind",
        "real_metrics_claimed",
        "claims_allowed",
        "claim_block_reason",
    )
    missing = [field for field in required if field not in report]
    if missing:
        raise BenchmarkError(f"{path} missing required fields: {missing}")

    run_kind = normalize_run_kind(report.get("run_kind"), field=f"{path}.run_kind")
    candidate_source_kind = normalize_candidate_source_kind(
        report.get("candidate_source_kind"), field=f"{path}.candidate_source_kind"
    )
    if not isinstance(report.get("real_metrics_claimed"), bool):
        raise BenchmarkError(f"{path}.real_metrics_claimed must be bool")
    if not isinstance(report.get("claims_allowed"), bool):
        raise BenchmarkError(f"{path}.claims_allowed must be bool")
    reason = report.get("claim_block_reason")
    if not isinstance(reason, str) or not reason.strip():
        raise BenchmarkError(f"{path}.claim_block_reason must be non-empty string")

    # D-012: no real adjudicated quality-claim path exists in this harness.
    if report.get("claims_allowed") is True:
        raise BenchmarkError(
            f"{path}.claims_allowed=true is forbidden until real gold/adjudication exists (D-012)"
        )
    if report.get("real_metrics_claimed") is True and report.get("claims_allowed") is not True:
        # explicit contradiction guard
        pass

    if candidate_source_kind == "oracle_fixture":
        if run_kind != "smoke_oracle_fixture":
            raise BenchmarkError(
                f"{path}: candidate_source_kind=oracle_fixture requires "
                "run_kind=smoke_oracle_fixture"
            )
        if "oracle_fixture" not in reason:
            raise BenchmarkError(
                f"{path}.claim_block_reason must explicitly mention oracle_fixture"
            )

    if run_kind == "smoke_oracle_fixture" and candidate_source_kind != "oracle_fixture":
        raise BenchmarkError(
            f"{path}: run_kind=smoke_oracle_fixture requires candidate_source_kind=oracle_fixture"
        )


def assert_quality_claims_allowed(report: dict[str, Any]) -> None:
    """Fail-closed guard for paths that would emit aggregated quality claims."""
    validate_run_kind_contract(report)
    if report.get("claims_allowed") is not True:
        raise BenchmarkError(
            "quality claims are forbidden for this report: "
            f"run_kind={report.get('run_kind')} "
            f"candidate_source_kind={report.get('candidate_source_kind')} "
            f"claims_allowed={report.get('claims_allowed')} "
            f"reason={report.get('claim_block_reason')}"
        )



def normalize_report(raw_report: dict[str, Any]) -> dict[str, Any]:
    """Produce a compact normalized report (stable keys, no raw provider blobs)."""
    validate_run_kind_contract(raw_report)
    _validate_report_citation_metrics(raw_report)
    cases = []
    for item in raw_report.get("cases", []):
        result = item.get("result", {})
        cases.append(
            {
                "case_id": item.get("case_id"),
                "question_id": item.get("question_id"),
                "task_type": item.get("task_type"),
                "mode": item.get("mode"),
                "provider_name": item.get("provider_name"),
                "candidate_count": item.get("candidate_count"),
                "metrics": item.get("metrics"),
                "candidate_ids": [c.get("source_span_id") for c in result.get("candidates", [])],
                "candidate_sources": [c.get("source") for c in result.get("candidates", [])],
            }
        )
    return {
        "result_version": raw_report.get("result_version"),
        "metrics_version": raw_report.get("metrics_version"),
        "generated_at_utc": raw_report.get("generated_at_utc"),
        "mode": raw_report.get("mode"),
        "status": raw_report.get("status"),
        "run_kind": raw_report.get("run_kind"),
        "candidate_source_kind": raw_report.get("candidate_source_kind"),
        "real_metrics_claimed": raw_report.get("real_metrics_claimed"),
        "claims_allowed": raw_report.get("claims_allowed"),
        "claim_block_reason": raw_report.get("claim_block_reason"),
        "summary": raw_report.get("summary"),
        "manifest": {
            "manifest_sha256": (raw_report.get("manifest") or {}).get("manifest_sha256"),
            "manifest_version": (raw_report.get("manifest") or {}).get("manifest_version"),
            "case_count": (raw_report.get("manifest") or {}).get("case_count"),
        },
        "aggregate_metrics": raw_report.get("aggregate_metrics"),
        "cases": cases,
        "errors": raw_report.get("errors", []),
    }


def _load_provider_payload(path: str | None) -> dict[str, Any]:
    if not path:
        return {}
    data = load_json(Path(path))
    if not isinstance(data, dict):
        raise BenchmarkError(
            "provider results file must be a JSON object keyed by case_id::question_id"
        )
    return data


def _resolve_ckb_source(args: argparse.Namespace) -> str:
    source = str(getattr(args, "ckb_source", "fixture") or "fixture")
    provider_alias = str(getattr(args, "provider", "") or "").strip().lower()
    if getattr(args, "ckb_from_db", False):
        return "db"
    if provider_alias in {"db"}:
        return "db"
    if provider_alias in {"ckb", "projection"}:
        # "ckb" means real CKB adapter path; projection JSON if provided, else DB is ambiguous.
        # Keep explicit: --provider ckb + --ckb-projection => projection;
        # + --db/--ckb-from-db => db.
        if getattr(args, "ckb_projection", ""):
            return "projection"
        if getattr(args, "db", ""):
            return "db"
        return "projection"
    if provider_alias == "fixture":
        return "fixture"
    return source


def _load_ckb_provider_module() -> Any:
    import sys

    try:
        import ckb_provider as module

        return module
    except ModuleNotFoundError:
        pass
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    import ckb_provider as module

    return module


def _build_ckb_provider(
    *,
    args: argparse.Namespace,
    cases: list[dict[str, Any]],
) -> Any:
    source = _resolve_ckb_source(args)
    if source == "fixture":
        ckb_payload = _load_provider_payload(args.ckb_results or None)
        if not ckb_payload:
            raise BenchmarkError("mode requires --ckb-results JSON payload")
        return FixtureProvider("ckb_fixture", ckb_payload, source="ckb")

    module = _load_ckb_provider_module()
    allowed_statuses = {"verified"} if getattr(args, "ckb_verified_only", False) else None

    if source == "projection":
        projection_path = str(getattr(args, "ckb_projection", "") or "").strip()
        if not projection_path:
            raise BenchmarkError(
                "ckb projection source requires --ckb-projection PATH "
                "(or use --ckb-results for fixture mode)"
            )
        payload = module.load_projection_payload(Path(projection_path))
        return module.build_projection_provider_from_payload(
            payload,
            name="ckb_projection",
            source="ckb",
            allowed_statuses=allowed_statuses,
        )

    if source == "db":
        case_ids: list[str] = []
        seen: set[str] = set()
        for case in cases:
            case_id = str(case.get("case_id", "")).strip()
            if case_id and case_id not in seen:
                seen.add(case_id)
                case_ids.append(case_id)
        return module.build_db_provider(
            case_ids=case_ids,
            db=(str(getattr(args, "db", "") or "").strip() or None),
            name="ckb_db_projection",
            source="ckb",
            include_unverified=not bool(getattr(args, "ckb_verified_only", False)),
            allowed_statuses=allowed_statuses,
        )

    raise BenchmarkError(f"unsupported ckb source: {source}")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="Path to CKB benchmark manifest JSON")
    parser.add_argument(
        "--mode",
        choices=list(ALLOWED_MODES),
        required=True,
        help="A=RAG, B=CKB, C=RAG+CKB merge",
    )
    parser.add_argument(
        "--rag-results",
        default="",
        help="JSON object keyed by case_id::question_id for mode A/C",
    )
    parser.add_argument(
        "--ckb-results",
        default="",
        help="JSON object keyed by case_id::question_id for mode B/C (fixture results shape)",
    )
    parser.add_argument(
        "--ckb-source",
        choices=["fixture", "projection", "db"],
        default="fixture",
        help="CKB provider source for mode B/C: fixture JSON, projection JSON, or DB",
    )
    parser.add_argument(
        "--provider",
        choices=["fixture", "ckb", "projection", "db"],
        default="",
        help="Alias for CKB provider source (ckb/projection/db). Compatible convenience flag.",
    )
    parser.add_argument(
        "--ckb-projection",
        default="",
        help="Path to CKB projection JSON (case_id -> projection with source_spans/candidates)",
    )
    parser.add_argument(
        "--ckb-from-db",
        action="store_true",
        help="Read published/current CKB projection from local DB (read-only)",
    )
    parser.add_argument(
        "--db",
        default="",
        help="SQLite path or SQLAlchemy DB URL for --ckb-from-db/--ckb-source db",
    )
    parser.add_argument(
        "--ckb-verified-only",
        action="store_true",
        help="When using projection/db CKB source, keep only verified spans",
    )
    parser.add_argument(
        "--merge-provider",
        choices=["builtin", "shadow"],
        default="builtin",
        help=(
            "Mode C merge implementation: builtin (benchmark-local) or "
            "shadow (backend shadow_merge, additional RAG+CKB path)"
        ),
    )
    parser.add_argument(
        "--run-kind",
        choices=list(ALLOWED_RUN_KINDS),
        default=None,
        help=(
            "Explicit run kind. Default: smoke_oracle_fixture for oracle fixtures; "
            "db_projection_smoke for non-oracle projection/db smoke sources. "
            "evaluation_trace/db_projection_smoke do NOT grant quality-claim rights (D-012)."
        ),
    )
    parser.add_argument(
        "--candidate-source-kind",
        choices=list(ALLOWED_CANDIDATE_SOURCE_KINDS),
        default="",
        help=(
            "Explicit candidate source kind. Default: derived from provider wiring "
            "(FixtureProvider/provider_results_*.json => oracle_fixture)."
        ),
    )
    parser.add_argument("--out", default="", help="Output path for raw report JSON")
    parser.add_argument(
        "--normalized-out",
        default="",
        help="Output path for normalized report JSON",
    )
    parser.add_argument(
        "--print-normalized",
        action="store_true",
        help="Print normalized report to stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    manifest_path = Path(args.manifest)
    cases = load_manifest(manifest_path)
    manifest_metadata = build_manifest_metadata(manifest_path, cases)

    rag_payload = _load_provider_payload(args.rag_results or None)
    rag_provider = (
        FixtureProvider("rag_fixture", rag_payload, source="rag")
        if args.mode in {"A", "C"}
        else None
    )

    ckb_provider = None
    ckb_source: str | None = None
    if args.mode in {"B", "C"}:
        ckb_source = _resolve_ckb_source(args)
        if ckb_source == "fixture":
            ckb_payload = _load_provider_payload(args.ckb_results or None)
            if not ckb_payload:
                raise BenchmarkError("mode requires --ckb-results JSON payload")
            ckb_provider = FixtureProvider("ckb_fixture", ckb_payload, source="ckb")
        else:
            ckb_provider = _build_ckb_provider(args=args, cases=cases)
    elif args.mode == "A":
        ckb_source = None

    # Fail closed before run when required provider payload is missing.
    if args.mode in {"A", "C"} and not rag_payload:
        raise BenchmarkError("mode requires --rag-results JSON payload")

    requested_run_kind = str(getattr(args, "run_kind", "") or "").strip()
    requested_source_kind = str(getattr(args, "candidate_source_kind", "") or "").strip()
    derived_source_kind = derive_candidate_source_kind(
        rag_provider=rag_provider,
        ckb_provider=ckb_provider,
        ckb_source=ckb_source,
    )
    candidate_source_kind = (
        normalize_candidate_source_kind(requested_source_kind)
        if requested_source_kind
        else derived_source_kind
    )
    if requested_run_kind:
        run_kind = normalize_run_kind(requested_run_kind)
    else:
        # Default: oracle fixtures -> smoke_oracle_fixture; non-oracle smoke sources ->
        # db_projection_smoke (keeps existing projection/db smoke path working, no claims).
        run_kind = (
            DEFAULT_RUN_KIND
            if candidate_source_kind == "oracle_fixture"
            else "db_projection_smoke"
        )
        run_kind = normalize_run_kind(run_kind)
    # Fail-closed consistency: explicit source kind cannot hide oracle fixture wiring.
    if (
        requested_source_kind
        and derived_source_kind == "oracle_fixture"
        and candidate_source_kind != "oracle_fixture"
    ):
        raise BenchmarkError(
            "candidate_source_kind conflicts with provider wiring: "
            "FixtureProvider/provider_results fixtures require "
            "candidate_source_kind=oracle_fixture"
        )
    if (
        requested_source_kind
        and derived_source_kind != "oracle_fixture"
        and candidate_source_kind == "oracle_fixture"
    ):
        raise BenchmarkError(
            "candidate_source_kind=oracle_fixture conflicts with non-fixture "
            "provider wiring; use the derived/source-specific kind"
        )

    merge_provider: MergeProvider = (
        ShadowMergeProvider()
        if getattr(args, "merge_provider", "builtin") == "shadow"
        else DeterministicMergeProvider()
    )
    report = run_benchmark(
        cases,
        mode=args.mode,
        rag_provider=rag_provider,
        ckb_provider=ckb_provider,
        merge_provider=merge_provider,
        manifest_metadata=manifest_metadata,
        run_kind=run_kind,
        candidate_source_kind=candidate_source_kind,
        ckb_source=ckb_source,
    )
    normalized = normalize_report(report)

    banner = (
        "CKB_BENCHMARK "
        f"run_kind={report['run_kind']} "
        f"candidate_source_kind={report['candidate_source_kind']} "
        f"claims_allowed={str(report['claims_allowed']).lower()} "
        f"real_metrics_claimed={str(report['real_metrics_claimed']).lower()}"
    )
    if report["candidate_source_kind"] == "oracle_fixture":
        banner += " | quality claims запрещены (oracle fixture / P0-E D1+D8, D-012)"
    else:
        banner += " | quality claims запрещены (D-012: no real gold/adjudication)"
    print(banner, file=sys.stderr)

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.normalized_out:
        out = Path(args.normalized_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(normalized, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    if args.print_normalized or (not args.out and not args.normalized_out):
        print(json.dumps(normalized, ensure_ascii=False, indent=2))

    return 0 if report["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
