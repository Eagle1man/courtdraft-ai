"""C08: read-only access to local legal snapshot/registry (no network, no verified status)."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c08_local_law_snapshot"
_CAPABILITY_VERSION = "0.1.0"


def _parse_as_of(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None


class C08LocalLawSnapshotCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Local law snapshot lookup",
            description=(
                "Read-only lookup in local legal snapshot/registry. Returns provisions "
                "and citations with honest provenance/status; never marks results verified."
            ),
            deterministic_primitives=[
                "snapshot_lookup",
                "edition_resolution",
                "provenance_labeling",
            ],
            requires_model=False,
            state_fields=["legal_citations"],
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
        from app.services.legal_sources import EditionResolver, LocalLegalAdapter

        p = payload.payload
        code = str(p.get("code") or "").strip()
        article = str(p.get("article") or "").strip()
        query = str(p.get("query") or "").strip()
        as_of = _parse_as_of(p.get("as_of")) or payload.as_of
        limit = int(p.get("limit") or 10)

        adapter = getattr(tools, "legal_adapter", None)
        if adapter is None:
            laws_dir = p.get("laws_dir")
            db_path = p.get("db_path")
            try:
                adapter = LocalLegalAdapter(laws_dir=laws_dir, db_path=db_path)
            except Exception as exc:  # noqa: BLE001
                return result(
                    capability_id=_CAPABILITY_ID,
                    capability_version=_CAPABILITY_VERSION,
                    status=CapabilityStatus.FAILED,
                    warnings=[
                        f"failed to initialize local legal adapter: "
                        f"{type(exc).__name__}: {exc}"
                    ],
                )

        resolver = EditionResolver(adapter)
        citations: list[dict[str, Any]] = []
        warnings: list[str] = []
        uncertainties: list[str] = []

        try:
            if code and article:
                resolution = resolver.resolve_sync(
                    code,
                    article,
                    as_of=as_of,
                    part=p.get("part"),
                    point=p.get("point"),
                )
                hit = resolution.provision
                verification_status = resolution.status
                if verification_status == "resolved":
                    # Without official proof this must not be exposed as verified.
                    verification_status = "edition_unverified"
                cit: dict[str, Any] = {
                    "code": code,
                    "article": article,
                    "part": p.get("part"),
                    "point": p.get("point"),
                    "as_of": as_of.isoformat() if as_of else None,
                    "verification_status": verification_status,
                    "source_status": (hit.source_status if hit else "missing"),
                    "resolution_status": resolution.status,
                    "history_available": resolution.history_available,
                    "limitations": list(resolution.limitations),
                    "text": (hit.text if hit else ""),
                    "source_name": (hit.source_name if hit else ""),
                    "source_url": (hit.source_url if hit else ""),
                    "metadata": (hit.metadata if hit else {}),
                }
                if hit:
                    hit_meta = hit.metadata or {}
                    cit["provision_id"] = hit_meta.get("provision_id") or hit_meta.get(
                        "edition_id"
                    )
                    cit["act_id"] = hit_meta.get("act_id")
                    cit["effective_from"] = (
                        hit.effective_from.isoformat() if hit.effective_from else None
                    )
                    cit["effective_to"] = (
                        hit.effective_to.isoformat() if hit.effective_to else None
                    )
                citations.append(cit)
                if resolution.status == "missing":
                    warnings.append(f"provision not found: {code} art. {article}")
                elif resolution.status in {"edition_unverified", "date_unresolved"}:
                    uncertainties.append(
                        f"edition/history unresolved for {code} art. {article} "
                        f"({resolution.status})"
                    )
            elif query:
                hits = adapter.search_provisions_sync(
                    query, code=code or None, as_of=as_of, limit=limit
                )
                for hit in hits:
                    # search path has no full edition proof; keep honest.
                    citations.append(
                        {
                            "code": hit.code,
                            "article": hit.article,
                            "part": hit.part,
                            "point": hit.point,
                            "as_of": as_of.isoformat() if as_of else None,
                            "verification_status": "edition_unverified" if as_of else "unverified",
                            "source_status": hit.source_status,
                            "history_available": hit.history_available,
                            "limitations": list(hit.limitations),
                            "text": hit.text,
                            "source_name": hit.source_name,
                            "source_url": hit.source_url,
                            "metadata": hit.metadata,
                            "effective_from": (
                                hit.effective_from.isoformat() if hit.effective_from else None
                            ),
                            "effective_to": (
                                hit.effective_to.isoformat() if hit.effective_to else None
                            ),
                        }
                    )
                if not citations:
                    warnings.append("no local provisions matched query")
            else:
                return result(
                    capability_id=_CAPABILITY_ID,
                    capability_version=_CAPABILITY_VERSION,
                    status=CapabilityStatus.FAILED,
                    warnings=["provide code+article or query for local law lookup"],
                )
        except Exception as exc:  # noqa: BLE001
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.FAILED,
                warnings=[f"local law lookup failed: {type(exc).__name__}: {exc}"],
            )

        if not citations:
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif any(c.get("verification_status") in {"missing", "source_conflict"} for c in citations):
            status = CapabilityStatus.CONFLICT
        elif warnings or uncertainties:
            status = CapabilityStatus.PARTIAL
        else:
            status = CapabilityStatus.OK

        uncertainties.append("local snapshot lookup is not proof of verified legal applicability")
        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={"legal_citations": citations, "as_of": as_of.isoformat() if as_of else None},
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={"legal_citations": citations},
            metrics={"citations": len(citations)},
        )
