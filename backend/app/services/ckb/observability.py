"""Append-only JSONL ledger for CKB stage events.

Only allowlisted envelope fields are accepted. Unknown or forbidden fields
(text/quotes/PII-like payload keys) are rejected fail-closed.
No network, no config side effects; caller controls the path.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS = "0" * 64

ALLOWED_STAGES: frozenset[str] = frozenset(
    {"build", "extract", "verify", "consolidate", "publish", "query", "rollback"}
)
ALLOWED_STATUSES: frozenset[str] = frozenset(
    {"started", "completed", "failed", "partial", "skipped", "blocked", "rolled_back"}
)
ALLOWED_SEVERITIES: frozenset[str] = frozenset({"info", "warning", "error", "critical"})

# Top-level envelope allowlist. Hash-chain fields are added by append_event().
ALLOWED_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "event_id",
        "event_type",
        "event_version",
        "timestamp",
        "case_id",
        "run_id",
        "build_id",
        "wiki_version_id",
        "stage",
        "status",
        "severity",
        "duration_ms",
        "counts",
        "versions",
        "hashes",
        "error_code",
        "retryable",
        "correlation_id",
        "idempotency_key",
    }
)
CHAIN_KEYS: frozenset[str] = frozenset({"seq", "prev_hash", "hash"})
ALLOWED_PERSISTED_KEYS: frozenset[str] = ALLOWED_EVENT_KEYS | CHAIN_KEYS

# Forbidden payload keys (fail-closed). Checked recursively, case-insensitively.
FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "text",
        "quote",
        "quote_text",
        "anchor_text",
        "prompt",
        "content",
        "query",
        "question",
        "answer",
        "message",
        "raw",
        "snippet",
        "body",
        "document_text",
        "claim_text",
        "name",
        "full_name",
        "email",
        "phone",
        "address",
        "inn",
        "snils",
        "passport",
        "birth_date",
        "dob",
        "pii",
        "stacktrace",
        "traceback",
        "exception",
    }
)

_REQUIRED_STRING_KEYS: tuple[str, ...] = (
    "event_id",
    "event_type",
    "event_version",
    "timestamp",
    "case_id",
    "run_id",
    "stage",
    "status",
    "severity",
    "correlation_id",
)
_OPTIONAL_STRING_KEYS: tuple[str, ...] = (
    "build_id",
    "wiki_version_id",
    "error_code",
    "idempotency_key",
)
_OPTIONAL_DICT_KEYS: tuple[str, ...] = ("counts", "versions", "hashes")


class CkbObservabilityError(ValueError):
    """Raised when an event violates the CKB observability contract."""


def _canonical(record: dict[str, Any]) -> bytes:
    return json.dumps(
        record,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _is_safe_scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _check_forbidden_key(key: str) -> None:
    lowered = key.strip().lower()
    if lowered in FORBIDDEN_KEYS:
        raise CkbObservabilityError(f"forbidden_field:{key}")


def _validate_safe_value(value: Any, *, path: str) -> None:
    if _is_safe_scalar(value):
        if isinstance(value, str) and len(value) > 512:
            raise CkbObservabilityError(f"value_too_long:{path}")
        return
    if isinstance(value, dict):
        for nested_key, nested_value in value.items():
            if not isinstance(nested_key, str):
                raise CkbObservabilityError(f"non_string_key:{path}")
            _check_forbidden_key(nested_key)
            _validate_safe_value(nested_value, path=f"{path}.{nested_key}")
        return
    if isinstance(value, list):
        if len(value) > 200:
            raise CkbObservabilityError(f"list_too_long:{path}")
        for index, item in enumerate(value):
            _validate_safe_value(item, path=f"{path}[{index}]")
        return
    raise CkbObservabilityError(f"unsupported_type:{path}:{type(value).__name__}")


def _require_string(event: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = event.get(key)
    if not isinstance(value, str):
        raise CkbObservabilityError(f"invalid_type:{key}")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise CkbObservabilityError(f"missing_field:{key}")
    if len(cleaned) > 256:
        raise CkbObservabilityError(f"value_too_long:{key}")
    return cleaned


def _validate_optional_string(event: dict[str, Any], key: str) -> None:
    if key not in event or event[key] is None:
        return
    _require_string(event, key, allow_empty=False)


def _validate_optional_dict(event: dict[str, Any], key: str) -> None:
    if key not in event or event[key] is None:
        return
    value = event[key]
    if not isinstance(value, dict):
        raise CkbObservabilityError(f"invalid_type:{key}")
    _validate_safe_value(value, path=key)


def validate_event(event: dict[str, Any]) -> dict[str, Any]:
    """Validate and return a normalized CKB event envelope.

    Fail-closed: unknown keys, forbidden keys, bad types/values are rejected.
    """
    if not isinstance(event, dict):
        raise CkbObservabilityError("event_must_be_object")

    for key in event:
        _check_forbidden_key(key)

    unknown = set(event.keys()) - ALLOWED_EVENT_KEYS
    if unknown:
        raise CkbObservabilityError(f"unknown_fields:{','.join(sorted(unknown))}")

    normalized: dict[str, Any] = {}
    for key in _REQUIRED_STRING_KEYS:
        normalized[key] = _require_string(event, key)

    for key in _OPTIONAL_STRING_KEYS:
        _validate_optional_string(event, key)
        value = event.get(key)
        if isinstance(value, str):
            normalized[key] = value.strip()

    if normalized["stage"] not in ALLOWED_STAGES:
        raise CkbObservabilityError("invalid_stage")
    if normalized["status"] not in ALLOWED_STATUSES:
        raise CkbObservabilityError("invalid_status")
    if normalized["severity"] not in ALLOWED_SEVERITIES:
        raise CkbObservabilityError("invalid_severity")

    # Timestamp: strict ISO-8601 parse.
    ts_raw = normalized["timestamp"]
    try:
        parsed = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CkbObservabilityError("invalid_timestamp") from exc
    if parsed.tzinfo is None:
        raise CkbObservabilityError("invalid_timestamp_timezone")
    normalized["timestamp"] = parsed.astimezone(UTC).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )

    # duration_ms
    if "duration_ms" not in event or event["duration_ms"] is None:
        pass
    else:
        duration = event["duration_ms"]
        if isinstance(duration, bool) or not isinstance(duration, int):
            raise CkbObservabilityError("invalid_type:duration_ms")
        if duration < 0:
            raise CkbObservabilityError("invalid_value:duration_ms")
        normalized["duration_ms"] = duration

    # retryable
    if "retryable" not in event or event["retryable"] is None:
        pass
    else:
        retryable = event["retryable"]
        if not isinstance(retryable, bool):
            raise CkbObservabilityError("invalid_type:retryable")
        normalized["retryable"] = retryable

    for key in _OPTIONAL_DICT_KEYS:
        _validate_optional_dict(event, key)
        value = event.get(key)
        if isinstance(value, dict):
            normalized[key] = value

    # Ensure no forbidden keys slipped inside nested structures.
    _validate_safe_value(normalized, path="event")
    return normalized


def build_event(
    *,
    event_type: str,
    case_id: str,
    run_id: str,
    stage: str,
    status: str,
    severity: str = "info",
    correlation_id: str,
    event_version: str = "1",
    timestamp: str | None = None,
    event_id: str | None = None,
    build_id: str | None = None,
    wiki_version_id: str | None = None,
    duration_ms: int | None = None,
    counts: dict[str, Any] | None = None,
    versions: dict[str, Any] | None = None,
    hashes: dict[str, Any] | None = None,
    error_code: str | None = None,
    retryable: bool | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Build and validate a CKB observability event envelope."""
    ts = timestamp or datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    event: dict[str, Any] = {
        "event_id": event_id or uuid.uuid4().hex,
        "event_type": event_type,
        "event_version": event_version,
        "timestamp": ts,
        "case_id": case_id,
        "run_id": run_id,
        "stage": stage,
        "status": status,
        "severity": severity,
        "correlation_id": correlation_id,
    }
    optional: dict[str, Any] = {
        "build_id": build_id,
        "wiki_version_id": wiki_version_id,
        "duration_ms": duration_ms,
        "counts": counts,
        "versions": versions,
        "hashes": hashes,
        "error_code": error_code,
        "retryable": retryable,
        "idempotency_key": idempotency_key,
    }
    for key, value in optional.items():
        if value is not None:
            event[key] = value
    return validate_event(event)


def _last_chain_state(path: Path) -> tuple[int, str]:
    if not path.exists():
        return 0, GENESIS
    last: dict[str, Any] | None = None
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = json.loads(line)
    if last is None:
        return 0, GENESIS
    return int(last.get("seq", 0)), str(last.get("hash", GENESIS))


def append_event(path: Path, event: dict[str, Any]) -> dict[str, Any]:
    """Validate and append an event to the JSONL hash chain."""
    normalized = validate_event(event)
    path.parent.mkdir(parents=True, exist_ok=True)
    seq, previous = _last_chain_state(path)
    record = dict(normalized)
    record["seq"] = seq + 1
    record["prev_hash"] = previous
    record["hash"] = hashlib.sha256(_canonical(record)).hexdigest()

    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return record


def read_events(path: Path, *, limit: int = 200) -> list[dict[str, Any]]:
    """Read last N events from the ledger."""
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows[-limit:]


def verify_chain(path: Path) -> dict[str, Any]:
    """Verify hash-chain integrity for the ledger."""
    rows = read_events(path, limit=1000000)
    previous = GENESIS
    expected_seq = 1
    for index, row in enumerate(rows):
        unknown = set(row.keys()) - ALLOWED_PERSISTED_KEYS
        if unknown:
            return {
                "ok": False,
                "checked": index,
                "broken_at": index,
                "reason": "unknown_fields",
            }
        body = {key: value for key, value in row.items() if key != "hash"}
        calc = hashlib.sha256(_canonical(body)).hexdigest()
        if (
            row.get("prev_hash") != previous
            or row.get("hash") != calc
            or row.get("seq") != expected_seq
        ):
            return {"ok": False, "checked": index, "broken_at": index, "reason": "hash_chain"}
        try:
            validate_event({k: v for k, v in row.items() if k not in CHAIN_KEYS})
        except CkbObservabilityError:
            return {
                "ok": False,
                "checked": index,
                "broken_at": index,
                "reason": "schema",
            }
        previous = str(row["hash"])
        expected_seq += 1
    return {"ok": True, "checked": len(rows), "broken_at": None, "reason": None}
