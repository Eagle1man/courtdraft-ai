"""Дополнительный shadow-merge CKB: минимальная сборка RAG + CKB.

Модуль не меняет production retriever и не включает EvidencePack/Draft
Pipeline. Он объединяет candidate-ответы RAG и CKB, сохраняет provenance
обоих источников и фиксирует конфликты вместо молчаливой потери данных.

Ключевые правила:
- результат без case_id/span/quote не бывает: fail-closed;
- cross-case и cross-question кандидаты запрещены;
- одинаковые span не дублируются, но сохраняют оба source;
- разные spans с одинаковым текстом не считаются дублем;
- конфликт payload на одном span фиксируется явно (`merge_conflicts`,
  `metadata_conflicts`), а не теряется;
- сортировка детерминированная, без LLM/эмбеддингов;
- результат всегда `production_eligible=False`: это не production-путь.

Два явных контракта вызова:
- `strict=False` — **legacy, устаревающий** module contract для ручного
  shadow-preview: при отсутствии span допускается fallback-ключ
  document_id + quote. Использование fallback выдаёт
  `DeprecationWarning`; контракт будет удалён, новый код обязан
  передавать `strict=True`;
- `strict=True` — harness/benchmark contract (D7/4.1): обязательны
  source_span_id, document_id и question_id, fallback запрещён.

Source label унифицирован: мультиисточниковый кандидат всегда помечается
`merged` (как в harness-схеме); старый составной label больше не используется.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, Literal

ShadowSource = Literal["rag", "ckb", "merged"]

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


class ShadowMergeError(ValueError):
    """Некорректный или небезопасный candidate.

    ``code`` — слойно-нейтральный семантический код ошибки. Bridge и
    parity проверяют именно его, поэтому одинаковое нарушение в builtin,
    shadow и bridge даёт один и тот же код, хотя физические классы
    остаются layer-local (benchmark не импортирует backend).
    """

    def __init__(self, message: str, *, code: str = "merge_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ShadowCandidate:
    """Минимальный evidence для RAG или CKB."""

    case_id: str
    source: Literal["rag", "ckb"]
    quote: str
    score: float
    source_span_id: str | None = None
    document_id: str | None = None
    question_id: str = ""
    version_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MergedShadowCandidate:
    case_id: str
    source_span_id: str | None
    document_id: str | None
    quote: str
    score: float
    sources: tuple[str, ...]
    source: ShadowSource
    question_id: str = ""
    version_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ShadowMergeResult:
    case_id: str
    candidates: tuple[MergedShadowCandidate, ...]
    total_rag: int
    total_ckb: int
    duplicates_removed: int
    production_eligible: bool = False


def _normalize_id(value: str | None) -> str:
    """Единая нормализация идентификаторов (span, question, case).

    Правило: убираем только окружающие пробелы. Регистр значим, потому что
    это непрозрачные идентификаторы: ``S1`` и ``s1`` могут быть разными
    сущностями. Одна функция используется и в проверке, и в ключе дедупа,
    чтобы они не расходились.
    """
    return str(value or "").strip()


def _normalize_quote(value: str) -> str:
    return " ".join(str(value or "").split()).casefold()


def _quote_hash(value: str) -> str:
    return sha256(_normalize_quote(value).encode("utf-8")).hexdigest()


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


def _key(candidate: ShadowCandidate, *, strict: bool) -> tuple[str, ...]:
    span = _normalize_id(candidate.source_span_id)
    case = _normalize_id(candidate.case_id)
    if strict:
        # Harness contract: benchmark already requires span; fallback is not allowed.
        if not span:
            raise ShadowMergeError(
                "candidate source_span_id is empty", code="missing_source_span_id"
            )
        return ("span", case, span)
    if span:
        return ("span", case, span)
    document_id = _normalize_id(candidate.document_id)
    quote = _normalize_quote(candidate.quote)
    if document_id and quote:
        # Legacy-контракт: объявлен устаревающим. Предупреждение выдаётся
        # именно при фактическом использовании fallback, а не на каждом
        # вызове strict=False, чтобы не шуметь в строгом пути.
        warnings.warn(
            "shadow_merge legacy quote fallback is deprecated; pass strict=True "
            "and source_span_id instead",
            DeprecationWarning,
            stacklevel=3,
        )
        return ("quote", case, document_id, _quote_hash(quote))
    raise ShadowMergeError(
        "candidate must have source_span_id or document_id+non-empty quote",
        code="missing_provenance",
    )


def merge_shadow_candidates(
    *,
    case_id: str,
    rag: list[ShadowCandidate] | tuple[ShadowCandidate, ...] = (),
    ckb: list[ShadowCandidate] | tuple[ShadowCandidate, ...] = (),
    question_id: str | None = None,
    strict: bool = False,
) -> ShadowMergeResult:
    """Объединить RAG и CKB candidates без production-логики.

    Результат всегда помечен `production_eligible=False` и должен
    использоваться только shadow/benchmark/manual-preview harness.

    `strict=True` включает harness-контракт D7/4.1: source_span_id,
    document_id и question_id обязательны, fallback-ключ запрещён.
    `strict=False` оставлен только для legacy-вызовов и постепенно
    выводится из обращения; fallback-ключ выдаёт `DeprecationWarning`.
    """
    expected_case = (case_id or "").strip()
    if not expected_case:
        raise ShadowMergeError("case_id is required", code="missing_case_id")
    expected_question = str(question_id).strip() if question_id is not None else None
    if expected_question is not None and not expected_question:
        raise ShadowMergeError("question_id is required", code="missing_question_id")
    if strict and expected_question is None:
        raise ShadowMergeError("question_id is required", code="missing_question_id")

    merged: dict[tuple[str, ...], dict[str, Any]] = {}
    total = 0
    seen_from: dict[tuple[str, ...], set[str]] = {}

    for candidate in (*rag, *ckb):
        total += 1
        if strict:
            if candidate.case_id != expected_case:
                raise ShadowMergeError(
                    "cross-case candidate: "
                    f"expected case_id={expected_case}, got {candidate.case_id}",
                    code="cross_case",
                )
        elif (candidate.case_id or "").strip() != expected_case:
            raise ShadowMergeError("cross-case candidate is forbidden", code="cross_case")

        candidate_span = _normalize_id(candidate.source_span_id)
        candidate_question = _normalize_id(candidate.question_id)
        if expected_question is not None:
            if not candidate_question:
                raise ShadowMergeError(
                    "cross-question candidate: "
                    f"expected question_id={expected_question}, got empty",
                    code="cross_question",
                )
            if candidate_question != expected_question:
                raise ShadowMergeError(
                    "cross-question candidate: "
                    f"expected question_id={expected_question}, got {candidate_question}",
                    code="cross_question",
                )

        if not isinstance(candidate.quote, str) or not candidate.quote.strip():
            raise ShadowMergeError("candidate quote must be non-empty", code="invalid_quote")
        if not isinstance(candidate.score, (int, float)) or isinstance(candidate.score, bool):
            raise ShadowMergeError("candidate score must be numeric", code="invalid_score")
        try:
            candidate_score = float(candidate.score)
        except OverflowError as exc:
            # Огромный int не помещается в float; это тот же отказ, что NaN/inf.
            raise ShadowMergeError(
                "candidate score must be finite", code="invalid_score"
            ) from exc
        if not math.isfinite(candidate_score):
            raise ShadowMergeError("candidate score must be finite", code="invalid_score")
        if candidate_score < 0:
            raise ShadowMergeError("candidate score must be non-negative", code="invalid_score")

        source = candidate.source
        if not isinstance(source, str) or source not in {"rag", "ckb"}:
            raise ShadowMergeError("candidate source must be rag or ckb", code="invalid_source")

        if strict and not (candidate.document_id or "").strip():
            raise ShadowMergeError("candidate document_id is empty", code="missing_document_id")

        key = _key(candidate, strict=strict)
        bucket = merged.get(key)
        if bucket is None:
            merged[key] = {
                "case_id": expected_case,
                "source_span_id": candidate_span or None,
                "document_id": candidate.document_id,
                "quote": candidate.quote,
                "score": candidate_score,
                "question_id": candidate_question,
                "version_id": candidate.version_id,
                # winner source хранится для tie-break: он не даёт источнику
                # победителя искажать итоговый label (merged/источник).
                "winner_source": source,
                "metadata": _sanitize_metadata(candidate.metadata),
            }
            seen_from[key] = {source}
            continue

        # Коллизия одного span: ничего не теряем молча.
        conflicts = dict(bucket["metadata"].get("merge_conflicts") or {})
        _record_conflict(conflicts, "document_id", bucket.get("document_id"), candidate.document_id)
        _record_conflict(conflicts, "quote", bucket.get("quote"), candidate.quote)
        existing_version = str(bucket.get("version_id") or "")
        candidate_version = str(candidate.version_id or "")
        if existing_version != candidate_version and (existing_version or candidate_version):
            _record_conflict(conflicts, "version_id", existing_version, candidate_version)
        if (bucket.get("question_id") or "") != candidate_question:
            raise ShadowMergeError(
                "merge conflict: same source_span_id has different question_id "
                f"({candidate_span!r})",
                code="cross_question",
            )
        if conflicts:
            bucket["metadata"]["merge_conflicts"] = {
                name: list(values) for name, values in sorted(conflicts.items())
            }

        # Тот же tie-break, что и в builtin: score desc, document_id,
        # source_span_id, normalized quote, source.
        take = False
        if candidate_score > float(bucket["score"]):
            take = True
        elif candidate_score == float(bucket["score"]):
            existing_tb = (
                bucket.get("document_id") or "",
                _normalize_id(bucket.get("source_span_id")),
                _normalize_quote(bucket.get("quote") or ""),
                bucket.get("winner_source") or "",
            )
            candidate_tb = (
                candidate.document_id or "",
                candidate_span,
                _normalize_quote(candidate.quote),
                source,
            )
            if candidate_tb < existing_tb:
                take = True
        if take:
            bucket["document_id"] = candidate.document_id
            bucket["source_span_id"] = candidate_span or None
            bucket["quote"] = candidate.quote
            bucket["question_id"] = candidate_question
            bucket["version_id"] = candidate.version_id
            bucket["winner_source"] = source
        bucket["score"] = max(float(bucket["score"]), candidate_score)

        # Metadata: не перезаписываем молча, конфликтующие значения фиксируем.
        meta_conflicts = dict(bucket["metadata"].get("metadata_conflicts") or {})
        for meta_key, meta_value in candidate.metadata.items():
            if meta_key in _RESERVED_METADATA_KEYS:
                continue
            if meta_key not in bucket["metadata"]:
                bucket["metadata"][meta_key] = meta_value
                continue
            if bucket["metadata"][meta_key] != meta_value:
                values = meta_conflicts.setdefault(meta_key, [bucket["metadata"][meta_key]])
                if meta_value not in values:
                    values.append(meta_value)
        if meta_conflicts:
            bucket["metadata"]["metadata_conflicts"] = {
                name: sorted(values, key=lambda value: str(value))
                for name, values in sorted(meta_conflicts.items())
            }
        seen_from[key].add(source)

    candidates: list[MergedShadowCandidate] = []
    for key, bucket in merged.items():
        sources = tuple(sorted(seen_from[key]))
        merged_source: ShadowSource
        if len(sources) > 1:
            merged_source = "merged"
        elif sources[0] == "rag":
            merged_source = "rag"
        else:
            merged_source = "ckb"
        candidates.append(
            MergedShadowCandidate(
                case_id=bucket["case_id"],
                source_span_id=bucket["source_span_id"],
                document_id=bucket["document_id"],
                quote=bucket["quote"],
                score=float(bucket["score"]),
                sources=sources,
                source=merged_source,
                question_id=str(bucket.get("question_id") or ""),
                version_id=str(bucket.get("version_id") or ""),
                metadata=dict(bucket["metadata"]),
            )
        )

    candidates.sort(
        key=lambda item: (
            -item.score,
            item.document_id or "",
            item.source_span_id or "",
            _normalize_quote(item.quote),
            item.source,
        )
    )
    return ShadowMergeResult(
        case_id=expected_case,
        candidates=tuple(candidates),
        total_rag=len(rag),
        total_ckb=len(ckb),
        duplicates_removed=total - len(candidates),
    )


__all__ = [
    "MergedShadowCandidate",
    "ShadowCandidate",
    "ShadowMergeError",
    "ShadowMergeResult",
    "merge_shadow_candidates",
]
