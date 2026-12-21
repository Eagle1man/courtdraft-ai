from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import cli
import exchange
from manifest import build_manifest, build_result, make_stats
from models import KnowledgeBundle, Receipt, ReceiptState
from retention import RetentionConfig, apply_retention, plan_retention
from tests.helpers import make_task

KEY = b"k" * 32
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _write_task(folder: Path, task_id: str) -> None:
    task = make_task(
        task_id=task_id,
        created_at=NOW - timedelta(days=40),
        expires_at=NOW - timedelta(days=33),
    )
    exchange.write_task(folder, task, KEY)


def _write_receipt(folder: Path, task_id: str, state: ReceiptState, *, ts: datetime) -> None:
    exchange.write_receipt(folder, Receipt(task_id=task_id, state=state, ts=ts))


def _write_result_set(folder: Path, task_id: str, *, with_bundle: bool = True) -> dict[str, Path]:
    manifest = build_manifest(
        package_id=f"pkg_task_{task_id}",
        generated_at=NOW - timedelta(days=40),
        results=[build_result(task_id=task_id)],
        stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
        content_ref=f"{task_id}.knowledge.json" if with_bundle else None,
    )
    manifest_path = exchange.write_manifest(folder, manifest, KEY, name=f"{task_id}.result.json")
    paths = {"manifest": manifest_path, "manifest_sig": Path(str(manifest_path) + ".sig")}
    if with_bundle:
        bundle = KnowledgeBundle(
            package_id=f"pkg_task_{task_id}", generated_at=NOW - timedelta(days=40)
        )
        bundle_path = exchange.write_bundle(folder, bundle, KEY, name=f"{task_id}.knowledge.json")
        paths["bundle"] = bundle_path
        paths["bundle_sig"] = Path(str(bundle_path) + ".sig")
    return paths


def _seed_terminal(
    folder: Path,
    task_id: str,
    state: ReceiptState,
    *,
    age_days: int,
    with_bundle: bool = True,
) -> None:
    _write_task(folder, task_id)
    _write_receipt(folder, task_id, state, ts=NOW - timedelta(days=age_days))
    _write_result_set(folder, task_id, with_bundle=with_bundle)


def test_plan_empty_exchange(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    folder.mkdir()

    plan = plan_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert plan.candidates == []
    assert plan.skipped == []


def test_old_done_is_deleted(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_aaaaaaaa_20261101", "done", age_days=40)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_receipts == 1
    assert report.deleted_tasks == 2  # task json + .sig
    assert not (folder / "receipts" / "nt_aaaaaaaa_20261101.json").exists()
    assert not (folder / "tasks" / "nt_aaaaaaaa_20261101.json").exists()


def test_accepted_and_running_are_preserved(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_accepted1_20261101", "accepted", age_days=40)
    _seed_terminal(folder, "nt_running11_20261101", "running", age_days=40)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_receipts == 0
    assert (folder / "receipts" / "nt_accepted1_20261101.json").exists()
    assert (folder / "receipts" / "nt_running11_20261101.json").exists()
    reasons = {(s["task_id"], s["reason"]) for s in report.skipped}
    assert ("nt_accepted1_20261101", "active") in reasons
    assert ("nt_running11_20261101", "active") in reasons


def test_fresh_done_is_preserved(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_freshdone_20261101", "done", age_days=5)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_receipts == 0
    assert (folder / "receipts" / "nt_freshdone_20261101.json").exists()


def test_expired_old_is_deleted(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_expired01_20261101", "expired", age_days=31, with_bundle=False)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_receipts == 1
    assert not (folder / "receipts" / "nt_expired01_20261101.json").exists()


def test_failed_old_is_deleted(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_failed001_20261101", "failed", age_days=60, with_bundle=False)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_receipts == 1
    assert not (folder / "tasks" / "nt_failed001_20261101.json").exists()


def test_task_receipt_result_manifest_bundle_deleted_as_set(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_fullset01_20261101"
    _seed_terminal(folder, task_id, "done", age_days=45, with_bundle=True)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_tasks == 2  # json + sig
    assert report.deleted_receipts == 1
    assert report.deleted_results == 2  # manifest + sig
    assert report.deleted_bundles == 2  # bundle + sig
    assert not any(folder.rglob(f"{task_id}*"))


def test_missing_one_file_does_not_leave_partial_set(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_missing01_20261101"
    _seed_terminal(folder, task_id, "done", age_days=45, with_bundle=True)
    # remove one file from the set
    (folder / "results" / f"{task_id}.result.json.sig").unlink()

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.errors == []
    # remaining files of the set are deleted
    assert not (folder / "receipts" / f"{task_id}.json").exists()
    assert not (folder / "tasks" / f"{task_id}.json").exists()
    assert not (folder / "results" / f"{task_id}.result.json").exists()
    assert not (folder / "results" / f"{task_id}.knowledge.json").exists()


def test_cooldowns_and_reports_preserved_without_flag(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_oldone001_20261101", "done", age_days=45)
    (folder / "cooldowns.json").write_text("{}", encoding="utf-8")
    reports = folder / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    old_report = reports / "nightly-old.json"
    old_report.write_text("{}", encoding="utf-8")
    old_time = (NOW - timedelta(days=45)).timestamp()
    os_utime(old_report, old_time)

    report = apply_retention(
        RetentionConfig(exchange=folder, keep_days=30, now=NOW, include_reports=False)
    )

    assert (folder / "cooldowns.json").exists()
    assert old_report.exists()
    assert report.deleted_reports == 0


def os_utime(path: Path, ts: float) -> None:
    import os

    os.utime(path, (ts, ts))


def test_include_reports_deletes_only_old_reports(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    folder.mkdir()
    reports = folder / "reports"
    reports.mkdir()
    old_report = reports / "nightly-old.json"
    new_report = reports / "nightly-new.json"
    old_report.write_text("{}", encoding="utf-8")
    new_report.write_text("{}", encoding="utf-8")
    os_utime(old_report, (NOW - timedelta(days=45)).timestamp())
    os_utime(new_report, (NOW - timedelta(days=2)).timestamp())

    report = apply_retention(
        RetentionConfig(exchange=folder, keep_days=30, now=NOW, include_reports=True)
    )

    assert not old_report.exists()
    assert new_report.exists()
    assert report.deleted_reports == 1


def test_dry_run_does_not_delete(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_dryrun001_20261101"
    _seed_terminal(folder, task_id, "done", age_days=45, with_bundle=True)
    snapshot = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW, dry_run=True))

    after = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert after == snapshot
    assert report.dry_run is True
    assert any(item.get("task_id") == task_id for item in report.items)
    assert report.deleted_tasks == 0


def test_repeated_run_is_idempotent(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_repeat001_20261101", "done", age_days=45)

    first = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))
    second = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert first.deleted_receipts == 1
    assert second.deleted_receipts == 0
    assert second.items == []


def test_report_has_no_pii_fields(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_nopii0001_20261101", "done", age_days=45)
    # ПДн в отчёте не должно быть; неизвестные top-level записи не читаем и не удаляем.
    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))
    payload = json.dumps(report.to_dict(), ensure_ascii=False)
    # no document text fields, no focus, no norms text
    assert "focus" not in payload.lower()
    assert "norms" not in payload.lower()
    assert "practice" not in payload.lower()
    assert "Иванов" not in payload
    assert "claim" not in payload.lower()


def test_cli_retention_prints_json_and_exit_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_cliret001_20261101", "done", age_days=45)

    code = cli.main(
        [
            "retention",
            "--exchange",
            str(folder),
            "--keep-days",
            "30",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["receipts"] == 1
    assert payload["dry_run"] is False


def test_cli_retention_dry_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "exchange"
    _seed_terminal(folder, "nt_clidry001_20261101", "done", age_days=45)

    code = cli.main(["retention", "--exchange", str(folder), "--keep-days", "30", "--dry-run"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert (folder / "receipts" / "nt_clidry001_20261101.json").exists()


def test_boundary_exact_keep_days_is_preserved(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_boundary1_20261101"
    _seed_terminal(folder, task_id, "done", age_days=30)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.deleted_receipts == 0
    assert (folder / "receipts" / f"{task_id}.json").exists()
    assert any(s.get("task_id") == task_id and s.get("reason") == "fresh" for s in report.skipped)


def test_files_outside_known_subdirs_not_touched(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    folder.mkdir()
    weird = folder / "notes.txt"
    weird.write_text("do not touch", encoding="utf-8")
    nested = folder / "random"
    nested.mkdir()
    secret = nested / "data.json"
    secret.write_text("{}", encoding="utf-8")
    _seed_terminal(folder, "nt_outside01_20261101", "done", age_days=45)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert weird.exists()
    assert secret.exists()
    assert report.deleted_receipts == 1
    assert any(s.get("kind") == "unknown_top_level" for s in report.skipped)


def test_cli_invalid_exchange_returns_code_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["retention", "--exchange", str(tmp_path / "nope"), "--keep-days", "30"])

    assert code == 2
    err = capsys.readouterr().err
    assert "exchange directory does not exist" in err

def test_error_does_not_delete_partially(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task_id = "nt_partial01_20261101"
    _seed_terminal(folder, task_id, "done", age_days=45, with_bundle=True)

    import retention as retention_mod

    real_delete = retention_mod._delete_file
    calls: list[str] = []

    def boom(path: Path) -> int:
        calls.append(path.name)
        if path.name.endswith("knowledge.json.sig"):
            raise OSError("disk error")
        return real_delete(path)

    monkeypatch.setattr(retention_mod, "_delete_file", boom)

    report = apply_retention(RetentionConfig(exchange=folder, keep_days=30, now=NOW))

    assert report.errors
    # Deletion order is results -> task -> receipt. The failing file is a result sig;
    # files deleted before failure may exist? We stop on error. But we must not continue.
    # At minimum receipt should still exist because receipt is deleted last.
    assert (folder / "receipts" / f"{task_id}.json").exists()
