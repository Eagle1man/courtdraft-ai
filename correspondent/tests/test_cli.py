"""CLI/runner протокола обмена v1: подпись, сроки, квитанции, идемпотентность."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import cli
import exchange
from exchange import ENV_KEY, SignatureError
from manifest import build_manifest, build_result, make_stats
from models import KnowledgeBundle, Manifest, Receipt, ResultItem, TaskV2
from tests.helpers import make_task

KEY = b"k" * 32
NOW = datetime.now(UTC).replace(microsecond=0)
PACKAGE_ID = "pkg_week_2026-W50"


def _new_task(*, expired: bool = False, task_id: str | None = None) -> TaskV2:
    if expired:
        return make_task(
            task_id=task_id,
            created_at=NOW - timedelta(days=8),
            expires_at=NOW - timedelta(days=1),
        )
    return make_task(
        task_id=task_id,
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
    )


def _write_json(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _task_file(tmp_path: Path, task: TaskV2) -> Path:
    return _write_json(tmp_path / "task-input.json", exchange.canonical_json(task))


def _manifest(task_id: str, *, package_id: str = PACKAGE_ID) -> Manifest:
    return build_manifest(
        package_id=package_id,
        generated_at=NOW,
        results=[build_result(task_id=task_id)],
        stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
    )


def _manifest_file(tmp_path: Path, manifest: Manifest) -> Path:
    return _write_json(tmp_path / "manifest-input.json", exchange.canonical_json(manifest))


def _bundle_file(tmp_path: Path, bundle: KnowledgeBundle) -> Path:
    return _write_json(tmp_path / "bundle-input.json", exchange.canonical_json(bundle))


def _set_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_KEY, KEY.hex())


def test_send_task_signs_and_stores_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    _set_key(monkeypatch)

    code = cli.main(
        ["send-task", "--exchange", str(folder), "--task", str(_task_file(tmp_path, task))]
    )

    assert code == 0
    stored = folder / "tasks" / f"{task.task_id}.json"
    assert stored.is_file()
    assert stored.with_name(stored.name + ".sig").is_file()
    assert exchange.read_task(stored, KEY) == task
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "sent"
    assert payload["task_id"] == task.task_id


def test_send_task_rejects_duplicate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "exchange"
    task_path = _task_file(tmp_path, _new_task())
    _set_key(monkeypatch)

    assert cli.main(["send-task", "--exchange", str(folder), "--task", str(task_path)]) == 0
    code = cli.main(["send-task", "--exchange", str(folder), "--task", str(task_path)])

    assert code == 2
    assert "уже выгружено" in capsys.readouterr().err


def test_receive_task_writes_out_and_marks_accepted(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)
    out = tmp_path / "received.json"

    payload = cli.receive_task(folder, KEY, out, now=NOW)

    assert payload["status"] == "received"
    assert TaskV2.model_validate_json(out.read_bytes()) == task  # копия канонического JSON
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "accepted"
    assert receipt.protocol == "correspondent/1"


def test_receive_task_does_not_return_task_twice(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)

    first = cli.receive_task(folder, KEY, tmp_path / "first.json", now=NOW)
    second = cli.receive_task(folder, KEY, tmp_path / "second.json", now=NOW)

    assert first["status"] == "received"
    assert second["status"] == "empty"
    assert not (tmp_path / "second.json").exists()


def test_receive_task_rejects_tampered_signature(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    path = exchange.write_task(folder, task, KEY)
    path.write_bytes(path.read_bytes().replace(b"NORM_PRACTICE", b"norm_practice"))

    with pytest.raises(SignatureError):
        cli.receive_task(folder, KEY, tmp_path / "out.json", now=NOW)


def test_receive_task_marks_expired_and_returns_empty(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task(expired=True)
    exchange.write_task(folder, task, KEY)
    out = tmp_path / "out.json"

    payload = cli.receive_task(folder, KEY, out, now=NOW)

    assert payload["status"] == "empty"
    assert payload["expired"] == [task.task_id]
    assert not out.exists()
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "expired"


def test_publish_result_writes_signed_manifest_and_receipt(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    task_path = exchange.write_task(folder, task, KEY)
    manifest = _manifest(task.task_id)

    payload = cli.publish_result(
        folder,
        task_path,
        _manifest_file(tmp_path, manifest),
        KEY,
        now=NOW,
    )

    assert payload["status"] == "done"
    stored = folder / "results" / f"{task.task_id}.result.json"
    assert stored.is_file()
    assert stored.with_name(stored.name + ".sig").is_file()
    assert exchange.read_manifest(stored, KEY) == manifest
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "done"


def test_publish_result_writes_bundle_and_sets_content_ref(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    task_path = exchange.write_task(folder, task, KEY)
    manifest = _manifest(task.task_id)
    bundle = KnowledgeBundle(package_id=PACKAGE_ID, generated_at=NOW)

    payload = cli.publish_result(
        folder,
        task_path,
        _manifest_file(tmp_path, manifest),
        KEY,
        bundle_path=_bundle_file(tmp_path, bundle),
        now=NOW,
    )

    assert payload["status"] == "done"
    stored = exchange.read_manifest(folder / "results" / f"{task.task_id}.result.json", KEY)
    assert stored.content_ref == f"{task.task_id}.knowledge.json"
    bundle_path = folder / "results" / f"{task.task_id}.knowledge.json"
    assert bundle_path.with_name(bundle_path.name + ".sig").is_file()
    assert exchange.read_bundle(bundle_path, KEY) == bundle


def test_publish_result_is_idempotent(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    task_path = exchange.write_task(folder, task, KEY)
    manifest_path = _manifest_file(tmp_path, _manifest(task.task_id))
    first = cli.publish_result(folder, task_path, manifest_path, KEY, now=NOW)
    before = {
        path.name: path.read_bytes() for path in exchange.list_results(folder)
    }

    second = cli.publish_result(folder, task_path, manifest_path, KEY, now=NOW)

    assert first["status"] == "done"
    assert second["status"] == "already_done"
    assert {path.name: path.read_bytes() for path in exchange.list_results(folder)} == before


def test_publish_result_accepts_received_copy_without_signature(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)
    out = tmp_path / "received.json"
    cli.receive_task(folder, KEY, out, now=NOW)

    payload = cli.publish_result(
        folder,
        out,
        _manifest_file(tmp_path, _manifest(task.task_id)),
        KEY,
        now=NOW,
    )

    assert payload["status"] == "done"
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "done"


def test_publish_result_rejects_manifest_without_task(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    task_path = exchange.write_task(folder, task, KEY)
    other = _manifest("nt_aaaaaaaa_20261210")

    with pytest.raises(cli.CliError, match="нет результата"):
        cli.publish_result(folder, task_path, _manifest_file(tmp_path, other), KEY, now=NOW)


def test_publish_result_rejects_expired_task(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task(expired=True)
    task_path = exchange.write_task(folder, task, KEY)

    with pytest.raises(cli.CliError, match="истёк"):
        cli.publish_result(
            folder,
            task_path,
            _manifest_file(tmp_path, _manifest(task.task_id)),
            KEY,
            now=NOW,
        )

    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "expired"


def test_run_once_with_stub_handler_publishes_misses(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)

    payload = cli.run_once(folder, KEY, now=NOW)

    assert payload["done"] == [task.task_id]
    assert payload["failed"] == []
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "done"
    manifest = exchange.read_manifest(
        folder / "results" / f"{task.task_id}.result.json", KEY
    )
    result = manifest.results[0]
    assert result.task_id == task.task_id
    assert result.misses[0].reason.startswith("обработчик контура Б не подключён")


def test_run_once_uses_handler_interface(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)

    def handler(received: TaskV2) -> ResultItem:
        # К моменту вызова задания квитанция уже running, а не accepted.
        receipt = exchange.read_receipt(folder, received.task_id)
        assert receipt is not None
        assert receipt.state == "running"
        return build_result(task_id=received.task_id)

    payload = cli.run_once(folder, KEY, handler, now=NOW)

    assert payload["done"] == [task.task_id]
    manifest = exchange.read_manifest(
        folder / "results" / f"{task.task_id}.result.json", KEY
    )
    assert manifest.package_id == f"pkg_task_{task.task_id}"
    assert manifest.tasks_done == 1


def test_run_once_marks_failed_handler(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)

    def handler(received: TaskV2) -> ResultItem:
        raise RuntimeError(f"boom: {received.task_id}")

    payload = cli.run_once(folder, KEY, handler, now=NOW)

    assert payload["failed"] == [task.task_id]
    assert payload["done"] == []
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "failed"
    assert receipt.error is not None
    assert "boom" in receipt.error
    assert exchange.list_results(folder) == []


def test_run_once_respects_limit(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    first = _new_task()
    second = _new_task()
    exchange.write_task(folder, first, KEY)
    exchange.write_task(folder, second, KEY)

    payload = cli.run_once(folder, KEY, limit=1, now=NOW)

    assert payload["processed"] == 1
    assert len(exchange.list_receipts(folder)) == 1
    summary = cli.status(folder)
    assert summary["tasks"] == {"total": 2, "states": {"done": 1, "pending": 1}}


def test_status_summarizes_tasks_results_receipts(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _new_task()
    exchange.write_task(folder, task, KEY)
    cli.run_once(folder, KEY, now=NOW)

    payload = cli.status(folder)

    assert payload["protocol"] == "correspondent/1"
    assert payload["tasks"] == {"total": 1, "states": {"done": 1}}
    assert payload["results"] == {"manifests": 1, "bundles": 0}
    assert payload["receipts"] == {"total": 1, "states": {"done": 1}}


def test_status_does_not_require_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(ENV_KEY, raising=False)
    folder = tmp_path / "exchange"
    exchange.write_task(folder, _new_task(), KEY)

    code = cli.main(["status", "--exchange", str(folder)])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tasks"] == {"total": 1, "states": {"pending": 1}}


def test_protocol_field_is_in_task_manifest_and_receipt() -> None:
    task = _new_task()
    manifest = _manifest(task.task_id)
    receipt = Receipt(task_id=task.task_id, state="accepted", ts=NOW)

    assert task.model_dump(mode="json")["protocol"] == "correspondent/1"
    assert manifest.model_dump(mode="json")["protocol"] == "correspondent/1"
    assert receipt.model_dump(mode="json")["protocol"] == "correspondent/1"


def test_receipt_rejects_error_outside_failed() -> None:
    with pytest.raises(ValueError):
        Receipt(task_id="nt_aaaaaaaa_20261210", state="done", ts=NOW, error="не должно быть")
