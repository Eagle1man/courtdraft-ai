"""Durable persistence for harness runs: SQLite state, audit log, review queue, evidence cards.

Implements the `StateStore` protocol (load/save/load_version) on SQLite and adds
append-only audit, a human review queue, and evidence cards.

Postgres: the same interface can be backed by Postgres; this module ships SQLite
(the default local runtime) and refuses an unknown URL rather than pretending.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.harnesses.state import (
    CaseRuntimeState,
    StateConflictError,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS case_state (
    case_id TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS case_state_versions (
    case_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (case_id, version)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    case_id TEXT,
    stage TEXT,
    status TEXT,
    payload_json TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    case_id TEXT,
    reason TEXT,
    gates_json TEXT,
    severity TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolution TEXT,
    resolved_by TEXT
);
CREATE TABLE IF NOT EXISTS evidence_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    case_id TEXT,
    kind TEXT,
    ref TEXT,
    status TEXT,
    text TEXT,
    details_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_log(case_id);
CREATE INDEX IF NOT EXISTS idx_review_status ON review_queue(status);
CREATE INDEX IF NOT EXISTS idx_cards_run ON evidence_cards(run_id);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(slots=True)
class ReviewItem:
    id: int
    run_id: str
    case_id: str
    reason: str
    gates: dict[str, Any]
    severity: str
    status: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "case_id": self.case_id,
            "reason": self.reason,
            "gates": self.gates,
            "severity": self.severity,
            "status": self.status,
            "created_at": self.created_at,
        }


@dataclass(slots=True)
class EvidenceCard:
    kind: str
    ref: str
    status: str
    text: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "ref": self.ref,
            "status": self.status,
            "text": self.text,
            "details": dict(self.details),
        }


class DurableStore:
    """SQLite-backed StateStore + audit + review queue + evidence cards."""

    def __init__(self, db_path: str | Path) -> None:
        p = str(db_path)
        if p.startswith(("postgresql://", "postgres://")):
            # Модуль хранит состояние только в SQLite (файл): DSN PostgreSQL
            # отклоняем явно, чтобы не создавать файл с именем URL и не
            # имитировать поддержку другого хранилища.
            raise ValueError(
                "DurableStore работает только с файлом SQLite; DSN PostgreSQL не поддерживается. "
                "Передайте путь к файлу или используйте отдельный адаптер."
            )
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # --- StateStore protocol ---
    def load(self, case_id: str) -> CaseRuntimeState | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT state_json FROM case_state WHERE case_id=?", (case_id,)
            ).fetchone()
        if row is None:
            return None
        return CaseRuntimeState.from_dict(json.loads(row["state_json"]))

    def save(self, state: CaseRuntimeState, *, expected_version: int | None = None) -> None:
        current = self.load(state.case_id)
        actual = current.state_version if current is not None else 0
        if expected_version is not None and actual != expected_version:
            raise StateConflictError(
                f"state {state.case_id!r} expected version {expected_version}, got {actual}"
            )
        if current is not None and state.state_version < current.state_version:
            raise StateConflictError("refusing to overwrite a newer state version")
        payload = json.dumps(state.to_dict(), ensure_ascii=False, sort_keys=True)
        now = _now()
        with self._db() as conn:
            conn.execute(
                "INSERT INTO case_state(case_id, version, state_json, updated_at) "
                "VALUES(?,?,?,?) ON CONFLICT(case_id) DO UPDATE SET "
                "version=excluded.version, state_json=excluded.state_json, "
                "updated_at=excluded.updated_at",
                (state.case_id, state.state_version, payload, now),
            )
            conn.execute(
                "INSERT OR REPLACE INTO case_state_versions"
                "(case_id, version, state_json, created_at) VALUES(?,?,?,?)",
                (state.case_id, state.state_version, payload, now),
            )

    def load_version(self, case_id: str, version: int) -> CaseRuntimeState | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT state_json FROM case_state_versions WHERE case_id=? AND version=?",
                (case_id, version),
            ).fetchone()
        if row is None:
            return None
        return CaseRuntimeState.from_dict(json.loads(row["state_json"]))

    # --- Audit log ---
    def append_audit(
        self,
        *,
        run_id: str,
        case_id: str,
        stage: str,
        status: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO audit_log(run_id, case_id, stage, status, payload_json, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    run_id,
                    case_id,
                    stage,
                    status,
                    json.dumps(payload or {}, ensure_ascii=False),
                    _now(),
                ),
            )
            row_id = cur.lastrowid
            if row_id is None:
                raise RuntimeError("SQLite did not return an inserted row id")
            return int(row_id)

    def list_audit(
        self, *, case_id: str | None = None, run_id: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        q = "SELECT * FROM audit_log WHERE 1=1"
        params: list[Any] = []
        if case_id:
            q += " AND case_id=?"
            params.append(case_id)
        if run_id:
            q += " AND run_id=?"
            params.append(run_id)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._db() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) | {"payload": json.loads(r["payload_json"] or "{}")} for r in rows]

    # --- Review queue ---
    def enqueue_review(
        self,
        *,
        run_id: str,
        case_id: str,
        reason: str,
        gates: dict[str, Any] | None = None,
        severity: str = "needs_review",
    ) -> int:
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO review_queue(run_id, case_id, reason, gates_json, severity, "
                "status, created_at) VALUES(?,?,?,?,?, 'open', ?)",
                (
                    run_id,
                    case_id,
                    reason,
                    json.dumps(gates or {}, ensure_ascii=False),
                    severity,
                    _now(),
                ),
            )
            row_id = cur.lastrowid
            if row_id is None:
                raise RuntimeError("SQLite did not return an inserted row id")
            return int(row_id)

    def list_review(self, *, status: str = "open", limit: int = 100) -> list[ReviewItem]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM review_queue WHERE status=? ORDER BY id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        return [
            ReviewItem(
                id=int(r["id"]),
                run_id=r["run_id"] or "",
                case_id=r["case_id"] or "",
                reason=r["reason"] or "",
                gates=json.loads(r["gates_json"] or "{}"),
                severity=r["severity"] or "",
                status=r["status"] or "",
                created_at=r["created_at"] or "",
            )
            for r in rows
        ]

    def resolve_review(
        self, review_id: int, *, resolution: str, resolved_by: str = "human"
    ) -> bool:
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE review_queue SET status='resolved', resolution=?, resolved_at=?, "
                "resolved_by=? WHERE id=? AND status='open'",
                (resolution, _now(), resolved_by, review_id),
            )
            return cur.rowcount > 0

    # --- Evidence cards ---
    def save_evidence_cards(self, *, run_id: str, case_id: str, cards: list[dict[str, Any]]) -> int:
        now = _now()
        with self._db() as conn:
            for c in cards:
                conn.execute(
                    "INSERT INTO evidence_cards(run_id, case_id, kind, ref, status, text, "
                    "details_json, created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        run_id,
                        case_id,
                        c.get("kind", ""),
                        c.get("ref", ""),
                        c.get("status", ""),
                        str(c.get("text", ""))[:4000],
                        json.dumps(c.get("details", {}), ensure_ascii=False),
                        now,
                    ),
                )
        return len(cards)

    def list_evidence_cards(
        self, *, run_id: str | None = None, case_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        q = "SELECT * FROM evidence_cards WHERE 1=1"
        params: list[Any] = []
        if run_id:
            q += " AND run_id=?"
            params.append(run_id)
        if case_id:
            q += " AND case_id=?"
            params.append(case_id)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._db() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) | {"details": json.loads(r["details_json"] or "{}")} for r in rows]


def build_evidence_cards(result: Any) -> list[dict[str, Any]]:
    """Build review cards from a HarnessPipelineResult (claims, gates, practice)."""
    cards: list[dict[str, Any]] = []
    stages = getattr(result, "stages", {}) or {}
    support = stages.get("support_check") or {}
    for i, c in enumerate(support.get("claims") or []):
        cards.append(
            {
                "kind": "claim",
                "ref": f"claim:{i}",
                "status": c.get("status", ""),
                "text": c.get("claim", ""),
                "details": {
                    "score": c.get("score"),
                    "method": c.get("method"),
                    "reasons": c.get("reasons"),
                    "details": c.get("details"),
                },
            }
        )
    for g in getattr(result, "gates", []) or []:
        if g.outcome in {"warn", "fail"}:
            cards.append(
                {
                    "kind": "gate",
                    "ref": g.gate_id,
                    "status": g.outcome,
                    "text": g.reason,
                    "details": g.details,
                }
            )
    for i, p in enumerate(stages.get("court_practice") or []):
        cards.append(
            {
                "kind": "practice",
                "ref": p.get("doc_id") or f"practice:{i}",
                "status": "context",
                "text": p.get("passage", ""),
                "details": {
                    "doc_type": p.get("doc_type"),
                    "title": p.get("title"),
                    "sha256": p.get("sha256"),
                    "score": p.get("score"),
                },
            }
        )
    return cards


def persist_pipeline_result(
    store: DurableStore, result: Any, *, case_id: str, run_id: str | None = None
) -> dict[str, Any]:
    """Persist audit entries, review item (if not pass), and evidence cards."""
    run_id = run_id or uuid.uuid4().hex[:16]
    store.append_audit(
        run_id=run_id,
        case_id=case_id,
        stage="pipeline",
        status=str(result.status),
        payload=result.summary,
    )
    for stage_name, stage_value in (result.stages or {}).items():
        if isinstance(stage_value, dict) and "error" in stage_value:
            store.append_audit(
                run_id=run_id,
                case_id=case_id,
                stage=stage_name,
                status="error",
                payload=stage_value,
            )
    review_id = None
    if str(result.status) != "pass":
        reason = "failed_gates" if str(result.status) == "fail" else "needs_review"
        review_id = store.enqueue_review(
            run_id=run_id,
            case_id=case_id,
            reason=reason,
            gates=result.summary,
            severity=str(result.status),
        )
    cards = build_evidence_cards(result)
    if cards:
        store.save_evidence_cards(run_id=run_id, case_id=case_id, cards=cards)
    return {
        "run_id": run_id,
        "case_id": case_id,
        "review_id": review_id,
        "cards": len(cards),
        "status": str(result.status),
    }
