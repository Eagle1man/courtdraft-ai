"""C10: judicial section composition wrapper (fail-safe, no invention)."""

from __future__ import annotations

from typing import Any

from app.harnesses.capabilities.common import require_case_id, result
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c10_section_composition"
_CAPABILITY_VERSION = "0.1.0"


class C10SectionCompositionCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Judicial section composition",
            description=(
                "Composes or validates section drafts from agreed evidence state. "
                "Does not invent facts/law; missing data must be marked insufficient/unverified."
            ),
            deterministic_primitives=["section_contract_check", "provenance_gate"],
            requires_model=False,
            state_fields=["section_drafts"],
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
        # This capability is a safe wrapper: if a draft/sections are provided, validate structure;
        # it does not generate text without a model and does not fabricate content.
        draft = payload.payload.get("draft")
        template = payload.payload.get("template") or {}
        sections = []
        warnings = []
        uncertainties = []

        if draft is not None:
            for sec in (getattr(draft, "sections", None) or []):
                text = str(getattr(sec, "text", "") or "").strip()
                key = str(getattr(sec, "key", "") or getattr(sec, "section_key", "") or "")
                sections.append(
                    {
                        "key": key,
                        "present": bool(text),
                        "length": len(text),
                        "needs_review": bool(getattr(sec, "needs_review", False)),
                    }
                )
        elif isinstance(payload.payload.get("sections"), list):
            for sec in payload.payload["sections"]:
                if not isinstance(sec, dict):
                    continue
                text = str(sec.get("text") or "").strip()
                sections.append({"key": sec.get("key"), "present": bool(text), "length": len(text)})

        expected = [
            s.get("key")
            for s in (template.get("sections") or [])
            if isinstance(s, dict) and s.get("key")
        ]
        present_keys = {s.get("key") for s in sections if s.get("present")}
        missing = [k for k in expected if k not in present_keys] if expected else []
        if missing:
            warnings.append(
                f"missing or empty expected sections: {', '.join(map(str, missing[:10]))}"
            )

        if draft is None and not sections:
            uncertainties.append(
                "no draft/sections provided; composition not performed "
                "(no model generation in wrapper)"
            )
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif missing:
            status = CapabilityStatus.PARTIAL
        else:
            status = CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={"sections": sections, "expected": expected, "missing_sections": missing},
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={"section_drafts": {s.get("key"): s for s in sections if s.get("key")}},
            metrics={"sections": len(sections), "missing": len(missing)},
        )
