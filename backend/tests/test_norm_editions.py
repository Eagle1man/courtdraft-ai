from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.services.norm_editions import (
    NormEditionRecord,
    NormEditionRegistry,
    NormEditionSource,
    append_record,
    load_registry,
    lookup,
    register_edition,
    save_registry,
    validate_registry,
)


def _write_registry(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _confirmed_entry() -> dict[str, object]:
    return {
        "code": "ГПК РФ",
        "article": "131",
        "edition_label": "ред. от 01.01.2024",
        "effective_from": "2024-01-01",
        "effective_to": "2024-12-31",
        "source": {
            "name": "КонсультантПлюс",
            "url_or_id": "https://example.test/gpk-rf/art-131/2024-01-01",
        },
        "confirmed": True,
        "confirmed_at": "2026-01-10T10:00:00+03:00",
    }


def test_empty_registry_returns_none(tmp_path: Path) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": []},
    )

    result = lookup("ГПК РФ", "131", date(2024, 6, 1), registry_path=registry_path)

    assert result is None


def test_confirmed_record_in_range_returns_record(tmp_path: Path) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": [_confirmed_entry()]},
    )

    result = lookup("ГПК РФ", "131", date(2024, 6, 1), registry_path=registry_path)

    assert isinstance(result, NormEditionRecord)
    assert result.code == "ГПК РФ"
    assert result.article == "131"
    assert result.edition_label == "ред. от 01.01.2024"
    assert result.effective_from == date(2024, 1, 1)
    assert result.effective_to == date(2024, 12, 31)
    assert result.source == NormEditionSource(
        name="КонсультантПлюс",
        url_or_id="https://example.test/gpk-rf/art-131/2024-01-01",
    )
    assert result.confirmed is True
    assert result.confirmed_at == datetime.fromisoformat("2026-01-10T10:00:00+03:00")


def test_date_outside_range_returns_none(tmp_path: Path) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": [_confirmed_entry()]},
    )

    before = lookup("ГПК РФ", "131", date(2023, 12, 31), registry_path=registry_path)
    after = lookup("ГПК РФ", "131", date(2025, 1, 1), registry_path=registry_path)

    assert before is None
    assert after is None


def test_broken_record_raises_validation_error_not_silent_skip(tmp_path: Path) -> None:
    broken_entry = _confirmed_entry()
    broken_entry.pop("source")  # обязательный источник отсутствует
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": [broken_entry]},
    )

    with pytest.raises(ValidationError):
        load_registry(registry_path)

    with pytest.raises(ValidationError):
        lookup("ГПК РФ", "131", date(2024, 6, 1), registry_path=registry_path)


def test_unconfirmed_record_does_not_count_as_confirmation(tmp_path: Path) -> None:
    entry = _confirmed_entry()
    entry["confirmed"] = False
    entry["confirmed_at"] = None
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": [entry]},
    )

    result = lookup("ГПК РФ", "131", date(2024, 6, 1), registry_path=registry_path)

    assert result is None


def test_open_ended_effective_to_matches_on_or_after_start(tmp_path: Path) -> None:
    entry = _confirmed_entry()
    entry["effective_to"] = None
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": [entry]},
    )

    on_start = lookup("ГПК РФ", "131", date(2024, 1, 1), registry_path=registry_path)
    later = lookup("ГПК РФ", "131", date(2030, 5, 1), registry_path=registry_path)
    before = lookup("ГПК РФ", "131", date(2023, 12, 31), registry_path=registry_path)

    assert on_start is not None
    assert later is not None
    assert before is None


def test_confirmed_record_requires_confirmed_at() -> None:
    entry = _confirmed_entry()
    entry["confirmed_at"] = None

    with pytest.raises(ValidationError):
        NormEditionRecord.model_validate(entry)


def test_registry_rejects_effective_to_before_effective_from() -> None:
    entry = _confirmed_entry()
    entry["effective_from"] = "2024-05-01"
    entry["effective_to"] = "2024-04-01"

    with pytest.raises(ValidationError):
        NormEditionRecord.model_validate(entry)


def test_lookup_rejects_ambiguous_confirmed_matches() -> None:
    first = NormEditionRecord.model_validate(_confirmed_entry())
    second = NormEditionRecord.model_validate(
        {
            **_confirmed_entry(),
            "edition_label": "другая редакция",
            "source": {
                "name": "Гарант",
                "url_or_id": "https://example.test/gpk-rf/art-131/other",
            },
        }
    )
    registry = NormEditionRegistry(entries=[first, second])

    with pytest.raises(ValueError, match="multiple confirmed norm edition records match"):
        lookup("ГПК РФ", "131", date(2024, 6, 1), registry=registry)

def test_save_registry_writes_deterministic_json_with_newline(tmp_path: Path) -> None:
    registry_path = tmp_path / "registry.json"
    registry = NormEditionRegistry(entries=[NormEditionRecord.model_validate(_confirmed_entry())])

    saved = save_registry(registry, registry_path)

    assert saved == registry_path
    raw = registry_path.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert "\r\n" not in raw
    payload = json.loads(raw)
    assert list(payload.keys()) == ["schema_version", "entries"]
    assert list(payload["entries"][0].keys()) == [
        "code",
        "article",
        "edition_label",
        "effective_from",
        "effective_to",
        "source",
        "confirmed",
        "confirmed_at",
    ]


def test_register_edition_rejects_unconfirmed_record(tmp_path: Path) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": []},
    )
    entry = _confirmed_entry()
    entry["confirmed"] = False
    entry["confirmed_at"] = None
    record = NormEditionRecord.model_validate(entry)

    with pytest.raises(ValueError, match="not confirmed"):
        register_edition(record, registry_path=registry_path)

    loaded = load_registry(registry_path)
    assert loaded.entries == []


def test_register_edition_rejects_duplicate_code_article_effective_from(
    tmp_path: Path,
) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": [_confirmed_entry()]},
    )
    duplicate = NormEditionRecord.model_validate(_confirmed_entry())

    with pytest.raises(ValueError, match="duplicate"):
        register_edition(duplicate, registry_path=registry_path)

    loaded = load_registry(registry_path)
    assert len(loaded.entries) == 1


def test_register_edition_saves_and_can_be_looked_up(tmp_path: Path) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": []},
    )
    record = NormEditionRecord.model_validate(_confirmed_entry())

    updated = register_edition(record, registry_path=registry_path)

    assert len(updated.entries) == 1
    found = lookup("ГПК РФ", "131", date(2024, 6, 1), registry_path=registry_path)
    assert found is not None
    assert found.edition_label == "ред. от 01.01.2024"


def test_append_record_is_alias_for_register_edition(tmp_path: Path) -> None:
    registry_path = _write_registry(
        tmp_path / "registry.json",
        {"schema_version": 1, "entries": []},
    )
    record = NormEditionRecord.model_validate(_confirmed_entry())

    updated = append_record(record, registry_path=registry_path)

    assert len(updated.entries) == 1
    assert validate_registry(registry_path).entries[0].article == "131"
