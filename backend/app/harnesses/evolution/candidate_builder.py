"""Candidate harness proposal/build scaffold (offline, no auto-apply)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from . import EvolutionPolicyError
from .mutation_policy import MutationProposal, is_forbidden


@dataclass(frozen=True, slots=True)
class CandidateSpec:
    candidate_id: str
    base_harness_id: str
    model_profile: str
    proposal: MutationProposal
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "base_harness_id": self.base_harness_id,
            "model_profile": self.model_profile,
            "proposal": asdict(self.proposal) | {"layer": self.proposal.layer.value},
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }


def propose_candidate(
    *,
    candidate_id: str,
    base_harness_id: str,
    model_profile: str,
    proposal: MutationProposal,
) -> CandidateSpec:
    text = f"{proposal.hypothesis} {proposal.change_summary}"
    if is_forbidden(text):
        raise EvolutionPolicyError("forbidden mutation proposal (safety/provenance/promotion)")
    return CandidateSpec(
        candidate_id=candidate_id,
        base_harness_id=base_harness_id,
        model_profile=model_profile,
        proposal=proposal,
        created_at=datetime.now(UTC).isoformat(),
    )
