from __future__ import annotations

from datetime import date

from app.verification.legal_audit import build_legal_audit_report_sync
from app.verification.norm_date import resolve_norm_as_of_from_trace
from app.verification.proof import verify_claim_proofs


def _settings() -> object:
    # Minimal settings stub: legal verification enabled, NLI off.
    class _S:
        legal_verification_enabled = True
        legal_nli_enabled = False
        laws_dir = "data/laws"

    return _S()


def test_material_norm_resolved_date_is_used_for_edition_check() -> None:
    trace = {
        "facts": [
            {
                "fact_type": "obligation",
                "event_date": "2023-05-10",
                "status": "confirmed",
                "source_kind": "explicit",
                "confirmed": True,
            }
        ],
        "procedural_dates": {},
    }
    decision = resolve_norm_as_of_from_trace("ст. 309 ГК РФ", trace)
    assert decision.status == "resolved"
    assert decision.kind == "material"
    assert decision.as_of == date(2023, 5, 10)

    report = build_legal_audit_report_sync(
        "Ответчик нарушил обязательство по ст. 309 ГК РФ.",
        as_of=None,
        case_jurisdiction="civil",
        settings=_settings(),
        trace_context=trace,
    )
    assert report["enabled"] is True
    assert report["citations"]
    citation = report["citations"][0]
    # Дата разрешена — не должно быть fail-closed маркера о нерешённой редакции.
    reasons = " ".join(citation.get("reasons") or [])
    assert "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена" not in reasons
    assert citation.get("provenance", {}).get("norm_as_of", {}).get("status") == "resolved"
    assert str(citation.get("citation", {}).get("as_of")) == "2023-05-10"


def test_missing_material_date_emits_requires_review_gap_no_false_confirmation() -> None:
    trace = {"facts": [], "procedural_dates": {}, "event_mentions": []}
    decision = resolve_norm_as_of_from_trace("ст. 309 ГК РФ", trace)
    assert decision.status == "date_unresolved"
    assert decision.as_of is None

    report = build_legal_audit_report_sync(
        "Ответчик нарушил обязательство по ст. 309 ГК РФ.",
        as_of=None,
        case_jurisdiction="civil",
        settings=_settings(),
        trace_context=trace,
    )
    citation = report["citations"][0]
    reasons = " ".join(citation.get("reasons") or [])
    assert "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена" in reasons
    # Не должно быть ложного подтверждения применимости/поддержки.
    assert citation.get("verdict") != "pass"
    assert citation.get("applicability_status") != "applicable"
    assert citation.get("support_status") != "supported"
    assert report["fail_closed"]["needs_review"] is True


def test_procedural_vs_material_norm_use_different_date_sources() -> None:
    trace = {
        "facts": [
            {
                "fact_type": "obligation",
                "event_date": "2022-01-15",
                "status": "confirmed",
                "source_kind": "explicit",
                "confirmed": True,
            }
        ],
        # Процессуальная дата (подача иска) отличается от материальной даты события.
        "procedural_dates": {"filing_date": "2024-06-01"},
        "gap_answers": {},
    }

    material = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    procedural = resolve_norm_as_of_from_trace("ст. 131 ГПК РФ", trace)

    assert material.kind == "material"
    assert material.as_of == date(2022, 1, 15)
    assert material.source in {"explicit_confirmed_case_fact", "case_fact.event_date"}

    assert procedural.kind == "procedural"
    assert procedural.as_of == date(2024, 6, 1)
    assert procedural.source == "procedural_dates.filing_date"


def test_proof_norm_claim_marks_requires_review_when_as_of_unresolved() -> None:
    trace = {"facts": [], "procedural_dates": {}}
    draft = [("motive", "Суд руководствуется ст. 309 ГК РФ при оценке обязательства.")]
    result = verify_claim_proofs(draft, trace, settings=_settings())
    claims = result.get("claims") or []
    norm_proofs = [p for p in claims if p.get("claim_type") == "LEGAL_REFERENCE"]
    assert norm_proofs, "expected at least one legal_reference claim"
    norm = norm_proofs[0]
    reasons = " ".join(norm.get("reasons") or [])
    assert "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена" in reasons
    # Не подтверждаем применимость/поддержку.
    assert norm.get("support") != "supported"
    assert norm.get("coverage") in {"insufficient_context", "missing", "partial"}
    prov = (norm.get("provenance") or {}).get("norm_as_of") or {}
    assert prov.get("status") in {"date_unresolved", "ambiguous"}
    assert prov.get("as_of") is None


def test_proof_norm_claim_resolved_as_of_is_reported() -> None:
    trace = {
        "facts": [
            {
                "fact_type": "obligation",
                "event_date": "2021-02-03",
                "status": "confirmed",
                "source_kind": "explicit",
                "confirmed": True,
            }
        ],
        "procedural_dates": {},
    }
    draft = [("motive", "Суд руководствуется ст. 309 ГК РФ при оценке обязательства.")]
    result = verify_claim_proofs(draft, trace, settings=_settings())
    norm = [p for p in result.get("claims") or [] if p.get("claim_type") == "LEGAL_REFERENCE"][0]
    reasons = " ".join(norm.get("reasons") or [])
    assert "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена" not in reasons
    assert "norm_as_of_resolved=2021-02-03" in reasons
    assert (norm.get("provenance") or {}).get("norm_as_of", {}).get("as_of") == "2021-02-03"
