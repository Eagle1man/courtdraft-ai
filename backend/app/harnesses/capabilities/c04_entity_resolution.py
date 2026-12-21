"""C04: entity/party resolution wrapper (deterministic, fail-safe)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c04_entity_resolution"
_CAPABILITY_VERSION = "0.1.0"


class C04EntityResolutionCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Entity and party resolution",
            description=(
                "Resolves parties/entities/representatives from available case/trace data. "
                "Name match alone is insufficient for merging; ambiguous links remain unresolved."
            ),
            deterministic_primitives=["normalization", "attribute_grouping", "conflict_detection"],
            requires_model=False,
            state_fields=["parties"],
            evidence_required=False,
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
        pack = payload.payload.get("pack")
        parties: list[dict[str, Any]] = []
        warnings: list[str] = []
        uncertainties: list[str] = []

        # Prefer explicit parties from pack if present
        for src in (getattr(pack, "parties", None) or [], (trace.get("parties") or [])):
            if not isinstance(src, dict):
                continue
            name = str(src.get("name") or src.get("full_name") or "").strip()
            if not name:
                continue
            parties.append(
                {
                    "party_id": src.get("party_id") or src.get("id") or f"party:{len(parties)+1}",
                    "name": name,
                    "role": src.get("role") or src.get("party_role"),
                    "identifiers": {k: v for k, v in {
                        "inn": src.get("inn"),
                        "ogrn": src.get("ogrn"),
                        "address": src.get("address"),
                    }.items() if v},
                    "status": "observed",
                    "resolution": "unresolved_merge",
                }
            )

        # Lightweight grouping by normalized name (no automatic merge)
        groups: dict[str, list[int]] = defaultdict(list)
        for i, p in enumerate(parties):
            key = " ".join(str(p.get("name") or "").lower().split())
            if key:
                groups[key].append(i)
        ambiguous = [idxs for idxs in groups.values() if len(idxs) > 1]
        if ambiguous:
            warnings.append(
                "multiple party records share normalized name; "
                "merge not performed without identifiers"
            )
        if not parties:
            uncertainties.append("no explicit party records found in trace_context/pack")
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        else:
            status = CapabilityStatus.PARTIAL if ambiguous or uncertainties else CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={"parties": parties, "ambiguous_name_groups": ambiguous},
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={"parties": parties},
            metrics={"parties": len(parties), "ambiguous_groups": len(ambiguous)},
        )
