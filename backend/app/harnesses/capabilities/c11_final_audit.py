"""C11: final audit wrapper (verification + claim proofs + legal audit)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    EvidenceRef,
    ValidationResult,
)

_CAPABILITY_ID = "c11_final_audit"
_CAPABILITY_VERSION = "0.1.0"


def _draft_sections_text(draft: Any) -> list[tuple[str, str]]:
    sections = getattr(draft, "sections", None) or []
    out: list[tuple[str, str]] = []
    for sec in sections:
        key = str(getattr(sec, "key", "") or getattr(sec, "section_key", "") or "section")
        text = str(getattr(sec, "text", "") or "")
        out.append((key, text))
    return out


class C11FinalAuditCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Final draft and legal audit",
            description=(
                "Runs existing verification, claim-proof binding and legal citation audit "
                "over a draft. Produces fail-closed findings with honest statuses "
                "(no verified without official snapshot)."
            ),
            deterministic_primitives=[
                "rule_checks",
                "claim_binding",
                "citation_resolution",
                "fail_closed",
            ],
            requires_model=False,
            state_fields=["audit_findings", "legal_citations", "provenance_errors"],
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
        p = payload.payload
        settings = p.get("settings")
        trace_context = p.get("trace_context") if isinstance(p.get("trace_context"), dict) else None
        draft = p.get("draft")
        pack = p.get("pack")
        warnings: list[str] = []
        uncertainties: list[str] = []
        audit_findings: list[dict[str, Any]] = []
        legal_citations: list[dict[str, Any]] = []
        evidence_refs: list[EvidenceRef] = []
        metrics: dict[str, Any] = {}
        verification_payload: dict[str, Any] | None = None
        claim_proofs: dict[str, Any] | None = None
        legal_audit_report: dict[str, Any] | None = None

        # 1) Full draft verification (existing engine)
        if draft is not None and pack is not None:
            try:
                from app.verification.engine import verify_draft

                report = verify_draft(draft, pack, settings=settings, trace_context=trace_context)
                if hasattr(report, "model_dump"):
                    verification_payload = report.model_dump(mode="json")
                elif hasattr(report, "to_dict"):
                    verification_payload = report.to_dict()
                else:
                    verification_payload = json.loads(json.dumps(report, default=str))
                raw_issues = (verification_payload or {}).get("issues")
                issues: list[Any] = raw_issues if isinstance(raw_issues, list) else []
                for issue in issues:
                    if not isinstance(issue, dict):
                        continue
                    audit_findings.append(
                        {
                            "source": "verification.engine",
                            "type": issue.get("type") or issue.get("issue_type"),
                            "severity": issue.get("severity"),
                            "status": issue.get("status"),
                            "message": issue.get("message") or issue.get("description"),
                            "section": issue.get("section"),
                            "details": issue,
                        }
                    )
                metrics["verification_issues"] = len(issues)
                metrics["verification_status"] = (verification_payload or {}).get("status")
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"verify_draft failed: {type(exc).__name__}: {exc}")

        # 2) Claim proofs (trace binding)
        draft_sections = p.get("draft_text_by_section")
        if draft_sections is None and draft is not None:
            draft_sections = _draft_sections_text(draft)
        if isinstance(draft_sections, list) and draft_sections and trace_context:
            try:
                from app.verification.proof import verify_claim_proofs

                claim_proofs = verify_claim_proofs(draft_sections, trace_context)
                if isinstance(claim_proofs, dict):
                    for idx, ev in enumerate(claim_proofs.get("evidence_refs") or []):
                        if not isinstance(ev, dict):
                            continue
                        # claim proof refs may have different keys; try to map
                        doc_id = str(ev.get("document_id") or ev.get("document") or "")
                        page = ev.get("page_number") or ev.get("page")
                        span_start = ev.get("char_start")
                        span_end = ev.get("char_end")
                        quote = ev.get("quote")
                        text_hash = ev.get("text_hash")
                        if not doc_id:
                            continue
                        if page is None and (span_start is None or span_end is None):
                            continue
                        if text_hash and not str(text_hash).startswith("sha256:"):
                            text_hash = "sha256:" + str(text_hash)
                        page_label = ev.get("page_label")
                        manifest_id = ev.get("manifest_id")
                        evidence_refs.append(
                            EvidenceRef(
                                document_id=doc_id,
                                page=page,
                                page_label=str(page_label) if page_label is not None else None,
                                span_start=span_start,
                                span_end=span_end,
                                quote_hash=text_hash,
                                quote=str(quote) if quote else None,
                                manifest_id=(
                                    str(manifest_id) if manifest_id is not None else None
                                ),
                                metadata={"source": "claim_proofs", "ref_index": idx},
                            )
                        )
                    summary = claim_proofs.get("summary") or {}
                    metrics["claim_proofs"] = summary
                    if summary.get("unbound") or summary.get("insufficient_context"):
                        warnings.append(
                            "some draft claims are unbound or insufficiently "
                            "supported by trace evidence"
                        )
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"claim proof verification failed: {type(exc).__name__}: {exc}")

        # 3) Legal citation audit
        legal_text = str(p.get("legal_audit_text") or "")
        if not legal_text and isinstance(draft_sections, list):
            legal_text = "\n\n".join(text for _, text in draft_sections if text)
        if legal_text:
            try:
                as_of = p.get("as_of") or payload.as_of
                case_jurisdiction = p.get("case_jurisdiction")
                # prefer async report if session/adapter path available? sync is safe.
                from app.verification.legal_audit import build_legal_audit_report_sync

                legal_audit_report = build_legal_audit_report_sync(
                    legal_text,
                    as_of=as_of,
                    case_jurisdiction=case_jurisdiction,
                    settings=settings,
                    trace_context=trace_context,
                )
                if isinstance(legal_audit_report, dict):
                    for cit in legal_audit_report.get("citations") or []:
                        if not isinstance(cit, dict):
                            continue
                        # normalize to harness legal citation shape with honest status
                        verdict = (
                            cit.get("edition_status")
                            or cit.get("resolution_status")
                            or "unverified"
                        )
                        if verdict == "resolved":
                            verdict = "edition_unverified"
                        if verdict not in {
                            "unverified",
                            "edition_unverified",
                            "date_unresolved",
                            "source_unavailable",
                            "source_conflict",
                            "citation_not_found",
                            "applicability_unclear",
                            "insufficient_context",
                            "neutral",
                            "missing",
                            "not_applicable",
                        }:
                            verdict = "unverified"
                        # map missing/not_applicable to allowed unverified statuses
                        if verdict in {"missing", "not_applicable"}:
                            verdict = (
                                "citation_not_found" if verdict == "missing" else "unverified"
                            )
                        citation_obj = cit.get("citation") or {}
                        as_of_value = (
                            as_of.isoformat()
                            if isinstance(as_of, date)
                            else (str(as_of) if as_of else None)
                        )
                        legal_citations.append(
                            {
                                "code": citation_obj.get("code") or cit.get("code"),
                                "article": citation_obj.get("article") or cit.get("article"),
                                "verification_status": verdict,
                                "status": verdict,
                                "as_of": as_of_value,
                                "provenance": cit.get("provenance") or {},
                                "verdict": cit.get("verdict"),
                                "reasons": cit.get("reasons") or [],
                            }
                        )
                    metrics["legal_audit"] = legal_audit_report.get("summary") or {}
                    if (legal_audit_report.get("fail_closed") or {}).get("has_blocking"):
                        warnings.append("legal audit reported blocking issues (fail-closed)")
                    uncertainties.append(
                        "legal audit uses available local snapshot; "
                        "official edition verification may be unavailable"
                    )
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"legal audit failed: {type(exc).__name__}: {exc}")

        if draft is None and pack is None and not claim_proofs and not legal_audit_report:
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.INSUFFICIENT_EVIDENCE,
                warnings=["no draft/pack/claim-proof/legal-audit inputs provided"],
                uncertainties=["final audit could not run without inputs"],
            )

        blocking = any(
            (f.get("severity") in {"CRITICAL", "HIGH", "critical", "high"}) for f in audit_findings
        ) or bool(((legal_audit_report or {}).get("fail_closed") or {}).get("has_blocking"))
        if blocking:
            status = CapabilityStatus.CONFLICT
        elif warnings:
            status = CapabilityStatus.PARTIAL
        else:
            status = CapabilityStatus.OK

        uncertainties.append("audit does not replace human approval or four-eyes review")

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={
                "verification": verification_payload,
                "claim_proofs": claim_proofs,
                "legal_audit": legal_audit_report,
                "audit_findings": audit_findings,
                "legal_citations": legal_citations,
            },
            evidence_refs=evidence_refs,
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={
                "audit_findings": audit_findings,
                "legal_citations": legal_citations,
                "provenance_errors": [
                    f
                    for f in audit_findings
                    if "provenance" in str(f.get("type") or "").lower()
                ],
            },
            metrics=metrics,
        )
