"""Persistent case runtime state, kept outside the model context.

State updates are transactional from the caller's point of view: a patch either
produces a new immutable version or is rejected. An idempotency key makes a
retried capability call a no-op instead of appending duplicate facts.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from app.harnesses.contracts import utc_now

STATE_SCHEMA_VERSION = 1

_PATCHABLE_FIELDS = frozenset(
    {
        "document_manifest",
        "parties",
        "fact_atoms",
        "events",
        "money_ledger",
        "legal_citations",
        "evidence_index",
        "contradictions",
        "coverage_matrix",
        "unresolved_questions",
        "section_drafts",
        "audit_findings",
        "provenance_errors",
        "model_execution_trace",
        "capability_results",
    }
)
_DICT_FIELDS = frozenset({"section_drafts", "capability_results"})


class StateError(ValueError):
    pass


class StateConflictError(StateError):
    pass


@dataclass(slots=True)
class StateChange:
    version: int
    source: str
    idempotency_key: str
    changed_fields: list[str]
    applied_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "source": self.source,
            "idempotency_key": self.idempotency_key,
            "changed_fields": list(self.changed_fields),
            "applied_at": self.applied_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StateChange:
        return cls(
            version=int(data.get("version") or 0),
            source=str(data.get("source") or ""),
            idempotency_key=str(data.get("idempotency_key") or ""),
            changed_fields=list(data.get("changed_fields") or []),
            applied_at=datetime.fromisoformat(str(data.get("applied_at"))),
        )


@dataclass(slots=True)
class StateApplyResult:
    state: CaseRuntimeState
    applied: bool
    duplicate: bool
    version: int


@dataclass(slots=True)
class CaseRuntimeState:
    case_id: str
    state_version: int = 0
    schema_version: int = STATE_SCHEMA_VERSION
    document_manifest: list[dict[str, Any]] = field(default_factory=list)
    parties: list[dict[str, Any]] = field(default_factory=list)
    fact_atoms: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    money_ledger: list[dict[str, Any]] = field(default_factory=list)
    legal_citations: list[dict[str, Any]] = field(default_factory=list)
    evidence_index: list[dict[str, Any]] = field(default_factory=list)
    contradictions: list[dict[str, Any]] = field(default_factory=list)
    coverage_matrix: list[dict[str, Any]] = field(default_factory=list)
    unresolved_questions: list[dict[str, Any]] = field(default_factory=list)
    section_drafts: dict[str, str] = field(default_factory=dict)
    audit_findings: list[dict[str, Any]] = field(default_factory=list)
    provenance_errors: list[dict[str, Any]] = field(default_factory=list)
    model_execution_trace: list[dict[str, Any]] = field(default_factory=list)
    capability_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[StateChange] = field(default_factory=list)
    applied_keys: dict[str, int] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.case_id.strip():
            errors.append("case_id is required")
        if self.state_version < 0:
            errors.append("state_version must be >= 0")
        if self.schema_version != STATE_SCHEMA_VERSION:
            errors.append(f"unsupported state schema version {self.schema_version}")
        return errors

    def content_dict(self) -> dict[str, Any]:
        """State content without audit/idempotency metadata.

        Used for cache keys and for comparing two versions. History is not
        content: a replayed identical patch must not change the content hash.
        """

        return {
            "case_id": self.case_id,
            "state_version": self.state_version,
            "schema_version": self.schema_version,
            "document_manifest": _jsonable(self.document_manifest),
            "parties": _jsonable(self.parties),
            "fact_atoms": _jsonable(self.fact_atoms),
            "events": _jsonable(self.events),
            "money_ledger": _jsonable(self.money_ledger),
            "legal_citations": _jsonable(self.legal_citations),
            "evidence_index": _jsonable(self.evidence_index),
            "contradictions": _jsonable(self.contradictions),
            "coverage_matrix": _jsonable(self.coverage_matrix),
            "unresolved_questions": _jsonable(self.unresolved_questions),
            "section_drafts": _jsonable(self.section_drafts),
            "audit_findings": _jsonable(self.audit_findings),
            "provenance_errors": _jsonable(self.provenance_errors),
            "model_execution_trace": _jsonable(self.model_execution_trace),
            "capability_results": _jsonable(self.capability_results),
        }

    def state_hash(self) -> str:
        raw = json.dumps(
            self.content_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def apply_patch(
        self,
        patch: dict[str, Any],
        *,
        source: str,
        idempotency_key: str,
        applied_at: datetime | None = None,
        history_limit: int = 200,
    ) -> StateApplyResult:
        if not idempotency_key.strip():
            raise StateError("idempotency_key is required")
        if self.applied_keys.get(idempotency_key) is not None:
            return StateApplyResult(
                state=self,
                applied=False,
                duplicate=True,
                version=self.applied_keys[idempotency_key],
            )

        unknown = set(patch) - _PATCHABLE_FIELDS
        if unknown:
            raise StateError(f"patch contains non-state fields: {sorted(unknown)}")

        new_content = copy.deepcopy(self.content_dict())
        for key, value in patch.items():
            if key in _DICT_FIELDS:
                if not isinstance(value, dict):
                    raise StateError(f"state field {key} must be a mapping")
                merged = dict(new_content.get(key) or {})
                merged.update(copy.deepcopy(value))
                new_content[key] = merged
            else:
                if not isinstance(value, list):
                    raise StateError(f"state field {key} must be a list")
                new_content[key] = copy.deepcopy(value)

        now = applied_at or utc_now()
        new_version = self.state_version + 1
        new_content["state_version"] = new_version
        history = list(self.history)
        history.append(
            StateChange(
                version=new_version,
                source=source,
                idempotency_key=idempotency_key,
                changed_fields=sorted(patch),
                applied_at=now,
            )
        )
        if history_limit > 0:
            history = history[-history_limit:]

        new_state = CaseRuntimeState.from_content_dict(new_content)
        new_state.history = history
        new_state.applied_keys = dict(self.applied_keys)
        new_state.applied_keys[idempotency_key] = new_version
        new_state.created_at = self.created_at
        new_state.updated_at = now
        return StateApplyResult(state=new_state, applied=True, duplicate=False, version=new_version)

    def append_trace(
        self,
        entry: dict[str, Any],
        *,
        source: str,
        idempotency_key: str,
    ) -> StateApplyResult:
        trace = list(self.model_execution_trace)
        trace.append(copy.deepcopy(entry))
        return self.apply_patch(
            {"model_execution_trace": trace},
            source=source,
            idempotency_key=idempotency_key,
        )

    def to_dict(self, *, include_history: bool = True) -> dict[str, Any]:
        data = self.content_dict()
        data["created_at"] = self.created_at.isoformat()
        data["updated_at"] = self.updated_at.isoformat()
        if include_history:
            data["history"] = [change.to_dict() for change in self.history]
            data["applied_keys"] = dict(self.applied_keys)
        return data

    @classmethod
    def from_content_dict(cls, data: dict[str, Any]) -> CaseRuntimeState:
        return cls(
            case_id=str(data.get("case_id") or ""),
            state_version=int(data.get("state_version") or 0),
            schema_version=int(data.get("schema_version") or STATE_SCHEMA_VERSION),
            document_manifest=list(data.get("document_manifest") or []),
            parties=list(data.get("parties") or []),
            fact_atoms=list(data.get("fact_atoms") or []),
            events=list(data.get("events") or []),
            money_ledger=list(data.get("money_ledger") or []),
            legal_citations=list(data.get("legal_citations") or []),
            evidence_index=list(data.get("evidence_index") or []),
            contradictions=list(data.get("contradictions") or []),
            coverage_matrix=list(data.get("coverage_matrix") or []),
            unresolved_questions=list(data.get("unresolved_questions") or []),
            section_drafts=dict(data.get("section_drafts") or {}),
            audit_findings=list(data.get("audit_findings") or []),
            provenance_errors=list(data.get("provenance_errors") or []),
            model_execution_trace=list(data.get("model_execution_trace") or []),
            capability_results=dict(data.get("capability_results") or {}),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CaseRuntimeState:
        state = cls.from_content_dict(data)
        state.created_at = _parse_dt(data.get("created_at")) or state.created_at
        state.updated_at = _parse_dt(data.get("updated_at")) or state.updated_at
        state.history = [
            StateChange.from_dict(item)
            for item in (data.get("history") or [])
            if isinstance(item, dict)
        ]
        state.applied_keys = {
            str(k): int(v) for k, v in (data.get("applied_keys") or {}).items()
        }
        return state


class StateStore(Protocol):
    def load(self, case_id: str) -> CaseRuntimeState | None: ...

    def save(
        self, state: CaseRuntimeState, *, expected_version: int | None = None
    ) -> None: ...

    def load_version(self, case_id: str, version: int) -> CaseRuntimeState | None: ...


class InMemoryStateStore:
    def __init__(self) -> None:
        self._latest: dict[str, CaseRuntimeState] = {}
        self._versions: dict[tuple[str, int], CaseRuntimeState] = {}

    def load(self, case_id: str) -> CaseRuntimeState | None:
        return self._latest.get(case_id)

    def save(
        self, state: CaseRuntimeState, *, expected_version: int | None = None
    ) -> None:
        current = self._latest.get(state.case_id)
        actual = current.state_version if current is not None else 0
        if expected_version is not None and actual != expected_version:
            raise StateConflictError(
                f"state {state.case_id!r} expected version {expected_version}, got {actual}"
            )
        if current is not None and state.state_version < current.state_version:
            raise StateConflictError("refusing to overwrite a newer state version")
        self._latest[state.case_id] = copy.deepcopy(state)
        self._versions[(state.case_id, state.state_version)] = copy.deepcopy(state)

    def load_version(self, case_id: str, version: int) -> CaseRuntimeState | None:
        return self._versions.get((case_id, version))


class JsonFileStateStore:
    """Small file-backed store for offline runs and tests.

    Production can implement the same StateStore protocol over SQLite/
    PostgreSQL without changing capability code.
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _case_dir(self, case_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", case_id).strip("._") or "case"
        digest = hashlib.sha256(case_id.encode("utf-8")).hexdigest()[:12]
        return self.root / f"{safe}-{digest}"

    def _latest_path(self, case_id: str) -> Path:
        return self._case_dir(case_id) / "latest.json"

    def _version_path(self, case_id: str, version: int) -> Path:
        return self._case_dir(case_id) / f"v{version:08d}.json"

    def load(self, case_id: str) -> CaseRuntimeState | None:
        path = self._latest_path(case_id)
        if not path.exists():
            return None
        return CaseRuntimeState.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(
        self, state: CaseRuntimeState, *, expected_version: int | None = None
    ) -> None:
        current = self.load(state.case_id)
        actual = current.state_version if current is not None else 0
        if expected_version is not None and actual != expected_version:
            raise StateConflictError(
                f"state {state.case_id!r} expected version {expected_version}, got {actual}"
            )
        if current is not None and state.state_version < current.state_version:
            raise StateConflictError("refusing to overwrite a newer state version")
        self._case_dir(state.case_id).mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            state.to_dict(), ensure_ascii=False, sort_keys=True, indent=2
        )
        version_path = self._version_path(state.case_id, state.state_version)
        _atomic_write(version_path, payload)
        _atomic_write(self._latest_path(state.case_id), payload)

    def load_version(self, case_id: str, version: int) -> CaseRuntimeState | None:
        path = self._version_path(case_id, version)
        if not path.exists():
            return None
        return CaseRuntimeState.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _atomic_write(path: Path, payload: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(path)


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value
