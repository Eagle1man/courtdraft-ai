"""C05: chronology and state tracking wrapper (deterministic, fail-safe)."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result, span_to_evidence_ref
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    EvidenceRef,
    ValidationResult,
)

_CAPABILITY_ID = "c05_chronology"
_CAPABILITY_VERSION = "0.1.0"


def _parse_date(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    # Accept ISO-like YYYY-MM-DD prefix; keep as string for traceability
    try:
        date.fromisoformat(s[:10])
        return s[:10]
    except Exception:
        return s[:32]


class C05ChronologyCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Chronology and state tracking",
            description=(
                "Builds a provenance-aware event timeline from available facts/spans. "
                "Events without sources are not added; conflicts remain explicit."
            ),
            deterministic_primitives=["date_normalization", "sorting", "source_check"],
            requires_model=False,
            state_fields=["events"],
            evidence_required=True,
        )

    def validate_input(self, payload: CapabilityInput) -> ValidationResult:
        return require_case_id(payload)

    async def execute(
        self,
        payload: CapabilityInput,
        state: Any,
        model: Any,
        tools: Any,
    ) -> CapabilityResult:
        raw_trace = payload.payload.get("trace_context")
        trace: dict[str, Any] = raw_trace if isinstance(raw_trace, dict) else {}
        facts = list(trace.get("facts") or [])
        spans = {
            str(s.get("evidence_span_id") or s.get("span_id")): s
            for s in (trace.get("evidence_spans") or [])
        }
        events: list[dict[str, Any]] = []
        evidence_refs: list[EvidenceRef] = []
        warnings: list[str] = []
        uncertainties: list[str] = []
        excluded_missing_source = 0
        excluded_untraceable_source = 0

        for fact in facts:
            nv = fact.get("normalized_value") or {}
            if not isinstance(nv, dict):
                nv = {"value": nv}
            event_date = _parse_date(nv.get("event_date") or nv.get("date") or nv.get("valid_from"))
            ev_ids = [str(x) for x in (fact.get("evidence_span_ids") or []) if x]
            if not ev_ids:
                excluded_missing_source += 1
                warnings.append(
                    f"fact {fact.get('fact_id')} has no evidence_span_ids; excluded from chronology"
                )
                continue

            traceable_ids: list[str] = []
            traceable_refs: list[EvidenceRef] = []
            missing_ids: list[str] = []
            untraceable_ids: list[str] = []
            for eid in ev_ids:
                sp = spans.get(eid)
                if not sp:
                    missing_ids.append(eid)
                    continue
                ref = span_to_evidence_ref(sp)
                if ref is None or ref.validate() or not ref.is_traceable:
                    untraceable_ids.append(eid)
                    continue
                traceable_ids.append(eid)
                traceable_refs.append(ref)

            # Ссылка на несуществующий span ещё не подтверждает событие: источник
            # должен присутствовать в trace и иметь проверяемую позицию с текстом.
            excluded_missing_source += len(missing_ids)
            excluded_untraceable_source += len(untraceable_ids)
            if not traceable_ids:
                warnings.append(
                    f"fact {fact.get('fact_id')} has no resolvable traceable evidence; "
                    "excluded from chronology"
                )
                continue

            events.append(
                {
                    "event_id": f"event:{fact.get('fact_id') or len(events) + 1}",
                    "fact_id": fact.get("fact_id"),
                    "event_time": event_date,
                    "document_time": None,
                    "event_type": fact.get("fact_type"),
                    "subject": nv.get("subject") or nv.get("party"),
                    "object": nv.get("object") or nv.get("text") or nv.get("value"),
                    "basis": nv.get("basis"),
                    "status": fact.get("status") or "observed",
                    "evidence_span_ids": traceable_ids,
                }
            )
            evidence_refs.extend(traceable_refs[:2])
            if missing_ids or untraceable_ids:
                warnings.append(
                    f"fact {fact.get('fact_id')} has unresolved evidence_span_ids; "
                    "only confirmed spans were used"
                )

        def sort_key(e: dict[str, Any]) -> tuple[int, str]:
            d = e.get("event_time")
            return (0, d) if isinstance(d, str) and len(d) >= 10 else (1, str(d or ""))

        events.sort(key=sort_key)
        if not events:
            uncertainties.append("no traceable dated/linked events available for chronology")
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif warnings:
            status = CapabilityStatus.PARTIAL
        else:
            status = CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={"events": events},
            evidence_refs=evidence_refs,
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={"events": events},
            metrics={
                "events": len(events),
                "excluded_no_source": excluded_missing_source + excluded_untraceable_source,
                "excluded_missing_source": excluded_missing_source,
                "excluded_untraceable_source": excluded_untraceable_source,
            },
        )
