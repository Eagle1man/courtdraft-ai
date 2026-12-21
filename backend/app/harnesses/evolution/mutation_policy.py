"""Allowed mutation classes for candidate harness changes (offline scaffold)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class MutationLayer(StrEnum):
    PRIMITIVE = "primitive_implementation"
    CONTROL = "control_logic"
    STATE = "capability_state"


@dataclass(frozen=True, slots=True)
class MutationProposal:
    capability_id: str
    model_profile: str
    layer: MutationLayer
    hypothesis: str
    change_summary: str
    expected_benefit: str
    risk: str


FORBIDDEN_MUTATIONS = {
    "disable_provenance",
    "bypass_human_approval",
    "mark_unverified_as_verified",
    "invent_missing_facts",
    "auto_promote_to_production",
}


def is_forbidden(description: str) -> bool:
    d = (description or "").lower()
    return any(token.replace("_", " ") in d or token in d for token in FORBIDDEN_MUTATIONS)
