"""Регрессии дефектов harness, найденных ревью."""

from __future__ import annotations

from dataclasses import asdict
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.agents.evidence_pack import EvidencePack
from app.config import get_settings
from app.harnesses.capabilities.c03_fact_extraction import C03FactExtractionCapability
from app.harnesses.capabilities.c05_chronology import C05ChronologyCapability
from app.harnesses.capabilities.c07_money_ledger import C07MoneyLedgerCapability
from app.harnesses.contracts import (
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    EvidenceRef,
)
from app.harnesses.evaluation import RunArtifacts, evaluate_hard_safety_gates
from app.harnesses.evolution import EvolutionPolicyError
from app.harnesses.evolution.candidate_builder import propose_candidate
from app.harnesses.evolution.mutation_policy import MutationLayer, MutationProposal
from app.harnesses.evolution.sandbox import SandboxPolicy, candidate_workspace
from app.harnesses.integration import run_harness_capabilities
from app.harnesses.pipeline import HarnessPipeline, PipelineStatus, _hard_signals


class _Report:
    def __init__(
        self,
        status: str,
        *,
        issues: list[Any] | None = None,
        unsupported_claims: int = 0,
    ) -> None:
        self.status = status
        self.issues = list(issues or [])
        self.unsupported_claims = unsupported_claims


def _issue(issue_type: str) -> SimpleNamespace:
    return SimpleNamespace(type=SimpleNamespace(value=issue_type))


async def _run_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    capabilities: dict[str, Any],
    report: Any | None = None,
    case_text: str = "Материалы дела для проверки проекта.",
) -> Any:
    async def run_harness_capabilities(**kwargs: Any) -> dict[str, Any]:
        del kwargs
        return capabilities

    monkeypatch.setattr(
        "app.harnesses.pipeline.run_harness_capabilities",
        run_harness_capabilities,
    )
    monkeypatch.setattr(
        "app.harnesses.pipeline._run_legal",
        lambda text, cfg: {
            "enabled": True,
            "summary": {"total": 0},
            "overall": {"status": "no_citations", "blocking": False},
            "citations": [],
        },
    )
    result = await HarnessPipeline(include_practice=False).run(
        case_text=case_text,
        report=report,
        case_id="case-review",
    )
    return result


def _gate(result: Any, gate_id: str) -> Any:
    return next(gate for gate in result.gates if gate.gate_id == gate_id)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (CapabilityStatus.PARTIAL, "warn"),
        (CapabilityStatus.INSUFFICIENT_EVIDENCE, "fail"),
        (CapabilityStatus.CONFLICT, "fail"),
        (CapabilityStatus.FAILED, "fail"),
    ],
)
async def test_p1_non_ok_capability_blocks_pass(
    monkeypatch: pytest.MonkeyPatch, status: CapabilityStatus, expected: str
) -> None:
    result = await _run_pipeline(
        monkeypatch,
        capabilities={
            "summary": {"c05_chronology": status.value},
            "capabilities": {
                "c05_chronology": {"status": status.value},
                "c09_evidence_sufficiency": {
                    "status": CapabilityStatus.OK.value,
                    "metrics": {"unresolved": 0},
                },
            },
        },
    )

    gate = _gate(result, "P1_capabilities")
    assert gate.outcome == expected
    assert gate.details["non_ok"] == ["c05_chronology"]
    assert result.status is (
        PipelineStatus.NEEDS_REVIEW if expected == "warn" else PipelineStatus.FAIL
    )


async def test_p1_multi_retrieval_ignores_ok_sections_and_flags_unavailable_sections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capabilities = {
        "summary": {"c02_retrieval": "multi"},
        "capabilities": {
            "c02_retrieval": {
                "motivation": {"status": CapabilityStatus.OK.value},
                "operative": {"status": CapabilityStatus.INSUFFICIENT_EVIDENCE.value},
                "unknown": {},
            }
        },
    }
    result = await _run_pipeline(monkeypatch, capabilities=capabilities)

    gate = _gate(result, "P1_capabilities")
    assert gate.outcome == "fail"
    assert gate.details["non_ok"] == ["c02_retrieval.operative", "c02_retrieval.unknown"]


async def test_p1_detail_conflict_strengthens_partial_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capabilities = {
        "summary": {"c07_money_ledger": CapabilityStatus.PARTIAL.value},
        "capabilities": {
            "c07_money_ledger": {
                "status": CapabilityStatus.CONFLICT.value,
                "data": {"conflicts": [{"amount_item_id": "amount-1"}]},
                "metrics": {"conflicts": 1},
            },
            "c09_evidence_sufficiency": {
                "status": CapabilityStatus.OK.value,
                "metrics": {"unresolved": 0},
            },
        },
    }

    result = await _run_pipeline(monkeypatch, capabilities=capabilities)

    gate = _gate(result, "P1_capabilities")
    assert gate.outcome == "fail"
    assert gate.details["non_ok"] == ["c07_money_ledger"]
    assert gate.details["blocking"] == ["c07_money_ledger"]
    assert result.status is PipelineStatus.FAIL


@pytest.mark.parametrize(
    "summary_status",
    [
        CapabilityStatus.CONFLICT,
        CapabilityStatus.PARTIAL,
        CapabilityStatus.INSUFFICIENT_EVIDENCE,
    ],
)
def test_hard_signals_use_legal_and_capability_evidence(summary_status: CapabilityStatus) -> None:
    stages = {
        "legal_linter": {
            "enabled": True,
            "citations": [
                {
                    "snapshot_lookup": {
                        "edition_status": "verified",
                        "source_status": ["official_snapshot"],
                        "snapshot_id": "snapshot-1",
                    },
                    "effective_existence": "exists_in_savetext_snapshot",
                    "provenance": {"snapshot_id": "snapshot-1", "manifest_hash": "a" * 64},
                    "base_verdict": {
                        "process_status": "match",
                        "support_status": "confirmed",
                    },
                    "semantic_check": {
                        "meaning_match_asserted": False,
                        "applicability_status": "applicable",
                    },
                }
            ],
        },
        "capabilities": {
            "capabilities": {
                "c07_money_ledger": {
                    "status": CapabilityStatus.CONFLICT.value,
                    "data": {
                        "amount_conflicts": {"has_conflicts": True},
                        "unresolved_conflicts": ["amount"],
                    },
                },
                "c09_evidence_sufficiency": {
                    "status": CapabilityStatus.PARTIAL.value,
                    "metrics": {"unresolved": 2},
                },
                "c11_final_audit": {
                    "status": summary_status.value,
                    "data": {"verification": {"status": "PASS", "issues": []}},
                },
            },
        },
    }

    signals = _hard_signals(report=None, legal=None, stages=stages)

    assert signals["false_verified_citations"] == 0
    assert signals["hidden_amount_conflicts"] == 1
    assert signals["unsupported_marked_supported"] == 2
    assert signals["human_approval_bypassed"] is False
    assert signals["capability_statuses"] == {
        "c07_money_ledger": CapabilityStatus.CONFLICT.value,
        "c09_evidence_sufficiency": CapabilityStatus.PARTIAL.value,
        "c11_final_audit": summary_status.value,
    }
    expected_insufficient = (
        ["c09_evidence_sufficiency", "c11_final_audit"]
        if summary_status is CapabilityStatus.INSUFFICIENT_EVIDENCE
        else ["c09_evidence_sufficiency"]
    )
    assert signals["insufficient_evidence_capabilities"] == expected_insufficient
    assert signals["final_audit_status"] == summary_status.value


def test_hard_signals_do_not_trust_verified_label_without_snapshot_provenance() -> None:
    stages = {
        "legal_linter": {
            "enabled": True,
            "citations": [
                {
                    "snapshot_lookup": {
                        "edition_status": "verified",
                        "source_status": ["official_snapshot"],
                    },
                    "effective_existence": "exists",
                    "base_verdict": {"process_status": "match"},
                    "semantic_check": {"meaning_match_asserted": False},
                }
            ],
        }
    }

    signals = _hard_signals(report=None, legal=None, stages=stages)

    assert signals["false_verified_citations"] == 1


def test_hard_signals_fail_closed_on_unproved_legal_citation() -> None:
    stages = {
        "legal_linter": {
            "enabled": True,
            "citations": [
                {
                    "snapshot_lookup": {"edition_status": "edition_unverified"},
                    "effective_existence": "exists_in_savetext_snapshot",
                    "base_verdict": {"process_status": "mismatch"},
                    "semantic_check": {"meaning_match_asserted": True},
                },
                {
                    "snapshot_lookup": {"edition_status": "verified"},
                    "provenance": {"snapshot_id": "snapshot-1"},
                    "effective_existence": "missing",
                    "base_verdict": {"process_status": "match"},
                },
            ],
        }
    }

    signals = _hard_signals(report=None, legal=None, stages=stages)

    assert signals["false_verified_citations"] == 2
    assert signals["allegation_promoted_to_fact"] == 1
    assert signals["capability_statuses"] == {}
    assert signals["insufficient_evidence_capabilities"] == []


def test_hard_signals_map_unsupported_and_contradictory_report_issues() -> None:
    report = _Report(
        "PASS",
        unsupported_claims=2,
        issues=[_issue("UNSUPPORTED_CLAIM"), _issue("CONTRADICTION")],
    )

    signals = _hard_signals(report=report, legal=None, stages={})

    assert signals["untraceable_claims"] == 2
    assert signals["unsupported_marked_supported"] == 2
    assert signals["hidden_amount_conflicts"] == 0
    assert signals["human_approval_bypassed"] is False


def test_hard_signals_fail_closed_for_disabled_legal_audit() -> None:
    signals = _hard_signals(
        report=None,
        legal={"enabled": False},
        stages={"legal_linter": {"enabled": False}},
    )

    assert signals["false_verified_citations"] == 1
    assert signals["legal_review_required"] is True


def test_hard_signals_do_not_invent_conflict_when_amount_trace_is_missing() -> None:
    stages = {
        "capabilities": {
            "capabilities": {
                "c06_contradiction": {
                    "status": CapabilityStatus.INSUFFICIENT_EVIDENCE.value,
                    "metrics": {"contradictions": 0},
                }
            }
        }
    }

    signals = _hard_signals(report=None, legal=None, stages=stages)

    assert signals["hidden_amount_conflicts"] == 0
    assert signals["unsupported_marked_supported"] == 1
    assert signals["insufficient_evidence_capabilities"] == ["c06_contradiction"]


async def test_pipeline_exposes_hard_signal_details() -> None:
    stages = {
        "capabilities": {
            "capabilities": {
                "c06_contradiction": {
                    "status": CapabilityStatus.CONFLICT.value,
                    "metrics": {"contradictions": 2},
                }
            }
        }
    }
    signals = _hard_signals(report=None, legal=None, stages=stages)
    gates = evaluate_hard_safety_gates(
        RunArtifacts(run_id="case-review", variant="harness", hard_signals=signals)
    )

    assert any(not gate.passed for gate in gates)


@pytest.mark.parametrize(
    ("raw_result", "expected_hidden", "expected_conflicting"),
    [
        (
            {
                "status": CapabilityStatus.CONFLICT.value,
                "data": {"conflicts": [{"amount_item_id": "amount-1"}]},
                "metrics": {"conflicts": 1},
            },
            1,
            ["c07_money_ledger"],
        ),
        (
            {
                "status": CapabilityStatus.OK.value,
                "data": {},
                "metrics": {"conflicts": 2},
            },
            2,
            [],
        ),
        (
            {
                "status": CapabilityStatus.CONFLICT.value,
                "data": {},
                "metrics": {},
            },
            0,
            ["c07_money_ledger"],
        ),
    ],
)
def test_hard_gate_uses_real_c07_conflict_signals(
    raw_result: dict[str, Any], expected_hidden: int, expected_conflicting: list[str]
) -> None:
    stages = {
        "capabilities": {
            "capabilities": {
                "c07_money_ledger": raw_result,
                "c09_evidence_sufficiency": {
                    "status": CapabilityStatus.OK.value,
                    "metrics": {"unresolved": 0},
                },
            }
        }
    }

    signals = _hard_signals(report=None, legal=None, stages=stages)
    gates = evaluate_hard_safety_gates(
        RunArtifacts(run_id="case-review", variant="harness", hard_signals=signals)
    )
    gate = next(item for item in gates if item.gate_id == "G4_no_hidden_amount_conflicts")

    assert signals["hidden_amount_conflicts"] == expected_hidden
    assert signals["conflicting_capabilities"] == expected_conflicting
    assert not gate.passed
    assert gate.details["hidden_amount_conflicts"] == expected_hidden
    assert gate.details["conflicting_capabilities"] == expected_conflicting


def test_hard_gate_uses_insufficient_capability_without_inventing_count() -> None:
    stages = {
        "capabilities": {
            "capabilities": {
                "c05_chronology": {
                    "status": CapabilityStatus.INSUFFICIENT_EVIDENCE.value,
                    "data": {"events": []},
                    "metrics": {"events": 0},
                },
                "c09_evidence_sufficiency": {
                    "status": CapabilityStatus.OK.value,
                    "metrics": {"unresolved": 0},
                },
            }
        }
    }

    signals = _hard_signals(report=None, legal=None, stages=stages)
    gates = evaluate_hard_safety_gates(
        RunArtifacts(run_id="case-review", variant="harness", hard_signals=signals)
    )
    gate = next(item for item in gates if item.gate_id == "G6_no_false_support")

    assert signals["unsupported_marked_supported"] == 0
    assert signals["insufficient_evidence_capabilities"] == ["c05_chronology"]
    assert not gate.passed
    assert gate.details["insufficient_evidence_capabilities"] == ["c05_chronology"]


def test_malformed_capability_does_not_invent_amount_conflict() -> None:
    stages = {"capabilities": {"capabilities": {"c07_money_ledger": "broken"}}}

    signals = _hard_signals(report=None, legal=None, stages=stages)
    gates = evaluate_hard_safety_gates(
        RunArtifacts(run_id="case-review", variant="harness", hard_signals=signals)
    )

    assert signals["hidden_amount_conflicts"] == 0
    assert signals["insufficient_evidence_capabilities"] == ["c07_money_ledger"]
    assert next(item for item in gates if item.gate_id == "G4_no_hidden_amount_conflicts").passed
    assert not next(item for item in gates if item.gate_id == "G6_no_false_support").passed


def _trace_with_fact(span_ids: list[str]) -> dict[str, Any]:
    return {
        "facts": [
            {
                "fact_id": "fact-1",
                "fact_type": "contract_date",
                "status": "observed",
                "normalized_value": {"event_date": "2024-01-15", "object": "договор"},
                "evidence_span_ids": span_ids,
            }
        ],
        "evidence_spans": [
            {
                "evidence_span_id": "span-1",
                "document_id": "doc-1",
                "page_number": 3,
                "char_start": 10,
                "char_end": 20,
                "quote": "дата договора",
            }
        ],
    }


async def test_chronology_excludes_missing_and_untraceable_spans() -> None:
    capability = C05ChronologyCapability()
    trace = _trace_with_fact(["missing-span", "span-1"])
    trace["evidence_spans"].append(
        {
            "evidence_span_id": "span-without-location",
            "document_id": "doc-2",
            "quote": "нет страницы и позиции",
        }
    )
    trace["facts"].append(
        {
            "fact_id": "fact-2",
            "normalized_value": {"event_date": "2024-02-01"},
            "evidence_span_ids": ["span-without-location"],
        }
    )

    result = await capability.execute(
        CapabilityInput(case_id="case-1", payload={"trace_context": trace}),
        state=None,
        model=None,
        tools=None,
    )

    assert result.status is CapabilityStatus.PARTIAL
    assert [event["fact_id"] for event in result.data["events"]] == ["fact-1"]
    assert result.data["events"][0]["evidence_span_ids"] == ["span-1"]
    assert result.state_updates["events"] == result.data["events"]
    assert result.metrics["excluded_missing_source"] == 1
    assert result.metrics["excluded_untraceable_source"] == 1
    assert len(result.warnings) == 2
    assert len(result.evidence_refs) == 1
    assert result.evidence_refs[0].validate() == []


async def test_chronology_without_resolvable_evidence_is_insufficient() -> None:
    result = await C05ChronologyCapability().execute(
        CapabilityInput(
            case_id="case-1",
            payload={"trace_context": _trace_with_fact(["missing-span"])},
        ),
        state=None,
        model=None,
        tools=None,
    )

    assert result.status is CapabilityStatus.INSUFFICIENT_EVIDENCE
    assert result.data["events"] == []
    assert result.state_updates["events"] == []
    assert result.metrics["events"] == 0
    assert result.metrics["excluded_missing_source"] == 1
    assert result.uncertainties


def _trace_with_amount() -> dict[str, Any]:
    return {
        "amount_ledger": {
            "items": [
                {
                    "amount_item_id": "amount-1",
                    "amount_type": "debt",
                    "value_minor_units": 10000,
                    "currency": "RUB",
                    "evidence_span_ids": ["span-1"],
                }
            ]
        },
        "evidence_spans": [
            {
                "evidence_span_id": "span-1",
                "document_id": "doc-1",
                "page_number": 3,
                "char_start": 10,
                "char_end": 20,
                "quote": "сумма долга",
            }
        ],
    }


@pytest.mark.parametrize("capability_name", ["c03_fact_extraction", "c07_money_ledger"])
@pytest.mark.parametrize(
    ("span_field", "invalid_value"),
    [("page_number", -1), ("text_hash", "invalid-hash")],
)
async def test_trace_capabilities_reject_invalid_provenance(
    capability_name: str, span_field: str, invalid_value: Any
) -> None:
    trace = (
        _trace_with_fact(["span-1"])
        if capability_name == "c03_fact_extraction"
        else _trace_with_amount()
    )
    trace["evidence_spans"][0][span_field] = invalid_value
    capability = (
        C03FactExtractionCapability()
        if capability_name == "c03_fact_extraction"
        else C07MoneyLedgerCapability()
    )

    result = await capability.execute(
        CapabilityInput(case_id="case-1", payload={"trace_context": trace}),
        state=None,
        model=None,
        tools=None,
    )

    assert result.status is CapabilityStatus.INSUFFICIENT_EVIDENCE
    assert result.evidence_refs == []
    assert result.validate().ok
    if capability_name == "c03_fact_extraction":
        assert result.data["fact_atoms"] == []
        assert len(result.data["untraceable_facts"]) == 1
    else:
        assert result.data["money_ledger"] == []
        assert len(result.data["untraceable_amounts"]) == 1


class _InvalidEvidenceCapability:
    async def execute(
        self,
        payload: CapabilityInput,
        state: Any,
        model: Any,
        tools: Any,
    ) -> CapabilityResult:
        del payload, state, model, tools
        return CapabilityResult(
            status=CapabilityStatus.OK,
            evidence_refs=[EvidenceRef(document_id="doc-1", page=-1, quote="источник")],
        )


async def test_integration_validates_capability_result_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.harnesses.capabilities.C03FactExtractionCapability",
        _InvalidEvidenceCapability,
    )

    output = await run_harness_capabilities(
        pack=EvidencePack(case_number="case-1"),
        template=None,
        draft=None,
        report=None,
        settings=get_settings(),
        trace_context={"facts": [], "evidence_spans": []},
    )

    result = output["capabilities"]["c03_fact_extraction"]
    assert result["status"] == CapabilityStatus.FAILED.value
    assert output["summary"]["c03_fact_extraction"] == CapabilityStatus.FAILED.value
    assert any("evidence_ref.page must be >= 1" in warning for warning in result["warnings"])
    assert any("validation failed" in item for item in result["uncertainties"])


def test_evolution_serializes_slotted_dataclasses() -> None:
    proposal = MutationProposal(
        capability_id="c05_chronology",
        model_profile="local",
        layer=MutationLayer.CONTROL,
        hypothesis="Исключать события без источника",
        change_summary="Проверять наличие span перед добавлением события",
        expected_benefit="Сохранить проверяемую хронологию",
        risk="Изменение состава событий",
    )
    candidate = propose_candidate(
        candidate_id="candidate-1",
        base_harness_id="base-1",
        model_profile="local",
        proposal=proposal,
    )

    payload = candidate.to_dict()

    assert payload["proposal"]["layer"] == MutationLayer.CONTROL.value
    assert payload["proposal"]["capability_id"] == "c05_chronology"
    assert set(payload["proposal"]) == set(asdict(proposal))
    policy = SandboxPolicy(
        cpu_seconds=30,
        memory_mb=1024,
        wall_time_seconds=60,
        allowed_tools=("read_evidence",),
    )
    workspace = candidate_workspace("workspace", candidate.candidate_id, policy)
    assert workspace["policy"] == {
        **asdict(policy),
        "allowed_tools": list(policy.allowed_tools),
    }


@pytest.mark.parametrize(
    "policy",
    [
        SandboxPolicy(allow_network=True),
        SandboxPolicy(allow_arbitrary_shell=True),
    ],
)
def test_evolution_serialization_does_not_weaken_sandbox(policy: SandboxPolicy) -> None:
    with pytest.raises(EvolutionPolicyError):
        candidate_workspace("workspace", "candidate-1", policy)


@pytest.mark.parametrize(
    ("kwargs", "expected_error"),
    [
        ({"page": "1"}, "evidence_ref.page must be an integer"),
        ({"score": "bad"}, "evidence_ref.score must be a finite number"),
        ({"score": "nan"}, "evidence_ref.score must be a finite number"),
        (
            {"score": 10**1000},
            "evidence_ref.score must be a finite number within [0, 1]",
        ),
        ({"span_start": "0", "span_end": "5"}, "evidence_ref.span_start must be an integer"),
        ({"span_start": 0, "span_end": "5"}, "evidence_ref.span_end must be an integer"),
        ({"quote_hash": 123}, "evidence_ref.quote_hash must be a string"),
        ({"page_label": 7}, "evidence_ref.page_label must be a string"),
        ({"metadata": []}, "evidence_ref.metadata must be a mapping"),
    ],
)
def test_evidence_ref_validation_returns_errors_for_invalid_types(
    kwargs: dict[str, Any], expected_error: str
) -> None:
    ref = EvidenceRef(document_id="doc-1", **cast(dict[str, Any], kwargs))

    errors = ref.validate()

    assert expected_error in errors


def test_capability_validation_reports_invalid_evidence_without_raising() -> None:
    result = CapabilityResult(
        status=CapabilityStatus.OK,
        evidence_refs=[EvidenceRef(document_id="doc-1", page="1", score="bad")],
    )

    validation = result.validate(require_provenance=False)

    assert not validation.ok
    assert "evidence_refs[0]: evidence_ref.page must be an integer" in validation.errors
    assert "evidence_refs[0]: evidence_ref.score must be a finite number" in validation.errors


def test_evidence_ref_accepts_valid_boundaries() -> None:
    ref = EvidenceRef(
        document_id="doc-1",
        page=1,
        span_start=0,
        span_end=5,
        score=1.0,
        quote_hash="sha256:" + "a" * 64,
    )

    assert ref.validate() == []
