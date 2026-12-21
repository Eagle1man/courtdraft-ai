from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cli import main
from exchange import canonical_json
from models import Receipt, TaskV2
from readiness import check_readiness
from tests.helpers import make_task

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _write_task(exchange: Path, task: TaskV2) -> None:
    path = exchange / "tasks" / f"{task.task_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(task), encoding="utf-8", newline="\n")


def _write_receipt(exchange: Path, receipt: Receipt) -> None:
    path = exchange / "receipts" / f"{receipt.task_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(receipt), encoding="utf-8", newline="\n")


def _base_env(*, key: str | None = "k" * 32) -> dict[str, str]:
    env: dict[str, str] = {}
    if key is not None:
        env["CORRESPONDENT_EXCHANGE_KEY"] = key
    return env


def test_missing_key_blocks(tmp_path: Path) -> None:
    report = check_readiness(exchange=tmp_path / "exchange", env={}, now=NOW)

    assert report.status == "blocked"
    check = next(c for c in report.checks if c.name == "exchange_key")
    assert check.ok is False
    assert check.severity == "error"
    assert "не задана" in check.detail


def test_short_key_blocks(tmp_path: Path) -> None:
    report = check_readiness(
        exchange=tmp_path / "exchange",
        env=_base_env(key="short-key"),
        now=NOW,
    )

    check = next(c for c in report.checks if c.name == "exchange_key")
    assert check.ok is False
    assert check.severity == "error"
    assert report.status == "blocked"


def test_valid_key_ok(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "exchange_key")
    assert check.ok is True


def test_exchange_missing_but_creatable_is_warning(tmp_path: Path) -> None:
    exchange = tmp_path / "new-exchange"
    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "exchange_dir")
    assert check.ok is False
    assert check.severity == "warning"
    assert "может быть создан" in check.detail


def test_exchange_existing_dir_ok(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "exchange_dir")
    assert check.ok is True
    assert check.severity == "info"


def test_exchange_path_file_blocks(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    exchange.write_text("not a dir", encoding="utf-8")
    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "exchange_dir")
    assert check.ok is False
    assert check.severity == "error"
    assert report.status == "blocked"


def test_allowlist_present(tmp_path: Path) -> None:
    report = check_readiness(exchange=tmp_path / "exchange", env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "allowlist")
    assert check.ok is True
    assert "домен" in check.detail


def test_delay_safe(tmp_path: Path) -> None:
    report = check_readiness(exchange=tmp_path / "exchange", env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "min_delay")
    assert check.ok is True
    assert "2.0" in check.detail


def test_user_agent_has_contact(tmp_path: Path) -> None:
    report = check_readiness(exchange=tmp_path / "exchange", env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "user_agent")
    assert check.ok is True
    assert "контакт" in check.detail


def test_many_files_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exchange = tmp_path / "exchange"
    results = exchange / "results"
    results.mkdir(parents=True)
    for i in range(12):
        (results / f"f{i}.json").write_bytes(b"")

    import readiness as readiness_mod

    monkeypatch.setattr(readiness_mod, "MAX_DIR_FILES_WARNING", 10)
    report = readiness_mod.check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "dir_size:results")
    assert check.ok is False
    assert check.severity == "warning"
    assert "12" in check.detail
    assert report.status in {"degraded", "blocked"}


def test_empty_catalog_no_warning(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    (exchange / "results").mkdir(parents=True)
    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "dir_size:results")
    assert check.ok is True
    assert "0 файлов" in check.detail


def test_expired_active_receipts_warning(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    # 51 просроченная активная квитанция (accepted, задача истекла)
    for i in range(51):
        task = make_task(
            task_id=f"nt_{i:08x}_20261201",
            created_at=NOW - timedelta(days=6),
            expires_at=NOW - timedelta(days=1),
        )
        _write_task(exchange, task)
        _write_receipt(
            exchange,
            Receipt(task_id=task.task_id, state="accepted", ts=NOW - timedelta(days=2)),
        )

    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "expired_active_receipts")
    assert check.ok is False
    assert check.severity == "warning"
    assert "51" in check.detail


def test_active_not_expired_receipts_ok(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    task = make_task(
        task_id="nt_00000001_20261211",
        created_at=NOW - timedelta(hours=1),
        expires_at=NOW + timedelta(days=1),
    )
    _write_task(exchange, task)
    _write_receipt(exchange, Receipt(task_id=task.task_id, state="accepted", ts=NOW))

    report = check_readiness(exchange=exchange, env=_base_env(), now=NOW)

    check = next(c for c in report.checks if c.name == "expired_active_receipts")
    assert check.ok is True
    assert "0" in check.detail


def test_network_checks_requests_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        if name == "requests":
            raise ImportError("no requests")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    report = check_readiness(exchange=tmp_path / "exchange", env=_base_env(), network=True, now=NOW)

    check = next(c for c in report.checks if c.name == "requests")
    assert check.ok is False
    assert check.severity == "error"
    assert report.status == "blocked"


def test_network_ack_missing_blocks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # requests может быть установлен в окружении; проверяем именно ack.
    report = check_readiness(
        exchange=tmp_path / "exchange",
        env=_base_env(),
        network=True,
        now=NOW,
    )

    check = next(c for c in report.checks if c.name == "network_ack")
    assert check.ok is False
    assert "CORRESPONDENT_NETWORK_ACK=yes" in check.detail


def test_network_ack_present_ok(tmp_path: Path) -> None:
    env = _base_env()
    env["CORRESPONDENT_NETWORK_ACK"] = "yes"
    report = check_readiness(exchange=tmp_path / "exchange", env=env, network=True, now=NOW)

    check = next(c for c in report.checks if c.name == "network_ack")
    assert check.ok is True


def test_report_to_dict_has_no_secret_values(tmp_path: Path) -> None:
    secret = "super-secret-exchange-key-1234567890"
    env = _base_env(key=secret)
    env["CORRESPONDENT_NETWORK_ACK"] = "yes"

    report = check_readiness(exchange=tmp_path / "exchange", env=env, network=True, now=NOW)
    payload = report.to_dict()
    text = json.dumps(payload, ensure_ascii=False)

    assert secret not in text
    # Не должно быть самого значения ключа ни в одном поле.
    for check in payload["checks"]:
        assert secret not in json.dumps(check, ensure_ascii=False)


def test_cli_readiness_ready_exit_code_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    monkeypatch.setenv("CORRESPONDENT_EXCHANGE_KEY", "k" * 32)

    code = main(["readiness", "--exchange", str(exchange), "--json"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ready"
    assert payload["exchange"] == str(exchange)


def test_cli_readiness_blocked_exit_code_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    monkeypatch.delenv("CORRESPONDENT_EXCHANGE_KEY", raising=False)

    code = main(["readiness", "--exchange", str(exchange), "--json"])

    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "blocked"


def test_cli_readiness_degraded_exit_code_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # exchange не существует, но может быть создан -> warning -> degraded
    exchange = tmp_path / "new-exchange"
    monkeypatch.setenv("CORRESPONDENT_EXCHANGE_KEY", "k" * 32)

    code = main(["readiness", "--exchange", str(exchange), "--json"])

    assert code == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "degraded"


def test_cli_harvest_allow_network_without_ack_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    monkeypatch.delenv("CORRESPONDENT_NETWORK_ACK", raising=False)

    code = main(["harvest", "--exchange", str(exchange), "--allow-network", "--limit", "1"])

    assert code == 2
    err = capsys.readouterr().err
    assert "CORRESPONDENT_NETWORK_ACK=yes" in err
    assert "Traceback" not in err


def test_cli_harvest_allow_network_with_ack_proceeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    called: dict[str, object] = {}

    def fake_build_adapters(*args: object, **kwargs: object) -> list[object]:
        called["called"] = True
        return []

    monkeypatch.setenv("CORRESPONDENT_NETWORK_ACK", "yes")
    monkeypatch.setattr("harvest.build_network_adapters", fake_build_adapters)

    code = main(["harvest", "--exchange", str(exchange), "--allow-network", "--limit", "1"])

    assert code == 0
    assert called.get("called") is True
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["saved"] == 0
