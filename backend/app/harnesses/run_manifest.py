"""Run manifests: reproducible record of prompts, model identities, settings, inputs, outputs.

A manifest is written as `runs/<run_id>.json` plus an append-only `index.jsonl`.
It contains only non-secret metadata: prompt ids/versions/hashes, model identity,
relevant settings flags, input hashes, output summary and environment versions.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import platform
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
HARNESS_VERSION = "0.1.0"

logger = logging.getLogger(__name__)

_SETTING_KEYS = (
    "legal_verification_enabled",
    "legal_nli_enabled",
    "allow_cloud_llm",
    "model_routing_enabled",
    "model_harness_enabled",
    "llm_provider",
    "rag_enabled",
    "rag_laws_enabled",
)


def _sha256_text(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_commit() -> str:
    git = shutil.which("git")
    if git is None:
        logger.debug("Git не найден; commit в манифесте будет пустым")
        return ""
    try:
        # git разрешён через системный PATH, а аргументы фиксированы и не содержат ввод дела.
        out = subprocess.run(  # noqa: S603
            [git, "rev-parse", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def _package_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    try:
        from importlib.metadata import PackageNotFoundError, version

        for name in (
            "transformers",
            "torch",
            "peft",
            "sentence-transformers",
            "jsonschema",
            "httpx",
        ):
            with contextlib.suppress(PackageNotFoundError):
                versions[name] = version(name)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Не удалось собрать версии пакетов для манифеста: %s", type(exc).__name__)
    return versions


def _settings_snapshot(settings: Any) -> dict[str, Any]:
    if settings is None:
        return {}
    out: dict[str, Any] = {}
    for key in _SETTING_KEYS:
        value = getattr(settings, key, None)
        if value is not None:
            out[key] = str(value) if not isinstance(value, (bool, int, float)) else value
    return out


def _capability_versions() -> dict[str, str]:
    try:
        from app.harnesses.capabilities import ALL_CAPABILITIES

        return {cap.capability_id: cap.version for cap in ALL_CAPABILITIES}
    except Exception:  # noqa: BLE001
        return {}


@dataclass(slots=True)
class RunManifest:
    run_id: str
    kind: str
    created_at: str
    case_id: str = ""
    harness_version: str = HARNESS_VERSION
    capability_versions: dict[str, str] = field(default_factory=dict)
    prompts: list[dict[str, Any]] = field(default_factory=list)
    models: list[dict[str, Any]] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    environment: dict[str, Any] = field(default_factory=dict)
    manifest_sha256: str = ""

    def content_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "kind": self.kind,
            "created_at": self.created_at,
            "case_id": self.case_id,
            "harness_version": self.harness_version,
            "capability_versions": dict(self.capability_versions),
            "prompts": list(self.prompts),
            "models": list(self.models),
            "settings": dict(self.settings),
            "inputs": dict(self.inputs),
            "outputs": dict(self.outputs),
            "environment": dict(self.environment),
        }

    def compute_hash(self) -> str:
        raw = json.dumps(
            self.content_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        data = self.content_dict()
        data["manifest_sha256"] = self.manifest_sha256 or self.compute_hash()
        return data


def build_manifest(
    *,
    kind: str,
    run_id: str | None = None,
    case_id: str = "",
    prompts: list[dict[str, Any]] | None = None,
    models: list[dict[str, Any]] | None = None,
    settings: Any = None,
    inputs: dict[str, Any] | None = None,
    outputs: dict[str, Any] | None = None,
) -> RunManifest:
    man = RunManifest(
        run_id=run_id or uuid.uuid4().hex[:16],
        kind=kind,
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        case_id=case_id,
        harness_version=HARNESS_VERSION,
        capability_versions=_capability_versions(),
        prompts=list(prompts or []),
        models=list(models or []),
        settings=_settings_snapshot(settings),
        inputs=dict(inputs or {}),
        outputs=dict(outputs or {}),
        environment={
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "git_commit": _git_commit(),
            "packages": _package_versions(),
        },
    )
    man.manifest_sha256 = man.compute_hash()
    return man


def write_manifest(manifest: RunManifest, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    runs = out / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"{manifest.run_id}.json"
    path.write_text(json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    index = out / "index.jsonl"
    line = {
        "run_id": manifest.run_id,
        "kind": manifest.kind,
        "case_id": manifest.case_id,
        "created_at": manifest.created_at,
        "manifest_sha256": manifest.manifest_sha256,
        "path": str(path),
    }
    with index.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    return path


def prompt_ref(prompt_id: str, version: int | None = None, registry: Any = None) -> dict[str, Any]:
    """Return a manifest prompt reference (id/version/hash) from the registry."""
    from app.harnesses.prompt_registry import default_registry

    reg = registry or default_registry()
    spec = reg.get(prompt_id, version)
    return {"prompt_id": spec.prompt_id, "version": spec.version, "sha256": spec.sha256}
