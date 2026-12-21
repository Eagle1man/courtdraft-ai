"""Файловый обмен: подпись HMAC-SHA256, отказ при подделке, UTF-8 без BOM."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from exchange import (
    ENV_KEY,
    ExchangeError,
    ExchangeKeyError,
    SignatureError,
    key_from_env,
    read_manifest,
    read_signed,
    read_task,
    sign,
    verify,
    write_manifest,
    write_task,
)
from manifest import build_manifest, build_result, make_stats
from models import CurrentEdition, Manifest, NormResult
from tests.helpers import make_task

KEY = b"k" * 32
GENERATED_AT = datetime(2026, 12, 11, 6, 10, tzinfo=UTC)


def _manifest() -> Manifest:
    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        norms=[
            NormResult(
                ref="ст. 75 УПК",
                status="unchanged_since_2026-03-14",
                current_edition=CurrentEdition(
                    in_force_from=date(2018, 10, 30),
                    anchor_hash="b" * 64,
                ),
            )
        ],
    )
    return build_manifest(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        results=[result],
        stats=make_stats(fetched=3, new=1, duplicates=1, rejected=1),
    )


def test_write_and_read_task(tmp_path: Path) -> None:
    task = make_task()
    path = write_task(tmp_path, task, KEY)

    assert path.name == f"{task.task_id}.json"
    assert (tmp_path / "tasks" / f"{task.task_id}.json.sig").is_file()
    restored = read_task(path, KEY)
    assert restored == task


def test_payload_is_utf8_without_bom_and_lf(tmp_path: Path) -> None:
    path = write_task(tmp_path, make_task(), KEY)
    raw = path.read_bytes()

    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")


def test_tampered_payload_is_rejected(tmp_path: Path) -> None:
    path = write_task(tmp_path, make_task(), KEY)
    raw = path.read_bytes().replace(b"NORM_PRACTICE", b"norm_practice")
    path.write_bytes(raw)

    with pytest.raises(SignatureError):
        read_task(path, KEY)


def test_tampered_signature_is_rejected(tmp_path: Path) -> None:
    path = write_task(tmp_path, make_task(), KEY)
    signature_path = path.with_name(path.name + ".sig")
    signature_path.write_text("0" * 64 + "\n", encoding="ascii", newline="\n")

    with pytest.raises(SignatureError):
        read_signed(path, KEY)


def test_missing_signature_is_rejected(tmp_path: Path) -> None:
    path = write_task(tmp_path, make_task(), KEY)
    path.with_name(path.name + ".sig").unlink()

    with pytest.raises(SignatureError):
        read_signed(path, KEY)


def test_wrong_key_is_rejected(tmp_path: Path) -> None:
    path = write_task(tmp_path, make_task(), KEY)
    with pytest.raises(SignatureError):
        read_task(path, b"m" * 32)


def test_short_key_is_rejected() -> None:
    with pytest.raises(ExchangeKeyError):
        sign(b"short", b"payload")
    assert verify(KEY, b"payload", sign(KEY, b"payload")) is True
    assert verify(KEY, b"payload", "0" * 64) is False


def test_duplicate_write_requires_explicit_overwrite(tmp_path: Path) -> None:
    task = make_task()
    write_task(tmp_path, task, KEY)
    with pytest.raises(ExchangeError):
        write_task(tmp_path, task, KEY)
    assert write_task(tmp_path, task, KEY, overwrite=True).is_file()


def test_manifest_roundtrip(tmp_path: Path) -> None:
    manifest = _manifest()
    path = write_manifest(tmp_path, manifest, KEY, name="manifest.json")

    assert path == tmp_path / "results" / "manifest.json"
    assert read_manifest(path, KEY) == manifest


def test_key_from_env_accepts_hex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_KEY, "ab" * 32)
    assert key_from_env() == bytes.fromhex("ab" * 32)


def test_key_from_env_requires_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_KEY, raising=False)
    with pytest.raises(ExchangeKeyError):
        key_from_env()


def test_key_from_env_rejects_short_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_KEY, "short-key")
    with pytest.raises(ExchangeKeyError):
        key_from_env()


def test_manifest_with_tampered_date_is_rejected(tmp_path: Path) -> None:
    path = write_manifest(tmp_path, _manifest(), KEY, name="manifest.json")
    raw = path.read_bytes().replace(b'"tasks_done": 1', b'"tasks_done": 2')
    path.write_bytes(raw)

    with pytest.raises(SignatureError):
        read_manifest(path, KEY)
