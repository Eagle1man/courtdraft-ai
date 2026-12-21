"""Unit tests for deterministic map-reduce planner/merge (Phase 6, D7)."""

from __future__ import annotations

from app.services.map_reduce import (
    PLAN_VERSION,
    ChunkRef,
    MapResult,
    merge_map_results,
    plan_map_reduce,
)


def _chunk(
    *,
    document_id: str,
    index: int,
    text: str = "x" * 10,
    page_number: int = 1,
    char_start: int | None = None,
    char_end: int | None = None,
    source_version: str = "v1",
) -> ChunkRef:
    start = index * 100 if char_start is None else char_start
    end = start + len(text) if char_end is None else char_end
    return ChunkRef(
        document_id=document_id,
        chunk_id=f"{document_id}:{index}",
        page_number=page_number,
        paragraph=index + 1,
        char_start=start,
        char_end=end,
        text=text,
        text_hash=f"hash-{document_id}-{index}",
        source_version=source_version,
        section="facts",
    )


def test_plan_map_reduce_empty() -> None:
    plan = plan_map_reduce([], max_chars=100, batch_size=2)

    assert plan.plan_version == PLAN_VERSION
    assert plan.map_tasks == ()
    assert len(plan.reduce_tasks) == 1
    assert plan.reduce_tasks[0].stage == "global_reduce"
    assert plan.reduce_tasks[0].input_task_ids == ()
    assert plan.total_chunks == 0
    assert plan.total_documents == 0
    assert plan.truncated is False
    assert plan.checkpoint["resume_supported"] is True


def test_plan_map_reduce_batches_by_size_and_char_limit() -> None:
    chunks = [
        _chunk(document_id="doc-a", index=0, text="a" * 40),
        _chunk(document_id="doc-a", index=1, text="b" * 40),
        _chunk(document_id="doc-a", index=2, text="c" * 40),
    ]

    plan = plan_map_reduce(chunks, max_chars=100, batch_size=2)

    assert [task.chunk_ids for task in plan.map_tasks] == [
        ("doc-a:0", "doc-a:1"),
        ("doc-a:2",),
    ]
    assert [task.total_chars for task in plan.map_tasks] == [80, 40]
    assert all(task.stage == "map" for task in plan.map_tasks)
    assert all(task.document_id == "doc-a" for task in plan.map_tasks)


def test_plan_map_reduce_is_hierarchical_and_preserves_provenance() -> None:
    chunks = [
        _chunk(document_id="doc-a", index=0, text="aaaa"),
        _chunk(document_id="doc-a", index=1, text="bbbb"),
        _chunk(document_id="doc-b", index=0, text="cccc"),
    ]

    plan = plan_map_reduce(chunks, max_chars=100, batch_size=10)

    assert plan.total_documents == 2
    assert [task.document_id for task in plan.map_tasks] == ["doc-a", "doc-b"]
    # Per-document reduce tasks + global reduce.
    assert [task.stage for task in plan.reduce_tasks] == [
        "document_reduce",
        "document_reduce",
        "global_reduce",
    ]
    assert plan.reduce_tasks[0].document_id == "doc-a"
    assert plan.reduce_tasks[1].document_id == "doc-b"
    assert plan.reduce_tasks[2].document_id is None
    assert plan.reduce_tasks[2].input_task_ids == (
        plan.reduce_tasks[0].task_id,
        plan.reduce_tasks[1].task_id,
    )

    # Provenance is preserved on map tasks and reduce tasks.
    first_ref = plan.map_tasks[0].source_refs[0]
    assert first_ref["document_id"] == "doc-a"
    assert first_ref["chunk_id"] == "doc-a:0"
    assert first_ref["page_number"] == 1
    assert first_ref["char_start"] == 0
    assert first_ref["char_end"] == 4
    assert first_ref["text_hash"] == "hash-doc-a-0"
    assert plan.reduce_tasks[0].source_refs[0]["chunk_id"] == "doc-a:0"
    assert plan.reduce_tasks[-1].source_refs[-1]["chunk_id"] == "doc-b:0"


def test_plan_map_reduce_respects_max_chunks_limit() -> None:
    chunks = [_chunk(document_id="doc-a", index=i, text="x") for i in range(5)]

    plan = plan_map_reduce(chunks, max_chars=100, batch_size=10, max_chunks=3)

    assert plan.total_chunks == 3
    assert plan.truncated is True
    assert plan.dropped_chunk_ids == ("doc-a:3", "doc-a:4")
    assert [ref["chunk_id"] for ref in plan.map_tasks[0].source_refs] == [
        "doc-a:0",
        "doc-a:1",
        "doc-a:2",
    ]


def test_plan_map_reduce_deterministic_for_same_input() -> None:
    chunks = [
        _chunk(document_id="doc-a", index=0, text="hello"),
        _chunk(document_id="doc-a", index=1, text="world"),
        _chunk(document_id="doc-b", index=0, text="!"),
    ]

    plan_a = plan_map_reduce(chunks, max_chars=20, batch_size=1)
    plan_b = plan_map_reduce(chunks, max_chars=20, batch_size=1)

    assert plan_a == plan_b
    assert plan_a.plan_id == plan_b.plan_id
    assert plan_a.checkpoint_keys == plan_b.checkpoint_keys


def test_plan_map_reduce_checkpoint_metadata_contains_limits() -> None:
    plan = plan_map_reduce([_chunk(document_id="d", index=0)], max_chars=50, batch_size=2, max_chunks=9)

    assert plan.max_chars == 50
    assert plan.batch_size == 2
    assert plan.max_chunks == 9
    assert plan.checkpoint["limits"] == {"max_chars": 50, "batch_size": 2, "max_chunks": 9}
    assert plan.checkpoint["plan_id"] == plan.plan_id
    assert plan.checkpoint["keys"][0].startswith(f"{PLAN_VERSION}|map|")
    assert plan.checkpoint["keys"][-1].startswith(f"{PLAN_VERSION}|global_reduce|")


def test_merge_map_results_dedupes_and_preserves_provenance() -> None:
    ref1 = {"document_id": "d1", "chunk_id": "d1:0", "char_start": 0, "char_end": 10, "quote": "A"}
    ref2 = {"document_id": "d1", "chunk_id": "d1:1", "char_start": 20, "char_end": 30, "quote": "A2"}
    results = [
        MapResult(
            task_id="t1",
            chunk_ids=("d1:0",),
            source_refs=(ref1,),
            facts=(
                {
                    "fact_kind": "payment",
                    "statement": "Paid 100 RUB",
                    "normalized": {"amount": 100},
                    "source_refs": [ref1],
                },
            ),
        ),
        MapResult(
            task_id="t2",
            chunk_ids=("d1:1",),
            source_refs=(ref2,),
            facts=(
                {
                    "fact_kind": "payment",
                    "statement": "Paid 100 RUB",
                    "normalized": {"amount": 100},
                    "source_refs": [ref2],
                },
            ),
        ),
    ]

    merged = merge_map_results(results)

    assert merged["status"] == "ok"
    assert len(merged["merged"]["facts"]) == 1
    fact = merged["merged"]["facts"][0]
    assert fact["source_refs"] == [ref1, ref2]
    assert merged["counts"]["duplicates_skipped"] == 1
    assert merged["counts"]["source_refs_unique"] == 2
    assert merged["conflicts"] == []


def test_merge_map_results_reports_missing_provenance() -> None:
    results = [
        MapResult(
            task_id="t1",
            chunk_ids=("d1:0",),
            facts=({"fact_kind": "payment", "statement": "No source", "source_refs": []},),
        )
    ]

    merged = merge_map_results(results)

    assert merged["status"] == "review_required"
    assert merged["counts"]["missing_provenance"] == 1
    assert merged["missing_provenance"][0]["category"] == "facts"
    assert merged["missing_provenance"][0]["task_id"] == "t1"
    # Item is preserved (not dropped).
    assert merged["merged"]["facts"][0]["status"] == "review_required"


def test_merge_map_results_detects_amount_conflict_but_keeps_refs() -> None:
    ref1 = {"document_id": "d1", "chunk_id": "d1:0", "char_start": 0, "char_end": 1}
    ref2 = {"document_id": "d1", "chunk_id": "d1:1", "char_start": 2, "char_end": 3}
    results = [
        MapResult(
            task_id="t1",
            chunk_ids=("d1:0",),
            amounts=(
                {
                    "amount_type": "principal",
                    "currency": "RUB",
                    "value_minor_units": 10000,
                    "source_refs": [ref1],
                },
            ),
        ),
        MapResult(
            task_id="t2",
            chunk_ids=("d1:1",),
            amounts=(
                {
                    "amount_type": "principal",
                    "currency": "RUB",
                    "value_minor_units": 20000,
                    "source_refs": [ref2],
                },
            ),
        ),
    ]

    merged = merge_map_results(results)

    assert merged["status"] == "review_required"
    assert merged["counts"]["conflicts"] == 1
    conflict = merged["conflicts"][0]
    assert conflict["category"] == "amounts"
    assert len(conflict["items"]) == 2
    assert conflict["items"][0]["source_refs"] == [ref1]
    assert conflict["items"][1]["source_refs"] == [ref2]
    # Both amount items remain visible.
    assert len(merged["merged"]["amounts"]) == 2


def test_merge_map_results_empty() -> None:
    merged = merge_map_results([])

    assert merged["status"] == "ok"
    assert merged["merged"]["facts"] == []
    assert merged["merged"]["events"] == []
    assert merged["conflicts"] == []
    assert merged["missing_provenance"] == []
    assert merged["counts"]["input_results"] == 0


def test_merge_map_results_is_deterministic() -> None:
    results = [
        MapResult(
            task_id="t1",
            chunk_ids=("d1:0",),
            events=(
                {
                    "event_type": "payment",
                    "date": "2025-01-01",
                    "action": "Paid",
                    "source_refs": [{"document_id": "d1", "chunk_id": "d1:0"}],
                },
            ),
            open_questions=("Need clarification",),
        )
    ]

    first = merge_map_results(results)
    second = merge_map_results(results)

    assert first == second
