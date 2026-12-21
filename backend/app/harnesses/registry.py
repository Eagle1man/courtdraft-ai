"""Frozen registry of model-specific harness profiles.

A profile is an exact model identity plus harness version and measured runtime
limits. The registry never guesses a profile from a model family name: routing
is by (model_id, revision, adapter_id).

Built-in entries are deliberately marked draft/server_only/requires_adapter
until real revisions, quantization, chat templates and context budgets are
measured. A draft profile is visible for introspection but is not runnable.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

_UNPINNED = {
    "",
    "unpinned",
    "unknown",
    "pending",
    "tbd",
    "todo",
    "required_pinned_revision",
    "required_runtime_value",
}

# Local HF tokenizer for the Vikhr-7B GGUF (same parent model), if present.
_VIKHR_TOKENIZER_PATH = str(
    Path(__file__).resolve().parents[3]
    / "models"
    / "external"
    / "hf"
    / "Vikhrmodels__Vikhr-7B-instruct_0.2"
    / "tokenizer"
)


class ProfileStatus(StrEnum):
    ACTIVE = "active"
    SERVER_ONLY = "server_only"
    REQUIRES_ADAPTER = "requires_adapter"
    DRAFT = "draft"
    DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class HarnessProfile:
    harness_id: str
    model_id: str
    revision: str
    tokenizer_id: str
    adapter_id: str | None
    quantization: str | None
    backend: str
    status: ProfileStatus
    harness_version: str = "0.1.0"
    capability_library_version: str = "0.1.0"
    state_schema_version: int = 1
    max_context_tokens: int | None = None
    max_output_tokens: int | None = None
    timeout_seconds: int | None = None
    budgets: Mapping[str, Any] = field(default_factory=dict)
    flags: Mapping[str, bool] = field(default_factory=dict)
    blocked_reason: str = ""
    manifest_sha256: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def identity(self) -> tuple[str, str, str | None]:
        return (self.model_id, self.revision, self.adapter_id)

    @property
    def requires_adapter(self) -> bool:
        return bool(self.metadata.get("requires_adapter")) or "lora" in self.harness_id.lower()

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.harness_id.strip():
            errors.append("harness_id is required")
        if not self.model_id.strip():
            errors.append("model_id is required")
        if not self.tokenizer_id.strip():
            errors.append("tokenizer_id is required")
        if not self.backend.strip():
            errors.append("backend is required")
        if not self.harness_version.strip():
            errors.append("harness_version is required")
        if self.state_schema_version < 1:
            errors.append("state_schema_version must be >= 1")
        if self.requires_adapter and not (self.adapter_id or "").strip():
            errors.append("adapter_id is required for a LoRA/adapted profile")

        if self.status == ProfileStatus.ACTIVE:
            if self.revision.strip().lower() in _UNPINNED:
                errors.append("active profile requires a pinned model revision")
            if not (self.quantization or "").strip():
                errors.append("active profile requires measured quantization")
            if not self.max_context_tokens or self.max_context_tokens <= 0:
                errors.append("active profile requires measured max_context_tokens")
            if not self.max_output_tokens or self.max_output_tokens <= 0:
                errors.append("active profile requires measured max_output_tokens")
            if not self.timeout_seconds or self.timeout_seconds <= 0:
                errors.append("active profile requires measured timeout_seconds")
            if (
                self.max_context_tokens
                and self.max_output_tokens
                and self.max_output_tokens >= self.max_context_tokens
            ):
                errors.append("max_output_tokens must be smaller than max_context_tokens")
            flags = self.flags
            if flags.get("require_provenance") is not True:
                errors.append("active profile cannot disable provenance")
            if flags.get("require_human_approval") is not True:
                errors.append("active profile cannot disable human approval")
            if flags.get("allow_external_llm") is True:
                errors.append("active profile cannot allow external LLM by default")
        return errors

    @property
    def is_runnable(self) -> bool:
        return self.status == ProfileStatus.ACTIVE and not self.validate()

    def to_dict(self) -> dict[str, Any]:
        return {
            "harness_id": self.harness_id,
            "model": {
                "model_id": self.model_id,
                "revision": self.revision,
                "tokenizer_id": self.tokenizer_id,
                "adapter_id": self.adapter_id,
                "quantization": self.quantization,
                "backend": self.backend,
            },
            "status": str(self.status),
            "harness_version": self.harness_version,
            "capability_library_version": self.capability_library_version,
            "state_schema_version": self.state_schema_version,
            "max_context_tokens": self.max_context_tokens,
            "max_output_tokens": self.max_output_tokens,
            "timeout_seconds": self.timeout_seconds,
            "budgets": dict(self.budgets),
            "flags": dict(self.flags),
            "blocked_reason": self.blocked_reason,
            "manifest_sha256": self.manifest_sha256,
            "metadata": dict(self.metadata),
        }


class HarnessRegistryError(ValueError):
    pass


class HarnessRegistry:
    """Mutable during assembly, frozen before runtime use."""

    def __init__(self) -> None:
        self._profiles: dict[str, HarnessProfile] = {}
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    def register(self, profile: HarnessProfile, *, replace: bool = False) -> None:
        if self._frozen:
            raise HarnessRegistryError("registry is frozen")
        errors = profile.validate()
        if errors:
            raise HarnessRegistryError(
                f"invalid profile {profile.harness_id!r}: " + "; ".join(errors)
            )
        if profile.harness_id in self._profiles and not replace:
            raise HarnessRegistryError(f"profile {profile.harness_id!r} already registered")
        self._profiles[profile.harness_id] = profile

    def register_many(self, profiles: list[HarnessProfile], *, replace: bool = False) -> None:
        for profile in profiles:
            self.register(profile, replace=replace)

    def freeze(self) -> None:
        self._frozen = True

    def get(self, harness_id: str) -> HarnessProfile:
        try:
            return self._profiles[harness_id]
        except KeyError as exc:
            raise HarnessRegistryError(f"unknown harness profile {harness_id!r}") from exc

    def list_profiles(self) -> list[HarnessProfile]:
        return sorted(self._profiles.values(), key=lambda p: p.harness_id)

    def find_exact(
        self,
        *,
        model_id: str,
        revision: str | None = None,
        adapter_id: str | None = None,
    ) -> list[HarnessProfile]:
        found = []
        for profile in self._profiles.values():
            if profile.model_id != model_id:
                continue
            if revision is not None and profile.revision != revision:
                continue
            if adapter_id is not None and profile.adapter_id != adapter_id:
                continue
            found.append(profile)
        return sorted(found, key=lambda p: p.harness_id)

    def snapshot_hash(self) -> str:
        payload = [profile.to_dict() for profile in self.list_profiles()]
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def canonical_manifest_hash(data: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(data), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def profile_from_dict(data: Mapping[str, Any]) -> HarnessProfile:
    """Build a profile from a JSON/YAML manifest (flat or nested form)."""

    model = data.get("model") or {}
    runtime = data.get("runtime") or {}
    harness = data.get("harness") or {}
    if not isinstance(model, Mapping):
        raise HarnessRegistryError("manifest.model must be a mapping")
    if not isinstance(runtime, Mapping):
        raise HarnessRegistryError("manifest.runtime must be a mapping")
    if not isinstance(harness, Mapping):
        raise HarnessRegistryError("manifest.harness must be a mapping")

    harness_id = str(data.get("harness_id") or "")
    status_raw = str(data.get("status") or harness.get("status") or "draft")
    try:
        status = ProfileStatus(status_raw)
    except ValueError as exc:
        raise HarnessRegistryError(f"unknown profile status {status_raw!r}") from exc

    budgets = data.get("budgets") or {}
    flags = data.get("flags") or harness.get("flags") or {}
    metadata = data.get("metadata") or {}
    if not isinstance(budgets, Mapping) or not isinstance(flags, Mapping):
        raise HarnessRegistryError("manifest.budgets/flags must be mappings")
    if not isinstance(metadata, Mapping):
        raise HarnessRegistryError("manifest.metadata must be a mapping")

    return HarnessProfile(
        harness_id=harness_id,
        model_id=str(model.get("model_id") or data.get("model_id") or ""),
        revision=str(model.get("revision") or data.get("revision") or ""),
        tokenizer_id=str(model.get("tokenizer_id") or model.get("model_id") or ""),
        adapter_id=model.get("adapter_id"),
        quantization=model.get("quantization"),
        backend=str(runtime.get("backend") or model.get("backend") or ""),
        status=status,
        harness_version=str(harness.get("version") or data.get("harness_version") or "0.1.0"),
        capability_library_version=str(
            harness.get("capability_library_version")
            or data.get("capability_library_version")
            or "0.1.0"
        ),
        state_schema_version=int(
            harness.get("state_schema_version") or data.get("state_schema_version") or 1
        ),
        max_context_tokens=_optional_int(
            runtime.get("max_context_tokens") or data.get("max_context_tokens")
        ),
        max_output_tokens=_optional_int(
            runtime.get("max_output_tokens") or data.get("max_output_tokens")
        ),
        timeout_seconds=_optional_int(
            runtime.get("timeout_seconds") or data.get("timeout_seconds")
        ),
        budgets=dict(budgets),
        flags=dict(flags),
        blocked_reason=str(data.get("blocked_reason") or harness.get("blocked_reason") or ""),
        manifest_sha256=canonical_manifest_hash(data),
        metadata=dict(metadata),
    )


def load_manifest_file(path: str | Path) -> HarnessProfile:
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
    elif path.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml
        except ImportError as exc:
            raise HarnessRegistryError(
                "YAML manifests require PyYAML; use JSON or install PyYAML"
            ) from exc
        data = yaml.safe_load(raw)
    else:
        raise HarnessRegistryError(f"unsupported manifest extension: {path.suffix}")
    if not isinstance(data, Mapping):
        raise HarnessRegistryError("manifest root must be a mapping")
    return profile_from_dict(data)


def load_manifests_dir(path: str | Path) -> list[HarnessProfile]:
    directory = Path(path)
    if not directory.exists():
        raise HarnessRegistryError(f"manifest directory does not exist: {directory}")
    profiles = []
    for item in sorted(directory.iterdir()):
        if item.suffix.lower() in {".json", ".yaml", ".yml"}:
            profiles.append(load_manifest_file(item))
    return profiles


def builtin_profiles() -> list[HarnessProfile]:
    """The five executable profiles required by the specification.

    Revisions, quantization and budgets are intentionally not invented. They
    remain blocked until measured on the target runtime; see blocked_reason.
    """

    common_flags = {
        "require_provenance": True,
        "require_human_approval": True,
        "allow_external_llm": False,
    }
    return [
        HarnessProfile(
            harness_id="qwen35_4b",
            model_id="Qwen/Qwen3.5-4B",
            revision="UNPINNED",
            tokenizer_id="Qwen/Qwen3.5-4B",
            adapter_id=None,
            quantization=None,
            backend="ollama",
            status=ProfileStatus.DRAFT,
            blocked_reason=(
                "model_revision_quantization_chat_template_and_measured_context_budget_not_pinned"
            ),
            flags=common_flags,
            metadata={"family": "qwen", "target": "compact_local", "ollama_tag": "qwen3.5:4b"},
        ),
        HarnessProfile(
            harness_id="vikhr7b_base",
            model_id="Vikhrmodels/Vikhr-7B-instruct_0.2",
            revision="UNPINNED",
            tokenizer_id="Vikhrmodels/Vikhr-7B-instruct_0.2",
            adapter_id=None,
            quantization="Q4_K_M",
            backend="ollama",
            status=ProfileStatus.DRAFT,
            blocked_reason="measured_but_not_promoted_to_runtime",
            max_context_tokens=2048,
            max_output_tokens=64,
            timeout_seconds=128,
            flags=common_flags,
            metadata={
                "family": "vikhr",
                "target": "russian_base",
                "ollama_tag": "vikhr-7b:latest",
                "tokenizer_path": _VIKHR_TOKENIZER_PATH,
                "measured": {
                    "context_tokens": 2048,
                    "output_cap": 64,
                    "quantization": "Q4_K_M",
                },
            },
        ),
        HarnessProfile(
            harness_id="vikhr7b_lora",
            model_id="Vikhrmodels/Vikhr-7B-instruct_0.2",
            revision="UNPINNED",
            tokenizer_id="Vikhrmodels/Vikhr-7B-instruct_0.2",
            adapter_id="UNRESOLVED_LORA_ADAPTER",
            quantization=None,
            backend="ollama",
            status=ProfileStatus.REQUIRES_ADAPTER,
            blocked_reason="lora_adapter_repo_and_revision_not_provided",
            flags=common_flags,
            metadata={
                "family": "vikhr",
                "target": "russian_lora",
                "requires_adapter": True,
                "must_not_share_identity_with": "vikhr7b_base",
            },
        ),
        HarnessProfile(
            harness_id="qwen3_14b",
            model_id="Qwen/Qwen3-14B",
            revision="UNPINNED",
            tokenizer_id="Qwen/Qwen3-14B",
            adapter_id=None,
            quantization=None,
            backend="ollama",
            status=ProfileStatus.DRAFT,
            blocked_reason=(
                "model_revision_quantization_chat_template_and_measured_context_budget_not_pinned"
            ),
            flags=common_flags,
            metadata={"family": "qwen", "target": "semantic"},
        ),
        HarnessProfile(
            harness_id="qwen38_27b",
            model_id="Qwen/Qwen3.8-27B",
            revision="UNPINNED",
            tokenizer_id="Qwen/Qwen3.8-27B",
            adapter_id=None,
            quantization=None,
            backend="server",
            status=ProfileStatus.SERVER_ONLY,
            blocked_reason=(
                "requires_server_gpu_or_measured_offload; "
                "not runnable on 8GB RAM / RTX 3050"
            ),
            flags=common_flags,
            metadata={"family": "qwen", "target": "server_research"},
        ),
    ]


def default_registry(*, freeze: bool = True) -> HarnessRegistry:
    registry = HarnessRegistry()
    registry.register_many(builtin_profiles())
    if freeze:
        registry.freeze()
    return registry


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise HarnessRegistryError(f"expected integer budget value, got {value!r}") from exc
