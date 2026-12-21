"""Ночной runner: cooldown по нормам, отчёт, CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import cli
import exchange
from exchange import ENV_KEY
from models import ResultItem, TaskV2
from nightly import NightlyConfig, NightlyRunner, norm_cooldown_key, run_nightly
from tests.helpers import make_task

KEY = b"k" * 32
NOW = datetime.now(UTC).replace(microsecond=0)


def _task(
    *,
    task_id: str | None = None,
    norms: list[tuple[str, str]] | None = None,
    expired: bool = False,
    created_at: datetime | None = None,
) -> TaskV2:
    if expired:
        return make_task(
            task_id=task_id,
            norms=norms,
            created_at=NOW - timedelta(days=8),
            expires_at=NOW - timedelta(days=1),
        )
    return make_task(
        task_id=task_id,
        norms=norms,
        created_at=created_at or NOW,
        expires_at=(created_at or NOW) + timedelta(days=7),
    )


def _set_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_KEY, KEY.hex())


def _report_files(folder: Path) -> list[Path]:
    report_dir = folder / "reports"
    if not report_dir.is_dir():
        return []
    return sorted(path for path in report_dir.glob("nightly-*.json"))


def _cooldown_file(folder: Path) -> Path:
    return folder / "cooldowns.json"


def test_norm_cooldown_key_normalizes() -> None:
    assert norm_cooldown_key("ст. 158 ч. 2 УК РФ") == "ст.158|ч.2|ук"
    assert norm_cooldown_key("ст.75 ч.1 УПК") == "ст.75|ч.1|упк"


def test_empty_exchange_produces_empty_report(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    folder.mkdir()

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW),
        key=KEY,
    )

    assert report.processed == 0
    assert report.skipped_cooldown == 0
    assert report.failed == 0
    assert report.expired == 0
    assert report.results == []
    assert report.cooldown_store == "ok"
    assert report.report_path is not None
    assert Path(report.report_path).is_file()


def test_processes_task_and_writes_report(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW),
        key=KEY,
    )

    assert report.processed == 1
    assert report.failed == 0
    assert report.skipped_cooldown == 0
    assert len(report.results) == 1
    item = report.results[0]
    assert item["task_id"] == task.task_id
    assert item["state"] == "done"
    assert item["reason"] == "processed"
    assert item["refs"] == [norm.ref for norm in task.norms]
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "done"
    reports = _report_files(folder)
    assert len(reports) == 1
    payload = json.loads(reports[0].read_text(encoding="utf-8"))
    assert payload["protocol"] == "correspondent/1"
    assert payload["counts"]["processed"] == 1


def test_cooldown_skips_repeat_within_window(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    first = _task(task_id="nt_aaaaaaaa_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    second = _task(task_id="nt_bbbbbbbb_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    exchange.write_task(folder, first, KEY)
    exchange.write_task(folder, second, KEY)

    first_report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, cooldown_hours=24),
        key=KEY,
    )
    second_report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW + timedelta(hours=1), cooldown_hours=24),
        key=KEY,
    )

    assert first_report.processed == 1
    assert second_report.processed == 0
    assert second_report.skipped_cooldown == 1
    skipped = [item for item in second_report.results if item["state"] == "skipped"]
    assert len(skipped) == 1
    assert skipped[0]["task_id"] == second.task_id
    assert skipped[0]["reason"] == "cooldown"
    # Задание не помечено failed/done — оно просто пропущено.
    assert exchange.read_receipt(folder, second.task_id) is None


def test_cooldown_expires(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    first = _task(task_id="nt_aaaaaaaa_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    second = _task(task_id="nt_bbbbbbbb_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    exchange.write_task(folder, first, KEY)
    exchange.write_task(folder, second, KEY)

    run_nightly(NightlyConfig(exchange=folder, now=lambda: NOW, cooldown_hours=24), key=KEY)
    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW + timedelta(hours=25), cooldown_hours=24),
        key=KEY,
    )

    assert report.skipped_cooldown == 0
    assert report.processed == 1
    assert any(
        item["task_id"] == second.task_id and item["state"] == "done"
        for item in report.results
    )


def test_broken_cooldown_file_is_recovered(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)
    folder.mkdir(parents=True, exist_ok=True)
    _cooldown_file(folder).write_text("{broken", encoding="utf-8")

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW),
        key=KEY,
    )

    assert report.cooldown_store == "recovered"
    assert report.processed == 1
    payload = json.loads(_report_files(folder)[0].read_text(encoding="utf-8"))
    assert payload["cooldown_store"] == "recovered"
    # Файл починен до валидного JSON.
    data = json.loads(_cooldown_file(folder).read_text(encoding="utf-8"))
    assert isinstance(data, dict)


def test_expired_task_reported(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210", expired=True)
    exchange.write_task(folder, task, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW),
        key=KEY,
    )

    assert report.expired == 1
    assert report.processed == 0
    expired = [item for item in report.results if item["state"] == "expired"]
    assert len(expired) == 1
    assert expired[0]["task_id"] == task.task_id
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "expired"


def test_handler_failure_recorded(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)

    def handler(_: TaskV2) -> ResultItem:
        raise RuntimeError("boom")

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, handler=handler),
        key=KEY,
    )

    assert report.failed == 1
    assert report.processed == 1
    item = report.results[0]
    assert item["state"] == "failed"
    assert item["task_id"] == task.task_id
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "failed"


def test_limit_respected(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    first = _task(task_id="nt_aaaaaaaa_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    second = _task(task_id="nt_bbbbbbbb_20261210", norms=[("ст. 159 ч. 4 УК", "2026-03-14")])
    exchange.write_task(folder, first, KEY)
    exchange.write_task(folder, second, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, limit=1),
        key=KEY,
    )

    assert report.processed == 1
    assert len([item for item in report.results if item["state"] == "done"]) == 1
    # Второе задание осталось необработанным (pending), не skipped.
    assert exchange.read_receipt(folder, second.task_id) is None


def test_report_contains_no_pii_or_case_numbers(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    exchange.write_task(folder, task, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW),
        key=KEY,
    )

    raw = Path(report.report_path or "").read_text(encoding="utf-8")
    forbidden = ["Иванов", "Петров", "Сидоров", "№", "2-123/2026", "500000", "руб"]
    for token in forbidden:
        assert token not in raw
    payload = json.loads(raw)
    assert list(payload.keys()) == sorted(payload.keys())
    for item in payload["results"]:
        assert set(item.keys()) == {"reason", "refs", "state", "task_id"}


def test_cli_nightly_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)
    _set_key(monkeypatch)

    code = cli.main(
        ["nightly", "--exchange", str(folder), "--limit", "10", "--cooldown-hours", "24"]
    )

    assert code == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["protocol"] == "correspondent/1"
    assert payload["counts"]["processed"] == 1
    assert payload["counts"]["failed"] == 0
    assert payload["counts"]["skipped_cooldown"] == 0
    assert payload["report_path"]
    assert Path(payload["report_path"]).is_file()


def test_deterministic_with_fixed_now(tmp_path: Path) -> None:
    def run_once_in(folder: Path) -> dict[str, object]:
        task = _task(task_id="nt_aaaaaaaa_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
        exchange.write_task(folder, task, KEY)
        report = NightlyRunner(
            NightlyConfig(exchange=folder, now=lambda: NOW, cooldown_hours=24),
            key=KEY,
        ).run_once()
        payload = json.loads(Path(report.report_path or "").read_text(encoding="utf-8"))
        assert isinstance(payload, dict)
        return {str(k): v for k, v in payload.items()}

    first = run_once_in(tmp_path / "a")
    second = run_once_in(tmp_path / "b")

    # Путь отличается (разные папки), содержимое отчёта — одинаковое.
    assert first["report_path"] != second["report_path"]
    first.pop("report_path")
    second.pop("report_path")
    assert first == second


def test_no_temp_files_after_run(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)

    run_nightly(NightlyConfig(exchange=folder, now=lambda: NOW), key=KEY)

    leftovers = list(folder.rglob("*.tmp-*"))
    assert leftovers == []


def test_cooldown_store_atomic_no_temp_files_on_broken_recovery(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    folder.mkdir(parents=True, exist_ok=True)
    _cooldown_file(folder).write_text("not-json", encoding="utf-8")
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)

    report = run_nightly(NightlyConfig(exchange=folder, now=lambda: NOW), key=KEY)

    assert report.cooldown_store == "recovered"
    assert list(folder.rglob("*.tmp-*")) == []


def test_report_dir_option(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    report_dir = tmp_path / "custom-reports"
    task = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, report_dir=report_dir),
        key=KEY,
    )

    assert report.report_path is not None
    assert Path(report.report_path).parent == report_dir
    assert report_dir.is_dir()
    assert list(report_dir.glob("nightly-*.json")) != []
