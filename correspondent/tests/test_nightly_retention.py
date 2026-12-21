"""Nightly + retention integration: безопасная ротация по явному флагу."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import cli
import exchange
import nightly as nightly_module
from exchange import ENV_KEY
from manifest import build_manifest, build_result, make_stats
from models import KnowledgeBundle, Receipt, ReceiptState, TaskV2
from nightly import NightlyConfig, run_nightly
from tests.helpers import make_task

KEY = b"k" * 32
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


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


def _seed_terminal(
    folder: Path,
    task_id: str,
    state: ReceiptState,
    *,
    age_days: int,
    with_bundle: bool = True,
) -> None:
    task = make_task(
        task_id=task_id,
        created_at=NOW - timedelta(days=age_days + 1),
        expires_at=NOW - timedelta(days=age_days + 1) + timedelta(days=7),
    )
    exchange.write_task(folder, task, KEY)
    exchange.write_receipt(
        folder,
        Receipt(task_id=task_id, state=state, ts=NOW - timedelta(days=age_days)),
    )
    manifest = build_manifest(
        package_id=f"pkg_task_{task_id}",
        generated_at=NOW - timedelta(days=age_days),
        results=[build_result(task_id=task_id)],
        stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
        content_ref=f"{task_id}.knowledge.json" if with_bundle else None,
    )
    exchange.write_manifest(folder, manifest, KEY, name=f"{task_id}.result.json")
    if with_bundle:
        bundle = KnowledgeBundle(
            package_id=f"pkg_task_{task_id}",
            generated_at=NOW - timedelta(days=age_days),
        )
        exchange.write_bundle(folder, bundle, KEY, name=f"{task_id}.knowledge.json")


def _seed_active(folder: Path, task_id: str, state: ReceiptState, *, age_days: int) -> None:
    # Задача валидна по сроку (<=7 дней), но квитанция старая — retention смотрит на receipt.ts.
    created = NOW - timedelta(days=1)
    task = make_task(
        task_id=task_id,
        created_at=created,
        expires_at=created + timedelta(days=7),
    )
    exchange.write_task(folder, task, KEY)
    exchange.write_receipt(
        folder,
        Receipt(task_id=task_id, state=state, ts=NOW - timedelta(days=age_days)),
    )


def test_no_retention_flag_no_block_and_no_deletion(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_oldterm01_20261101", "done", age_days=40)

    report = run_nightly(NightlyConfig(exchange=folder, now=lambda: NOW), key=KEY)

    payload = report.to_dict()
    assert "retention" not in payload
    assert (folder / "receipts" / "nt_oldterm01_20261101.json").exists()
    assert (folder / "tasks" / "nt_oldterm01_20261101.json").exists()


def test_retention_deletes_old_terminal_after_run(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_oldterm02_20261101", "done", age_days=40)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, retention_days=30),
        key=KEY,
    )

    assert report.retention is not None
    assert report.retention["status"] == "ok"
    assert report.retention["keep_days"] == 30
    assert report.retention["counts"]["receipts"] == 1
    assert not (folder / "receipts" / "nt_oldterm02_20261101.json").exists()
    assert not (folder / "tasks" / "nt_oldterm02_20261101.json").exists()
    assert not (folder / "tasks" / "nt_oldterm02_20261101.json.sig").exists()
    assert not (folder / "results" / "nt_oldterm02_20261101.result.json").exists()


def test_retention_preserves_fresh_and_active(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_freshdone_20261101", "done", age_days=5)
    _seed_active(folder, "nt_activeacc_20261101", "accepted", age_days=40)
    _seed_active(folder, "nt_activerun_20261101", "running", age_days=40)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, retention_days=30),
        key=KEY,
    )

    assert report.retention is not None
    assert report.retention["counts"]["receipts"] == 0
    assert (folder / "receipts" / "nt_freshdone_20261101.json").exists()
    assert (folder / "receipts" / "nt_activeacc_20261101.json").exists()
    assert (folder / "receipts" / "nt_activerun_20261101.json").exists()


def test_retention_dry_run_does_not_delete(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_dryrun001_20261101"
    _seed_terminal(folder, task_id, "done", age_days=45, with_bundle=True)
    before = sorted(
        p.relative_to(folder).as_posix()
        for p in folder.rglob("*")
        if p.is_file() and "reports" not in p.relative_to(folder).parts
    )

    report = run_nightly(
        NightlyConfig(
            exchange=folder,
            now=lambda: NOW,
            retention_days=30,
            retention_dry_run=True,
        ),
        key=KEY,
    )

    after = sorted(
        p.relative_to(folder).as_posix()
        for p in folder.rglob("*")
        if p.is_file() and "reports" not in p.relative_to(folder).parts
    )
    assert after == before
    assert report.retention is not None
    assert report.retention["status"] == "ok"
    assert report.retention["dry_run"] is True
    assert report.retention["counts"]["deleted_items"] == 1
    assert report.retention["counts"]["receipts"] == 0
    # dry-run план содержит would_delete.
    items = report.retention["items"]
    assert any(item.get("task_id") == task_id and "would_delete" in item for item in items)


def test_retention_error_does_not_fail_nightly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_liveproc1_20261210")
    exchange.write_task(folder, task, KEY)

    import retention as retention_mod

    def boom(_config: object) -> object:
        raise RuntimeError("retention boom")

    monkeypatch.setattr(retention_mod, "apply_retention", boom)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, retention_days=30),
        key=KEY,
    )

    # Ночной прогон выполнен: задача обработана, отчёт записан.
    assert report.processed == 1
    assert report.failed == 0
    assert report.report_path is not None
    assert Path(report.report_path).is_file()
    assert report.retention is not None
    assert report.retention["status"] == "error"
    assert "RuntimeError" in report.retention["error"]
    assert report.retention["keep_days"] == 30

    payload = json.loads(Path(report.report_path).read_text(encoding="utf-8"))
    assert payload["retention"]["status"] == "error"


def test_retention_block_has_no_pii(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_piiold001_20261101", "done", age_days=45)
    task = _task(task_id="nt_piilive01_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    exchange.write_task(folder, task, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, retention_days=30),
        key=KEY,
    )

    raw = Path(report.report_path or "").read_text(encoding="utf-8")
    forbidden = ["Иванов", "Петров", "Сидоров", "№", "2-123/2026", "500000", "руб"]
    for token in forbidden:
        assert token not in raw

    payload = json.loads(raw)
    assert "retention" in payload
    retention = payload["retention"]
    assert set(retention.keys()) <= {"status", "keep_days", "dry_run", "counts", "items", "errors"}
    assert retention["status"] == "ok"


def test_retention_idempotent_second_run(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_idempo001_20261101", "done", age_days=45)

    first = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, retention_days=30),
        key=KEY,
    )
    second = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW + timedelta(seconds=1), retention_days=30),
        key=KEY,
    )

    assert first.retention is not None
    assert second.retention is not None
    assert first.retention["counts"]["receipts"] == 1
    assert second.retention["counts"]["receipts"] == 0
    assert second.retention["counts"]["deleted_items"] == 0
    assert second.retention["items"] == []


def test_cli_nightly_retention_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_cliold001_20261101", "done", age_days=45)
    task = _task(task_id="nt_clilive01_20261210")
    exchange.write_task(folder, task, KEY)
    _set_key(monkeypatch)
    # CLI берёт текущее время из nightly; фиксируем его, иначе живая задача
    # истекает с ходом календаря и тест падает без изменения кода.
    monkeypatch.setattr(nightly_module, "_utc_now", lambda: NOW)

    code = cli.main(
        [
            "nightly",
            "--exchange",
            str(folder),
            "--limit",
            "10",
            "--cooldown-hours",
            "24",
            "--retention-days",
            "30",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["processed"] == 1
    assert payload["retention"]["status"] == "ok"
    assert payload["retention"]["keep_days"] == 30
    assert payload["retention"]["dry_run"] is False
    assert payload["retention"]["counts"]["receipts"] == 1
    assert not (folder / "receipts" / "nt_cliold001_20261101.json").exists()


def test_cli_nightly_retention_dry_run_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_clidry001_20261101"
    _seed_terminal(folder, task_id, "done", age_days=45)
    _set_key(monkeypatch)
    monkeypatch.setattr(nightly_module, "_utc_now", lambda: NOW)

    code = cli.main(
        [
            "nightly",
            "--exchange",
            str(folder),
            "--retention-days",
            "30",
            "--retention-dry-run",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["retention"]["status"] == "ok"
    assert payload["retention"]["dry_run"] is True
    assert payload["retention"]["counts"]["receipts"] == 0
    assert (folder / "receipts" / f"{task_id}.json").exists()
    assert any(item.get("task_id") == task_id for item in payload["retention"]["items"])


def test_cooldown_and_retention_do_not_conflict(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    # Старый терминальный хвост должен быть удалён ротацией.
    _seed_terminal(folder, "nt_oldtail01_20261101", "failed", age_days=60, with_bundle=False)

    # Две задачи с одной нормой: первая обработается, вторая попадёт в cooldown.
    first = _task(task_id="nt_coolnew01_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    second = _task(task_id="nt_coolnew02_20261210", norms=[("ст. 158 ч. 2 УК", "2026-03-14")])
    exchange.write_task(folder, first, KEY)
    exchange.write_task(folder, second, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, cooldown_hours=24, retention_days=30),
        key=KEY,
    )

    assert report.processed == 1
    assert report.skipped_cooldown == 1
    assert report.retention is not None
    assert report.retention["status"] == "ok"
    assert report.retention["counts"]["receipts"] >= 1
    # Старый failed удалён ротацией.
    assert not (folder / "receipts" / "nt_oldtail01_20261101.json").exists()
    # Cooldown-задача не обработана и не удалена как active/pending артефакт.
    assert exchange.read_receipt(folder, second.task_id) is None
    # Cooldown store сохранён и работает.
    cooldowns = json.loads((folder / "cooldowns.json").read_text(encoding="utf-8"))
    assert isinstance(cooldowns, dict)
    assert cooldowns != {}


def test_retention_runs_after_processing_and_is_reported(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    # Terminal old record.
    _seed_terminal(folder, "nt_oldterm03_20261101", "expired", age_days=40, with_bundle=False)
    # Fresh task to process in same run.
    task = _task(task_id="nt_procnew01_20261210")
    exchange.write_task(folder, task, KEY)

    report = run_nightly(
        NightlyConfig(exchange=folder, now=lambda: NOW, retention_days=30),
        key=KEY,
    )

    assert any(
        item["task_id"] == task.task_id and item["state"] == "done" for item in report.results
    )
    assert report.retention is not None
    assert report.retention["counts"]["receipts"] == 1
    assert not (folder / "receipts" / "nt_oldterm03_20261101.json").exists()
    # Newly processed task is fresh (just done now) and must not be deleted.
    assert (folder / "receipts" / f"{task.task_id}.json").exists()
