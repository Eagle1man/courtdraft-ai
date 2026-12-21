"""Offline-only harness evolution lab scaffolding.

Evolution must never run in user/runtime request paths and must never
auto-promote a candidate to production. Production reads only frozen,
reviewed manifests/artifacts.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.harnesses.registry import HarnessProfile, ProfileStatus, canonical_manifest_hash


class EvolutionPolicyError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class FrozenArtifact:
    artifact_id: str
    kind: str  # profile|harness|eval_report|stress_case
    sha256: str
    path: str
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "kind": self.kind,
            "sha256": self.sha256,
            "path": self.path,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }


def assert_evolution_offline(settings: Any) -> None:
    """Fail closed if evolution is not explicitly enabled for offline use."""

    if not bool(getattr(settings, "harness_capability_evolution_enabled", False)):
        raise EvolutionPolicyError(
            "harness capability evolution is disabled (harness_capability_evolution_enabled=false)"
        )


def assert_not_runtime_promotion(target: str = "production") -> None:
    raise EvolutionPolicyError(
        f"auto-promotion to {target} is forbidden; candidates require human review "
        "and a frozen/signed artifact"
    )


def sandbox_path(root: str | Path, candidate_id: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in candidate_id)
    return Path(root) / "sandbox" / safe


def freeze_profile_manifest(
    profile: HarnessProfile | Mapping[str, Any],
    out_path: str | Path,
    *,
    reviewed_by: str | None = None,
) -> FrozenArtifact:
    """Write an immutable copy of a profile manifest with content hash.

    This does not activate the profile. Active/runnable promotion is a separate,
    human-reviewed step.
    """

    data = profile.to_dict() if isinstance(profile, HarnessProfile) else dict(profile)
    digest = canonical_manifest_hash(data)
    payload: dict[str, Any] = {
        "frozen": True,
        "frozen_at": datetime.now(UTC).isoformat(),
        "reviewed_by": reviewed_by,
        "manifest_sha256": digest,
        "profile": data,
    }
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return FrozenArtifact(
        artifact_id=str(data.get("harness_id") or path.stem),
        kind="profile",
        sha256=digest,
        path=str(path),
        created_at=payload["frozen_at"],
        metadata={"reviewed_by": reviewed_by or "", "status": str(data.get("status") or "")},
    )


def load_frozen_profile(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("frozen"):
        raise EvolutionPolicyError("production may only read frozen profile artifacts")
    profile = data.get("profile")
    if not isinstance(profile, dict):
        raise EvolutionPolicyError("frozen artifact missing profile payload")
    expected = str(data.get("manifest_sha256") or "")
    actual = canonical_manifest_hash(profile)
    if expected != actual:
        raise EvolutionPolicyError(
            f"frozen profile hash mismatch: expected {expected}, got {actual}"
        )
    status = str(profile.get("status") or "")
    if status != ProfileStatus.ACTIVE.value:
        # readable for audit, but not runnable in production routing
        profile = dict(profile)
        profile["_frozen_but_not_active"] = True
    return profile


def hash_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
