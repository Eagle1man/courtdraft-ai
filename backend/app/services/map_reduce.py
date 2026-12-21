"""Deterministic Map-Reduce planner for case analysis (Phase 6, D7).

Pure functions only: no DB, no LLM, no I/O. The module builds a hierarchical
batch plan for map tasks and a deterministic merge for map results while
preserving provenance references.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

PLAN_VERSION: Final[str] = "map_reduce.plan.v1"
MAP_RESULT_VERSION: Final[str] = "map_reduce.map.v1"
DEFAULT_MAX_CHARS: Final[int] = 12_000
DEFAULT_BATCH_SIZE: Final[int] = 8
DEFAULT_MAX_CHUNKS: Final[int] = 2_000

# Entity categories merged by ``merge_map_results``.
_MERGE_CATEGORIES: Final[tuple[str, ...]] = (
    "facts",
    "claims",
    "objections",
    "events",
    "dates",
    "amounts",
    "legal_references",
    "risks",
)


def _clean_text(value: str | None) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip()


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _coerce_int(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default


@dataclass(frozen=True, slots=True)
class ChunkRef:
    """Provenance-aware reference to a source chunk used by map-reduce."""

    document_id: str
    chunk_id: str
    page_number: int | None = None
    paragraph: int | None = None
    char_start: int = 0
    char_end: int = 0
    text: str = ""
    text_hash: str = ""
    source_version: str = ""
    section: str = ""

    @property
    def char_count(self) -> int:
        """Size used for batch planning (text length, fallback to char range)."""
        if self.text:
            return len(self.text)
        span = self.char_end - self.char_start
        return span if span > 0 else 0

    @property
    def provenance_ref(self) -> dict[str, Any]:
        """Minimal provenance payload that must survive planning/merge."""
        ref: dict[str, Any] = {
            "document_id": self.document_id,
            "chunk_id": self.chunk_id,
            "char_start": self.char_start,
            "char_end": self.char_end,
        }
        if self.page_number is not None:
            ref["page_number"] = self.page_number
        if self.paragraph is not None:
            ref["paragraph"] = self.paragraph
        if self.section:
            ref["section"] = self.section
        if self.text_hash:
            ref["text_hash"] = self.text_hash
        if self.source_version:
            ref["source_version"] = self.source_version
        return ref

    def plan_identity(self) -> str:
        """Stable identity used for deterministic task/checkpoint keys."""
        base = "|".join(
            [
                self.document_id,
                self.chunk_id,
                str(self.char_start),
                str(self.char_end),
                self.text_hash,
                self.source_version,
            ]
        )
        return _sha256_text(base)


@dataclass(frozen=True, slots=True)
class MapTask:
    """A deterministic map batch with provenance refs."""

    task_id: str
    stage: str
    batch_index: int
    document_id: str | None
    chunk_refs: tuple[ChunkRef, ...]
    total_chars: int
    checkpoint_key: str

    @property
    def chunk_ids(self) -> tuple[str, ...]:
        return tuple(chunk.chunk_id for chunk in self.chunk_refs)

    @property
    def source_refs(self) -> tuple[dict[str, Any], ...]:
        return tuple(chunk.provenance_ref for chunk in self.chunk_refs)


@dataclass(frozen=True, slots=True)
class MapResult:
    """Normalized map output for one task/chunk batch."""

    task_id: str
    chunk_ids: tuple[str, ...] = ()
    status: str = "ok"
    facts: tuple[dict[str, Any], ...] = ()
    claims: tuple[dict[str, Any], ...] = ()
    objections: tuple[dict[str, Any], ...] = ()
    events: tuple[dict[str, Any], ...] = ()
    dates: tuple[dict[str, Any], ...] = ()
    amounts: tuple[dict[str, Any], ...] = ()
    legal_references: tuple[dict[str, Any], ...] = ()
    risks: tuple[dict[str, Any], ...] = ()
    open_questions: tuple[str, ...] = ()
    source_refs: tuple[dict[str, Any], ...] = ()
    error: str = ""

    def categories(self) -> dict[str, tuple[Any, ...]]:
        return {
            "facts": self.facts,
            "claims": self.claims,
            "objections": self.objections,
            "events": self.events,
            "dates": self.dates,
            "amounts": self.amounts,
            "legal_references": self.legal_references,
            "risks": self.risks,
        }


@dataclass(frozen=True, slots=True)
class ReduceTask:
    """Deterministic reduce stage descriptor (planning metadata only)."""

    task_id: str
    stage: str
    input_task_ids: tuple[str, ...]
    document_id: str | None
    checkpoint_key: str
    source_refs: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class ReducePlan:
    """Hierarchical map-reduce plan with resource/checkpoint metadata."""

    plan_version: str
    plan_id: str
    map_tasks: tuple[MapTask, ...]
    reduce_tasks: tuple[ReduceTask, ...]
    total_chunks: int
    total_documents: int
    total_chars: int
    max_chars: int
    batch_size: int
    max_chunks: int
    truncated: bool
    dropped_chunk_ids: tuple[str, ...] = ()
    checkpoint: dict[str, Any] = field(default_factory=dict)

    @property
    def checkpoint_keys(self) -> tuple[str, ...]:
        keys = self.checkpoint.get("keys")
        if isinstance(keys, list):
            return tuple(str(key) for key in keys)
        return ()


def _normalize_max_chars(max_chars: int) -> int:
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars <= 0:
        raise ValueError("max_chars must be a positive integer")
    return max_chars


def _normalize_batch_size(batch_size: int) -> int:
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")
    return batch_size


def _normalize_max_chunks(max_chunks: int) -> int:
    if not isinstance(max_chunks, int) or isinstance(max_chunks, bool) or max_chunks <= 0:
        raise ValueError("max_chunks must be a positive integer")
    return max_chunks


def _group_chunks_by_document(chunks: Sequence[ChunkRef]) -> list[tuple[str, list[ChunkRef]]]:
    groups: dict[str, list[ChunkRef]] = {}
    order: list[str] = []
    for chunk in chunks:
        document_id = str(chunk.document_id)
        if document_id not in groups:
            groups[document_id] = []
            order.append(document_id)
        groups[document_id].append(chunk)
    return [(document_id, groups[document_id]) for document_id in order]


def _build_map_tasks_for_document(
    *,
    document_id: str,
    chunks: Sequence[ChunkRef],
    max_chars: int,
    batch_size: int,
    start_index: int,
) -> tuple[list[MapTask], list[ChunkRef]]:
    tasks: list[MapTask] = []
    dropped: list[ChunkRef] = []
    current: list[ChunkRef] = []
    current_chars = 0
    batch_index = 0

    def flush() -> None:
        nonlocal current, current_chars, batch_index
        if not current:
            return
        task_index = start_index + len(tasks)
        fingerprint = _sha256_text(
            "|".join(
                [
                    document_id,
                    str(task_index),
                    str(batch_index),
                    *[chunk.plan_identity() for chunk in current],
                ]
            )
        )[:16]
        task_id = f"map:{document_id}:{batch_index}:{fingerprint}"
        checkpoint_key = f"{PLAN_VERSION}|map|{task_id}"
        tasks.append(
            MapTask(
                task_id=task_id,
                stage="map",
                batch_index=batch_index,
                document_id=document_id,
                chunk_refs=tuple(current),
                total_chars=current_chars,
                checkpoint_key=checkpoint_key,
            )
        )
        batch_index += 1
        current = []
        current_chars = 0

    for chunk in chunks:
        size = chunk.char_count
        # Oversized single chunk is isolated as its own task (never mixed) so the
        # planner never drops provenance; caller/runtime may mark it review-required.
        if size > max_chars:
            flush()
            task_index = start_index + len(tasks)
            fingerprint = _sha256_text(
                "|".join([document_id, "oversized", str(task_index), chunk.plan_identity()])
            )[:16]
            task_id = f"map:{document_id}:{batch_index}:{fingerprint}"
            tasks.append(
                MapTask(
                    task_id=task_id,
                    stage="map",
                    batch_index=batch_index,
                    document_id=document_id,
                    chunk_refs=(chunk,),
                    total_chars=size,
                    checkpoint_key=f"{PLAN_VERSION}|map|{task_id}",
                )
            )
            batch_index += 1
            continue

        would_exceed_count = len(current) >= batch_size
        would_exceed_chars = current and (current_chars + size > max_chars)
        if would_exceed_count or would_exceed_chars:
            flush()

        current.append(chunk)
        current_chars += size

    flush()
    return tasks, dropped


def plan_map_reduce(
    chunks: Sequence[ChunkRef],
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> ReducePlan:
    """Build a deterministic hierarchical map-reduce plan.

    Planning rules:
    - group by ``document_id`` in first-seen order (deterministic);
    - batch within each document by ``batch_size`` and ``max_chars``;
    - never mix chunks from different documents in one map task;
    - keep provenance refs on every task;
    - emit per-document reduce tasks and one global reduce task.
    """

    max_chars_value = _normalize_max_chars(max_chars)
    batch_size_value = _normalize_batch_size(batch_size)
    max_chunks_value = _normalize_max_chunks(max_chunks)

    selected = list(chunks[:max_chunks_value])
    dropped = tuple(chunk.chunk_id for chunk in chunks[max_chunks_value:])
    truncated = len(dropped) > 0

    grouped = _group_chunks_by_document(selected)
    map_tasks: list[MapTask] = []
    reduce_tasks: list[ReduceTask] = []
    total_chars = 0

    for document_id, doc_chunks in grouped:
        doc_tasks, _ = _build_map_tasks_for_document(
            document_id=document_id,
            chunks=doc_chunks,
            max_chars=max_chars_value,
            batch_size=batch_size_value,
            start_index=len(map_tasks),
        )
        map_tasks.extend(doc_tasks)
        total_chars += sum(task.total_chars for task in doc_tasks)

        doc_source_refs: list[dict[str, Any]] = []
        for task in doc_tasks:
            doc_source_refs.extend(task.source_refs)
        input_task_ids = tuple(task.task_id for task in doc_tasks)
        reduce_fingerprint = _sha256_text("|".join(input_task_ids))[:16]
        reduce_task_id = f"reduce:document:{document_id}:{reduce_fingerprint}"
        reduce_tasks.append(
            ReduceTask(
                task_id=reduce_task_id,
                stage="document_reduce",
                input_task_ids=input_task_ids,
                document_id=document_id,
                checkpoint_key=f"{PLAN_VERSION}|document_reduce|{reduce_task_id}",
                source_refs=tuple(doc_source_refs),
            )
        )

    global_input_ids = tuple(task.task_id for task in reduce_tasks)
    global_source_refs: list[dict[str, Any]] = []
    for task in map_tasks:
        global_source_refs.extend(task.source_refs)
    global_task_id = (
        f"reduce:global:{_sha256_text('|'.join(global_input_ids) or 'empty')[:16]}"
    )
    reduce_tasks.append(
        ReduceTask(
            task_id=global_task_id,
            stage="global_reduce",
            input_task_ids=global_input_ids,
            document_id=None,
            checkpoint_key=f"{PLAN_VERSION}|global_reduce|{global_task_id}",
            source_refs=tuple(global_source_refs),
        )
    )

    plan_identity_payload = {
        "version": PLAN_VERSION,
        "max_chars": max_chars_value,
        "batch_size": batch_size_value,
        "max_chunks": max_chunks_value,
        "chunks": [
            {
                "document_id": chunk.document_id,
                "chunk_id": chunk.chunk_id,
                "char_start": chunk.char_start,
                "char_end": chunk.char_end,
                "text_hash": chunk.text_hash,
                "source_version": chunk.source_version,
                "char_count": chunk.char_count,
            }
            for chunk in selected
        ],
    }
    plan_id = _sha256_text(_stable_json(plan_identity_payload))[:16]

    checkpoint_keys = [task.checkpoint_key for task in map_tasks]
    checkpoint_keys.extend(task.checkpoint_key for task in reduce_tasks)
    checkpoint = {
        "version": PLAN_VERSION,
        "plan_id": plan_id,
        "resume_supported": True,
        "strategy": "hierarchical_document_then_global",
        "keys": checkpoint_keys,
        "completed_keys": [],
        "limits": {
            "max_chars": max_chars_value,
            "batch_size": batch_size_value,
            "max_chunks": max_chunks_value,
        },
    }

    return ReducePlan(
        plan_version=PLAN_VERSION,
        plan_id=plan_id,
        map_tasks=tuple(map_tasks),
        reduce_tasks=tuple(reduce_tasks),
        total_chunks=len(selected),
        total_documents=len(grouped),
        total_chars=total_chars,
        max_chars=max_chars_value,
        batch_size=batch_size_value,
        max_chunks=max_chunks_value,
        truncated=truncated,
        dropped_chunk_ids=dropped,
        checkpoint=checkpoint,
    )


def _source_refs_from_item(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    refs = item.get("source_refs")
    if not isinstance(refs, list):
        return []
    result: list[dict[str, Any]] = []
    for ref in refs:
        if isinstance(ref, Mapping):
            result.append(dict(ref))
    return result


def _normalize_source_ref(ref: Mapping[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key in (
        "document_id",
        "chunk_id",
        "span_id",
        "page_number",
        "paragraph",
        "char_start",
        "char_end",
        "quote",
        "text_hash",
        "source_version",
        "section",
    ):
        if key in ref and ref[key] is not None:
            normalized[key] = ref[key]
    # Preserve unknown keys deterministically to avoid provenance loss.
    for key in sorted(ref.keys()):
        if key not in normalized:
            normalized[key] = ref[key]
    return normalized


def _source_ref_key(ref: Mapping[str, Any]) -> str:
    normalized = _normalize_source_ref(ref)
    return _stable_json(normalized)


def _item_identity(category: str, item: Mapping[str, Any]) -> str:
    # Identity is semantic (for dedup). Provenance refs are merged separately and
    # must not make identical facts look different.
    if category == "amounts":
        key = {
            "category": category,
            "amount_type": item.get("amount_type"),
            "currency": item.get("currency"),
            "value_minor_units": item.get("value_minor_units"),
            "value": item.get("value"),
            "context_key": item.get("context_key"),
            "source_role": item.get("source_role"),
        }
        return _stable_json(key)
    if category == "dates":
        key = {
            "category": category,
            "value": item.get("value"),
            "qualifier": item.get("qualifier"),
            "context_key": item.get("context_key"),
        }
        return _stable_json(key)
    if category == "events":
        key = {
            "category": category,
            "event_type": item.get("event_type"),
            "date": item.get("date"),
            "actor": (
                _clean_text(str(item.get("actor"))) if item.get("actor") is not None else None
            ),
            "action": (
                _clean_text(str(item.get("action"))) if item.get("action") is not None else None
            ),
            "object": (
                _clean_text(str(item.get("object"))) if item.get("object") is not None else None
            ),
            "amount": item.get("amount"),
            "court": (
                _clean_text(str(item.get("court"))) if item.get("court") is not None else None
            ),
        }
        return _stable_json(key)

    # Generic identity: prefer explicit normalized key/value, else stable JSON.
    for candidate_key in ("identity_key", "key", "normalized_key"):
        value = item.get(candidate_key)
        if isinstance(value, str) and value.strip():
            return f"{category}|{candidate_key}|{value.strip()}"
    semantic = {
        "category": category,
        "fact_kind": item.get("fact_kind"),
        "statement": (
            _clean_text(str(item.get("statement")))
            if item.get("statement") is not None
            else None
        ),
        "text": _clean_text(str(item.get("text"))) if item.get("text") is not None else None,
        "description": (
            _clean_text(str(item.get("description")))
            if item.get("description") is not None
            else None
        ),
        "normalized": item.get("normalized"),
        "party_role": item.get("party_role"),
        "subject": item.get("subject"),
        "context_key": item.get("context_key"),
    }
    if any(
        semantic[k] is not None
        for k in ("fact_kind", "statement", "text", "description", "normalized")
    ):
        return _stable_json(semantic)
    # Last resort: hash full item but exclude source_refs to avoid ref-driven duplication.
    stripped = {k: v for k, v in item.items() if k != "source_refs"}
    return _stable_json({"category": category, "item": stripped})


def _merge_source_refs(
    existing: list[dict[str, Any]],
    new_refs: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    seen = {_source_ref_key(ref) for ref in existing}
    merged = list(existing)
    for ref in new_refs:
        normalized = _normalize_source_ref(ref)
        key = _source_ref_key(normalized)
        if key in seen:
            continue
        seen.add(key)
        merged.append(normalized)
    return merged


def _is_missing_provenance(item: Mapping[str, Any]) -> bool:
    refs = _source_refs_from_item(item)
    if not refs:
        return True
    for ref in refs:
        chunk_id = ref.get("chunk_id") or ref.get("span_id")
        if not chunk_id:
            continue
        # A locator is considered minimally valid when chunk/span is present.
        # Offsets/quote may be enriched later; missing offsets are tracked by caller.
        return False
    return True


def _conflict_key(category: str, item: Mapping[str, Any]) -> str | None:
    """Heuristic conflict key: same semantic slot but different normalized value."""
    if category == "amounts":
        amount_type = item.get("amount_type")
        currency = item.get("currency")
        context = item.get("context_key") or item.get("source_role") or ""
        if amount_type is None and not context:
            return None
        return _stable_json(
            {
                "category": category,
                "amount_type": amount_type,
                "currency": currency,
                "context": context,
            }
        )
    if category == "dates":
        qualifier = item.get("qualifier")
        context = item.get("context_key") or ""
        if not context and qualifier is None:
            return None
        return _stable_json({"category": category, "qualifier": qualifier, "context": context})
    if category == "facts":
        fact_kind = item.get("fact_kind")
        subject = item.get("subject") or item.get("party_role") or item.get("context_key")
        if fact_kind is None or subject is None:
            return None
        return _stable_json({"category": category, "fact_kind": fact_kind, "subject": subject})
    return None


def _conflict_value(category: str, item: Mapping[str, Any]) -> str:
    if category == "amounts":
        return _stable_json(
            {
                "value_minor_units": item.get("value_minor_units"),
                "value": item.get("value"),
                "currency": item.get("currency"),
            }
        )
    if category == "dates":
        return _stable_json({"value": item.get("value"), "qualifier": item.get("qualifier")})
    if category == "facts":
        return _stable_json(
            {
                "normalized": item.get("normalized"),
                "statement": _clean_text(str(item.get("statement", ""))),
            }
        )
    return _stable_json(dict(item))


def merge_map_results(results: Sequence[MapResult]) -> dict[str, Any]:
    """Deterministically merge map results without losing provenance.

    The merge is conservative:
    - deduplicates identical items by semantic identity + source refs;
    - unions source refs (never drops refs);
    - records missing-provenance items and simple conflicts;
    - keeps unknown categories/data out of scope but preserves open questions/risks.
    """

    merged: dict[str, list[dict[str, Any]]] = {category: [] for category in _MERGE_CATEGORIES}
    seen: dict[str, set[str]] = {category: set() for category in _MERGE_CATEGORIES}
    conflicts: list[dict[str, Any]] = []
    conflict_index: dict[str, dict[str, Any]] = {}
    missing_provenance: list[dict[str, Any]] = []
    open_questions: list[str] = []
    seen_questions: set[str] = set()

    counts = {
        "input_results": len(results),
        "results_ok": 0,
        "results_review_required": 0,
        "results_failed": 0,
        "items_total": 0,
        "items_merged": 0,
        "duplicates_skipped": 0,
        "missing_provenance": 0,
        "conflicts": 0,
        "source_refs_total": 0,
        "source_refs_unique": 0,
    }

    global_ref_keys: set[str] = set()

    for result in results:
        status = (result.status or "ok").strip().lower()
        if status == "failed":
            counts["results_failed"] += 1
        elif status == "review_required":
            counts["results_review_required"] += 1
        else:
            counts["results_ok"] += 1

        for ref in result.source_refs:
            if isinstance(ref, Mapping):
                normalized = _normalize_source_ref(ref)
                global_ref_keys.add(_source_ref_key(normalized))
                counts["source_refs_total"] += 1

        for category in _MERGE_CATEGORIES:
            items = result.categories().get(category, ())
            for raw_item in items:
                if not isinstance(raw_item, Mapping):
                    continue
                item = dict(raw_item)
                item_refs = _merge_source_refs([], _source_refs_from_item(item))
                item["source_refs"] = item_refs
                counts["items_total"] += 1
                for ref in item_refs:
                    global_ref_keys.add(_source_ref_key(ref))
                    counts["source_refs_total"] += 1

                if _is_missing_provenance(item):
                    counts["missing_provenance"] += 1
                    missing_provenance.append(
                        {
                            "category": category,
                            "task_id": result.task_id,
                            "chunk_ids": list(result.chunk_ids),
                            "item": item,
                        }
                    )
                    # Keep the item for manual review; do not silently discard.
                    item.setdefault("status", "review_required")

                identity = _item_identity(category, item)
                if identity in seen[category]:
                    counts["duplicates_skipped"] += 1
                    # Merge refs into the existing item to preserve provenance.
                    for existing in merged[category]:
                        existing_identity = existing.get("_identity")
                        if existing_identity == identity:
                            existing["source_refs"] = _merge_source_refs(
                                list(existing.get("source_refs", [])),
                                item_refs,
                            )
                            break
                    continue

                seen[category].add(identity)
                stored = dict(item)
                stored["_identity"] = identity
                merged[category].append(stored)
                counts["items_merged"] += 1

                conflict_key = _conflict_key(category, stored)
                if conflict_key is not None:
                    value = _conflict_value(category, stored)
                    record = conflict_index.get(conflict_key)
                    if record is None:
                        record = {
                            "category": category,
                            "conflict_key": conflict_key,
                            "values": [],
                            "items": [],
                        }
                        conflict_index[conflict_key] = record
                        conflicts.append(record)
                    if value not in record["values"]:
                        record["values"].append(value)
                    record["items"].append(
                        {
                            "task_id": result.task_id,
                            "chunk_ids": list(result.chunk_ids),
                            "value": value,
                            "source_refs": item_refs,
                        }
                    )

        for question in result.open_questions:
            cleaned = _clean_text(question)
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key in seen_questions:
                continue
            seen_questions.add(key)
            open_questions.append(cleaned)

    # Remove internal identity markers from output.
    public_merged: dict[str, list[dict[str, Any]]] = {}
    for category in _MERGE_CATEGORIES:
        public_items: list[dict[str, Any]] = []
        for item in merged[category]:
            public_item = {key: value for key, value in item.items() if key != "_identity"}
            public_items.append(public_item)
        public_merged[category] = public_items

    # Keep only real conflicts (more than one distinct value for same slot).
    real_conflicts: list[dict[str, Any]] = []
    for record in conflicts:
        values = record.get("values", [])
        if isinstance(values, list) and len(values) > 1:
            real_conflicts.append(record)
    counts["conflicts"] = len(real_conflicts)
    counts["source_refs_unique"] = len(global_ref_keys)

    status = (
        "ok"
        if not real_conflicts
        and counts["missing_provenance"] == 0
        and counts["results_failed"] == 0
        else "review_required"
    )
    return {
        "version": MAP_RESULT_VERSION,
        "status": status,
        "merged": public_merged,
        "open_questions": open_questions,
        "conflicts": real_conflicts,
        "missing_provenance": missing_provenance,
        "counts": counts,
        "source_refs": {
            "total": counts["source_refs_total"],
            "unique": counts["source_refs_unique"],
        },
    }


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_CHUNKS",
    "MAP_RESULT_VERSION",
    "PLAN_VERSION",
    "ChunkRef",
    "MapResult",
    "MapTask",
    "ReducePlan",
    "ReduceTask",
    "merge_map_results",
    "plan_map_reduce",
]
