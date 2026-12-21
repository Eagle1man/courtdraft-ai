"""Trace/error analysis for harness evolution (offline scaffold)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any


def group_failures(traces: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Group structured traces/failures by coarse root-cause buckets."""
    by_status: Counter[str] = Counter()
    by_capability: Counter[str] = Counter()
    examples: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trace in traces:
        status = str(trace.get("status") or "unknown")
        cap = str(trace.get("capability_id") or trace.get("capability") or "unknown")
        by_status[status] += 1
        by_capability[cap] += 1
        key = f"{cap}:{status}"
        if len(examples[key]) < 3:
            examples[key].append({
                "case_id": trace.get("case_id"),
                "warnings": (trace.get("warnings") or [])[:3],
                "uncertainties": (trace.get("uncertainties") or [])[:3],
            })
    return {
        "by_status": dict(by_status),
        "by_capability": dict(by_capability),
        "examples": dict(examples),
    }
