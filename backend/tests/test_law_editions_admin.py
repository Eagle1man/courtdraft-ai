from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.services.norm_editions import load_registry, lookup
from scripts.law_editions_admin import main


def _write_registry(path: Path, payload: object) -> Path:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def _empty_registry(path: Path) -> Path:
    return _write_registry(path, {"schema_version": 1, "entries": []})


def _add_args(registry: Path, *extra: str) -> list[str]:
    return [
        "--registry",
        str(registry),
        "add",
        "--code",
        "ГПК РФ",
        "--article",
        "131",
        "--edition-label",
        "ред. от 01.09.2024",
        "--effective-from",
        "2024-09-01",
        "--effective-to",
        "2025-08-31",
        "--source-name",
        "Официальный источник",
        "--source-url",
        "https://example.test/law/gpk-rf/131/2024-09-01",
        "--confirmed-at",
        "2026-05-20T10:00:00+03:00",
        *extra,
    ]


def test_check_empty_registry_returns_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")

    code = main(["--registry", str(registry_path), "check"])

    out = capsys.readouterr().out
    assert code == 0
    assert "валиден" in out
    assert "Записей: 0" in out


def test_add_without_confirm_returns_2_and_does_not_change_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")
    before = registry_path.read_text(encoding="utf-8")

    code = main(_add_args(registry_path))

    err = capsys.readouterr().err
    assert code == 2
    assert "не подтверждена человеком" in err
    assert registry_path.read_text(encoding="utf-8") == before


def test_add_with_confirm_writes_record_and_lookup_finds_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")

    code = main(_add_args(registry_path, "--confirm"))

    out = capsys.readouterr().out
    assert code == 0
    assert "запись добавлена" in out

    registry = load_registry(registry_path)
    assert len(registry.entries) == 1
    entry = registry.entries[0]
    assert entry.code == "ГПК РФ"
    assert entry.article == "131"
    assert entry.confirmed is True
    assert entry.confirmed_at is not None

    found = lookup("ГПК РФ", "131", date(2024, 12, 1), registry_path=registry_path)
    assert found is not None
    assert found.edition_label == "ред. от 01.09.2024"

    outside = lookup("ГПК РФ", "131", date(2025, 9, 1), registry_path=registry_path)
    assert outside is None


def test_duplicate_is_rejected_and_file_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")
    assert main(_add_args(registry_path, "--confirm")) == 0
    capsys.readouterr()
    before = registry_path.read_text(encoding="utf-8")

    code = main(_add_args(registry_path, "--confirm"))

    err = capsys.readouterr().err
    assert code == 2
    assert "дублик" in err.lower() or "duplicate" in err.lower()
    assert registry_path.read_text(encoding="utf-8") == before


def test_invalid_date_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")
    before = registry_path.read_text(encoding="utf-8")

    args = _add_args(registry_path, "--confirm")
    idx = args.index("--effective-from")
    args[idx + 1] = "2024-99-01"
    code = main(args)

    err = capsys.readouterr().err
    assert code == 2
    assert "effective-from" in err or "дата" in err.lower()
    assert registry_path.read_text(encoding="utf-8") == before


def test_empty_source_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")
    before = registry_path.read_text(encoding="utf-8")

    args = _add_args(registry_path, "--confirm")
    idx = args.index("--source-name")
    args[idx + 1] = "   "
    code = main(args)

    err = capsys.readouterr().err
    assert code == 2
    assert err  # должна быть причина отказа
    assert registry_path.read_text(encoding="utf-8") == before


def test_dry_run_does_not_change_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")
    before = registry_path.read_text(encoding="utf-8")

    code = main(_add_args(registry_path, "--confirm", "--dry-run"))

    out = capsys.readouterr().out
    assert code == 0
    assert "DRY-RUN" in out
    assert "файл не изменён" in out
    assert registry_path.read_text(encoding="utf-8") == before


def test_check_after_write_returns_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry_path = _empty_registry(tmp_path / "registry.json")
    assert main(_add_args(registry_path, "--confirm")) == 0
    capsys.readouterr()

    code = main(["--registry", str(registry_path), "check"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Записей: 1" in out
