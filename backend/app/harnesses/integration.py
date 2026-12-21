"""Reusable deterministic harness capability integration (offline/fail-safe).

Runs Phase 2 capability wrappers when `model_harness_enabled` is on. This does
not require a runnable model profile and must never raise into the caller.
"""

from __future__ import annotations

import logging
from typing import Any

from app.agents.draft_agent import DraftResult
from app.agents.evidence_pack import EvidencePack
from app.config import Settings
from app.harnesses.contracts import CapabilityResult, CapabilityStatus
from app.verification.engine import VerificationReport

logger = logging.getLogger(__name__)


def _validated_result_dict(result: CapabilityResult) -> dict[str, Any]:
    validation = result.validate()
    if not validation.ok:
        result.status = CapabilityStatus.FAILED
        result.warnings.extend(validation.errors)
        result.uncertainties.append(
            "capability result validation failed; output must not be used as established fact"
        )
    return result.to_dict()


async def run_harness_capabilities(
    *,
    pack: EvidencePack,
    template: dict[str, Any] | None,
    draft: DraftResult | None,
    report: VerificationReport | None,
    settings: Settings,
    trace_context: dict[str, Any] | None,
    case_text: str = "",
) -> dict[str, Any]:
    """Run deterministic Phase 2 harness capabilities (additive, fail-safe)."""

    from app.harnesses.capabilities import (
        C01InventoryCapability,
        C02RetrievalCapability,
        C03FactExtractionCapability,
        C04EntityResolutionCapability,
        C05ChronologyCapability,
        C06ContradictionCapability,
        C07MoneyLedgerCapability,
        C09EvidenceSufficiencyCapability,
        C10SectionCompositionCapability,
        C11FinalAuditCapability,
        C12CourtPracticeCapability,
    )
    from app.harnesses.contracts import CapabilityInput

    case_id = str(
        getattr(pack, "case_id", "") or getattr(pack, "case_number", "") or "unknown"
    )
    tools = type(
        "HarnessToolsStub", (), {"legal_adapter": None, "retrieval": None, "ledger": None}
    )()
    results: dict[str, Any] = {"enabled": True, "capabilities": {}, "warnings": []}

    async def _run(key: str, cap: Any, payload: dict[str, Any]) -> None:
        try:
            out = await cap.execute(
                CapabilityInput(case_id=case_id, payload=payload),
                state=None,
                model=None,
                tools=tools,
            )
            results["capabilities"][key] = _validated_result_dict(out)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Harness capability %s failed: %s", key, exc)
            results["capabilities"][key] = {"status": "failed", "error": str(exc)}
            results["warnings"].append(f"{key}:{type(exc).__name__}")

    tc = trace_context if isinstance(trace_context, dict) else None
    if tc:
        await _run("c01_inventory", C01InventoryCapability(), {"trace_context": tc})
        await _run("c03_fact_extraction", C03FactExtractionCapability(), {"trace_context": tc})
        await _run(
            "c04_entity_resolution",
            C04EntityResolutionCapability(),
            {"trace_context": tc, "pack": pack},
        )
        await _run("c05_chronology", C05ChronologyCapability(), {"trace_context": tc})
        await _run("c06_contradiction", C06ContradictionCapability(), {"trace_context": tc})
        await _run("c07_money_ledger", C07MoneyLedgerCapability(), {"trace_context": tc})
        await _run(
            "c09_evidence_sufficiency",
            C09EvidenceSufficiencyCapability(),
            {"trace_context": tc, "pack": pack},
        )

        sections = (template or {}).get("sections") if isinstance(template, dict) else []
        retrieval: dict[str, Any] = {}
        if isinstance(sections, list):
            c02 = C02RetrievalCapability()
            for section in sections:
                if not isinstance(section, dict):
                    continue
                skey = str(section.get("key") or "").strip()
                if not skey:
                    continue
                try:
                    out = await c02.execute(
                        CapabilityInput(
                            case_id=case_id,
                            payload={
                                "trace_context": tc,
                                "section_key": skey,
                                "section": section,
                                "pack": pack,
                                "use_dense": False,
                            },
                        ),
                        state=None,
                        model=None,
                        tools=tools,
                    )
                    retrieval[skey] = _validated_result_dict(out)
                except Exception as exc:  # noqa: BLE001
                    retrieval[skey] = {"status": "failed", "error": str(exc)}
        if retrieval:
            results["capabilities"]["c02_retrieval"] = retrieval
    else:
        results["warnings"].append("trace_context_missing")

    # C12: court-practice retrieval is available even without a trace context.
    if case_text.strip():
        await _run(
            "c12_court_practice",
            C12CourtPracticeCapability(),
            {"query": case_text, "top_k": 3},
        )

    if draft is not None and report is not None:
        await _run(
            "c10_section_composition",
            C10SectionCompositionCapability(),
            {
                "draft": draft,
                "pack": pack,
                "template": template or {},
                "trace_context": tc,
            },
        )
        await _run(
            "c11_final_audit",
            C11FinalAuditCapability(),
            {
                "draft": draft,
                "pack": pack,
                "settings": settings,
                "trace_context": tc,
            },
        )

    results["summary"] = {
        key: (
            val.get("status")
            if isinstance(val, dict) and "status" in val
            else "multi"
        )
        for key, val in results["capabilities"].items()
    }
    return results
