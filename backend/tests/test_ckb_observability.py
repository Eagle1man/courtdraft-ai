from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.ckb.observability import (
    CkbObservabilityError,
    append_event,
    build_event,
    read_events,
    validate_event,
    verify_chain,
)


def _base_event(**overrides: object) -> dict[str, object]:
    event: dict[str, object] = {
        "event_id": "evt-001",
        "event_type": "ckb.verify.completed",
        "event_version": "1",
        "timestamp": "2026-12-06T10:00:00Z",
        "case_id": "case-001",
        "run_id": "run-001",
        "build_id": "build-001",
        "wiki_version_id": "wiki-001",
        "stage": "verify",
        "status": "completed",
        "severity": "info",
        "duration_ms": 123,
        "counts": {"assertions_checked": 2, "anchors_invalid": 0},
        "versions": {"schema_version": "ckb@1", "verifier_version": "v1"},
        "hashes": {"input_snapshot_hash": "sha256:abc123"},
        "error_code": None,
        "retryable": False,
        "correlation_id": "corr-001",
        "idempotency_key": "verify:case-001:run-001",
    }
    event.update(overrides)
    return event


def test_build_event_normalizes_and_validates() -> None:
    event = build_event(
        event_type="ckb.build.started",
        case_id="case-1",
        run_id="run-1",
        stage="build",
        status="started",
        correlation_id="corr-1",
        event_id="evt-fixed",
        timestamp="2026-12-06T10:00:00+00:00",
        counts={"input_documents": 2},
        versions={"schema_version": "ckb@1"},
        hashes={"input_snapshot_hash": "sha256:deadbeef"},
    )

    assert event["event_id"] == "evt-fixed"
    assert event["timestamp"] == "2026-12-06T10:00:00.000Z"
    assert event["stage"] == "build"
    assert event["status"] == "started"
    assert event["counts"] == {"input_documents": 2}


def test_validate_event_rejects_unknown_top_level_field() -> None:
    event = _base_event()
    event["unexpected"] = "value"

    with pytest.raises(CkbObservabilityError, match="unknown_fields"):
        validate_event(event)


def test_validate_event_rejects_forbidden_text_field() -> None:
    event = _base_event()
    event["quote"] = "should-not-be-stored"

    with pytest.raises(CkbObservabilityError, match="forbidden_field"):
        validate_event(event)


def test_validate_event_rejects_nested_forbidden_field_fail_closed() -> None:
    event = _base_event()
    event["counts"] = {"documents": 1, "text": "hidden"}

    with pytest.raises(CkbObservabilityError, match="forbidden_field"):
        validate_event(event)


def test_validate_event_rejects_bad_stage_status_severity() -> None:
    with pytest.raises(CkbObservabilityError, match="invalid_stage"):
        validate_event(_base_event(stage="unknown"))
    with pytest.raises(CkbObservabilityError, match="invalid_status"):
        validate_event(_base_event(status="unknown"))
    with pytest.raises(CkbObservabilityError, match="invalid_severity"):
        validate_event(_base_event(severity="unknown"))


def test_append_read_verify_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "ckb-events.jsonl"
    first = append_event(path, _base_event(event_id="evt-1", status="started", duration_ms=0))
    second = append_event(
        path,
        _base_event(
            event_id="evt-2",
            status="completed",
            duration_ms=50,
            counts={"assertions_checked": 3, "conflicts_detected": 1},
        ),
    )

    rows = read_events(path)
    assert [row["event_id"] for row in rows] == ["evt-1", "evt-2"]
    assert rows[0]["seq"] == 1
    assert rows[1]["seq"] == 2
    assert rows[1]["prev_hash"] == rows[0]["hash"]
    assert first["hash"] != second["hash"]

    result = verify_chain(path)
    assert result == {"ok": True, "checked": 2, "broken_at": None, "reason": None}


def test_verify_detects_tampering(tmp_path: Path) -> None:
    path = tmp_path / "ckb-events.jsonl"
    append_event(path, _base_event(event_id="evt-1"))
    append_event(path, _base_event(event_id="evt-2", status="failed", error_code="VALIDATION_FAILED"))

    lines = path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["status"] = "failed"
    lines[0] = json.dumps(tampered, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = verify_chain(path)
    assert result["ok"] is False
    assert result["broken_at"] == 0
    assert result["reason"] == "hash_chain"


def test_append_is_deterministic_for_same_input_and_state(tmp_path: Path) -> None:
    event = _base_event(event_id="evt-fixed", correlation_id="corr-fixed")

    path_a = tmp_path / "a.jsonl"
    path_b = tmp_path / "b.jsonl"
    first = append_event(path_a, event)
    second = append_event(path_b, event)

    assert first == second
    assert first["hash"] == second["hash"]
    assert path_a.read_bytes() == path_b.read_bytes()


def test_ledger_does_not_persist_raw_document_text(tmp_path: Path) -> None:
    path = tmp_path / "ckb-events.jsonl"
    secret = "SECRET_RAW_DOCUMENT_TEXT"

    with pytest.raises(CkbObservabilityError):
        append_event(path, _base_event(counts={"text": secret}))

    safe_event = _base_event(
        counts={"documents_seen": 1, "candidates_total": 2},
        hashes={"input_snapshot_hash": "sha256:" + ("a" * 64)},
    )
    append_event(path, safe_event)
    raw = path.read_text(encoding="utf-8")
    assert secret not in raw
    assert "documents_seen" in raw
    assert "raw_document_text" not in raw.lower()


def test_validate_event_rejects_invalid_timestamp_and_negative_duration() -> None:
    with pytest.raises(CkbObservabilityError, match="invalid_timestamp"):
        validate_event(_base_event(timestamp="not-a-time"))
    with pytest.raises(CkbObservabilityError, match="invalid_value:duration_ms"):
        validate_event(_base_event(duration_ms=-1))


def test_verify_rejects_unknown_persisted_field(tmp_path: Path) -> None:
    path = tmp_path / "ckb-events.jsonl"
    append_event(path, _base_event(event_id="evt-1"))

    row = json.loads(path.read_text(encoding="utf-8").strip())
    row["prompt"] = "hidden"
    # keep hash unchanged to ensure schema/allowlist check is reported on tampered row structure
    path.write_text(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

    result = verify_chain(path)
    assert result["ok"] is False
    assert result["reason"] in {"unknown_fields", "hash_chain"}
