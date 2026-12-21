"""Sandbox constraints for candidate harness evaluation (offline scaffold).

No candidate code is executed by this scaffold. Real execution must be
allowlisted, resource-limited, and human-reviewed before promotion.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from . import EvolutionPolicyError, sandbox_path


@dataclass(frozen=True, slots=True)
class SandboxPolicy:
    allow_network: bool = False
    allow_arbitrary_shell: bool = False
    allow_filesystem_write_outside_sandbox: bool = False
    cpu_seconds: int | None = None
    memory_mb: int | None = None
    wall_time_seconds: int | None = None
    allowed_tools: tuple[str, ...] = ()


def enforce_offline_sandbox(policy: SandboxPolicy) -> None:
    if policy.allow_network:
        raise EvolutionPolicyError("sandbox policy forbids network access in offline evolution")
    if policy.allow_arbitrary_shell:
        raise EvolutionPolicyError("sandbox policy forbids arbitrary shell access")


def candidate_workspace(
    root: str, candidate_id: str, policy: SandboxPolicy | None = None
) -> dict[str, Any]:
    policy = policy or SandboxPolicy()
    enforce_offline_sandbox(policy)
    path = sandbox_path(root, candidate_id)
    policy_data = asdict(policy)
    policy_data["allowed_tools"] = list(policy.allowed_tools)
    return {"path": str(path), "policy": policy_data}
