"""Immutable prompt registry with versions and deterministic hashes.

Prompts are JSON files under `backend/app/harnesses/prompts/`. Each has a stable
`prompt_id`, an integer `version`, a `template`, declared `variables`, and metadata.
The `sha256` is computed over the canonical prompt payload (excluding the hash),
so a run manifest can pin exactly which prompt text was used.

Backward compatibility: `get(id)` returns the highest version; `get(id, version)`
returns the exact one. Missing/unknown ids fail loudly.
"""

from __future__ import annotations

import builtins
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


class PromptError(ValueError):
    pass


class PromptNotFoundError(PromptError):
    pass


class PromptRenderError(PromptError):
    pass


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PromptSpec:
    prompt_id: str
    version: int
    template: str
    description: str = ""
    variables: tuple[str, ...] = ()
    schema_ref: str | None = None
    tags: tuple[str, ...] = ()
    created_at: str = ""
    sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_id": self.prompt_id,
            "version": self.version,
            "description": self.description,
            "variables": list(self.variables),
            "schema_ref": self.schema_ref,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "sha256": self.sha256,
        }


@dataclass(slots=True)
class RenderedPrompt:
    text: str
    prompt_id: str
    version: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_id": self.prompt_id,
            "version": self.version,
            "sha256": self.sha256,
            "text": self.text,
        }


class PromptRegistry:
    def __init__(self, prompt_dir: str | Path = PROMPT_DIR) -> None:
        self._dir = Path(prompt_dir)
        self._specs: dict[tuple[str, int], PromptSpec] = {}
        self._latest: dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        if not self._dir.exists():
            return
        for path in sorted(self._dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise PromptError(f"invalid prompt file {path.name}: {exc}") from exc
            spec = self._spec_from_dict(data)
            self._specs[(spec.prompt_id, spec.version)] = spec
            self._latest[spec.prompt_id] = max(self._latest.get(spec.prompt_id, 0), spec.version)

    def _spec_from_dict(self, data: dict[str, Any]) -> PromptSpec:
        pid = str(data.get("prompt_id") or "").strip()
        version = int(data.get("version") or 0)
        template = str(data.get("template") or "")
        if not pid or version <= 0 or not template.strip():
            raise PromptError("prompt requires prompt_id, version > 0 and non-empty template")
        variables = tuple(str(v) for v in (data.get("variables") or []))
        payload = {
            "prompt_id": pid,
            "version": version,
            "template": template,
            "variables": list(variables),
            "schema_ref": data.get("schema_ref"),
        }
        return PromptSpec(
            prompt_id=pid,
            version=version,
            template=template,
            description=str(data.get("description") or ""),
            variables=variables,
            schema_ref=(str(data["schema_ref"]) if data.get("schema_ref") else None),
            tags=tuple(str(t) for t in (data.get("tags") or [])),
            created_at=str(data.get("created_at") or ""),
            sha256=_canonical_hash(payload),
        )

    def get(self, prompt_id: str, version: int | None = None) -> PromptSpec:
        v = version if version is not None else self._latest.get(prompt_id)
        if v is None:
            raise PromptNotFoundError(f"prompt {prompt_id!r} not found")
        spec = self._specs.get((prompt_id, int(v)))
        if spec is None:
            raise PromptNotFoundError(f"prompt {prompt_id!r} version {v} not found")
        return spec

    def list(self) -> builtins.list[PromptSpec]:
        return [self._specs[k] for k in sorted(self._specs)]

    def versions(self, prompt_id: str) -> builtins.list[int]:
        return sorted(v for (pid, v) in self._specs if pid == prompt_id)

    def render(
        self,
        prompt_id: str,
        variables: dict[str, Any] | None = None,
        version: int | None = None,
    ) -> RenderedPrompt:
        spec = self.get(prompt_id, version)
        values = dict(variables or {})
        missing = [v for v in spec.variables if v not in values]
        if missing:
            raise PromptRenderError(f"prompt {prompt_id!r} missing variables: {missing}")
        try:
            text = spec.template.format(**values)
        except KeyError as exc:
            raise PromptRenderError(
                f"prompt {prompt_id!r} template references unknown variable {exc}"
            ) from exc
        return RenderedPrompt(
            text=text,
            prompt_id=spec.prompt_id,
            version=spec.version,
            sha256=spec.sha256,
        )


_REGISTRY: PromptRegistry | None = None


def default_registry() -> PromptRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = PromptRegistry()
    return _REGISTRY
