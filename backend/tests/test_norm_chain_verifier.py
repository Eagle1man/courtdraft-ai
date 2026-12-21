"""Unit-тесты norm_chain_verifier (п.16 ТЗ: редакция нормы по дате/цепочке).

Фокус: fail-closed верификация цепочки редакций. Модуль НЕ выбирает редакцию
по дате события и НЕ содержит логики "ближайшая редакция" — это фиксируется
как ограничение API (см. отчёт), а не обходится тестом.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.norm_chain_verifier import ChainAssessment, assess_chain, load_confirmations


def _valid_evidence(**overrides: object) -> dict[str, object]:
    """Полностью подтверждённая цепочка (минимум для verified=True)."""
    base: dict[str, object] = {
        "edition": "ред. от 01.01.2020, № 1-ФЗ",
        "effective_from": "2020-01-01",
        "effective_to": "2024-12-31",
        "basis_source_url": "https://example.test/law/1fz",
        "basis_source_sha256": "a" * 64,
        "boundaries": "ст. 333, п. 2 (только неустойка)",
        "verified_allowed": "yes",
    }
    base.update(overrides)
    return base


# --- 1/2. Интервал действия и границы ---


def test_valid_closed_interval_is_verified() -> None:
    """Действующая редакция с полным подтверждением -> verified (fail-closed пройден)."""
    result = assess_chain("st333", _valid_evidence())

    assert result.verified is True
    assert result.status == "verified"
    assert result.reasons == []
    assert result.missing == []
    assert result.article == "st333"


def test_open_interval_with_in_force_is_verified() -> None:
    """Открытый интервал (effective_to=None) допустим только при явном in_force."""
    result = assess_chain(
        "st333",
        _valid_evidence(effective_to="", in_force=True),
    )

    # Семантика кода: отсутствие effective_to НЕ считается missing, если in_force=True.
    assert result.verified is True
    assert result.status == "verified"
    assert "effective_to_or_in_force" not in result.missing


def test_open_interval_without_in_force_is_not_verified() -> None:
    """Открытый интервал без in_force -> fail-closed (дата/граница не подтверждена)."""
    result = assess_chain(
        "st333",
        _valid_evidence(effective_to="", in_force=False),
    )

    assert result.verified is False
    assert result.status == "date_unresolved"
    assert "effective_to_or_in_force" in result.missing


def test_boundary_effective_from_equals_effective_to_is_accepted() -> None:
    """Граница: effective_from == effective_to.

    Семантика кода: ошибка только при effective_to < effective_from (строго меньше).
    Равенство границ не помечается как invalid/inverted interval.
    """
    result = assess_chain(
        "st333",
        _valid_evidence(effective_from="2020-06-01", effective_to="2020-06-01"),
    )

    assert result.verified is True
    assert "effective_to_before_effective_from" not in result.reasons


def test_effective_to_before_effective_from_is_rejected() -> None:
    """Некорректный диапазон -> fail-closed (не verified), причина ясна.

    Проверяем суть: детектор выставляет код effective_to_before_effective_from;
    статус при этом определяется как edition_unverified (ошибка метаданных редакции,
    а не срок: date_unresolved ставится при reasons с категорией "date" для missing
    effective_to_or_in_force). Требование п.16 нарушено: verified=False.
    """
    result = assess_chain(
        "st333",
        _valid_evidence(effective_from="2024-01-01", effective_to="2020-01-01"),
    )

    assert result.verified is False
    assert "effective_to_before_effective_from" in result.reasons
    # Дефолтная категория ошибки (см. docstring): не "date_unresolved".
    assert result.status == "edition_unverified"


def test_monotonic_sequence_of_editions_is_accepted() -> None:
    """Несколько редакций в хронологическом порядке -> причина не фиксируется."""
    sequence = [
        {"effective_from": "2010-01-01"},
        {"effective_from": "2015-06-01"},
        {"effective_from": "2020-01-01"},
    ]
    result = assess_chain("st333", _valid_evidence(), sequence=sequence)

    assert result.verified is True
    assert "sequence_dates_non_monotonic" not in result.reasons


def test_non_monotonic_sequence_is_rejected_fail_closed() -> None:
    """Перекрытие/нарушение порядка дат в цепочке -> не verified, причина явная."""
    sequence = [
        {"effective_from": "2020-01-01"},
        {"effective_from": "2015-06-01"},  # раньше предыдущей — разрыв/перестановка
    ]
    result = assess_chain("st333", _valid_evidence(), sequence=sequence)

    assert result.verified is False
    assert "sequence_dates_non_monotonic" in result.reasons
    # Статус при date-причине должен оставаться fail-closed (не verified).
    assert result.status == "date_unresolved"


def test_sequence_gap_is_not_guessed_as_valid() -> None:
    """Разрыв между редакциями: модуль не угадывает действующую редакцию.

    Семантика кода: проверяется только монотонность дат sequence; сам по себе
    разрыв (2010 -> 2020 без промежуточной) не помечается отдельной причиной.
    Модуль также не принимает дату события и не выбирает "ближайшую" редакцию.
    """
    sequence = [
        {"effective_from": "2010-01-01"},
        {"effective_from": "2020-01-01"},
    ]
    result = assess_chain("st333", _valid_evidence(), sequence=sequence)

    # Фактическая семантика: монотонная последовательность допустима.
    assert "sequence_dates_non_monotonic" not in result.reasons
    assert result.verified is True


# --- 5. Целостность/подтверждение ---


def test_sha256_mismatch_invalid_format_is_rejected() -> None:
    """Несовпадение/невалидный sha256 (не 64 hex) -> отказ, не verified."""
    result = assess_chain("st333", _valid_evidence(basis_source_sha256="deadbeef"))

    assert result.verified is False
    assert "basis_source_sha256_invalid" in result.reasons
    assert result.status == "edition_unverified"


def test_missing_sha256_is_rejected() -> None:
    """Отсутствие sha256 источника -> fail-closed (missing)."""
    result = assess_chain("st333", _valid_evidence(basis_source_sha256=""))

    assert result.verified is False
    assert "basis_source_sha256" in result.missing


def test_missing_confirmation_verified_allowed_is_rejected() -> None:
    """Без явного подтверждения ревьюера verified не выдаётся."""
    result = assess_chain("st333", _valid_evidence(verified_allowed="no"))

    assert result.verified is False
    assert "verified_allowed_not_confirmed" in result.reasons


def test_verified_allowed_accepts_explicit_truthy_values() -> None:
    """Подтверждение принимается только в явных формах (y/yes/true/1)."""
    for value in ("y", "yes", "true", "1", " YES "):
        result = assess_chain("st333", _valid_evidence(verified_allowed=value))
        assert result.verified is True, f"expected verified for verified_allowed={value!r}"


# --- 6. Невалидный вход / fail-closed ---


def test_empty_chain_evidence_is_fail_closed() -> None:
    """Пустая цепочка/пустое evidence -> не verified, все обязательные поля missing."""
    result = assess_chain("st333", {})

    assert result.verified is False
    # Проверяем суть: missing effective_to_or_in_force приводит ровно к date_unresolved.
    assert result.status == "date_unresolved"
    assert "edition" in result.missing
    assert "effective_from" in result.missing
    assert "effective_to_or_in_force" in result.missing
    assert "basis_source_url" in result.missing
    assert "basis_source_sha256" in result.missing
    assert "boundaries" in result.missing
    assert "verified_allowed_not_confirmed" in result.reasons


def test_none_evidence_is_fail_closed() -> None:
    """None вместо evidence не должен приводить к исключению."""
    result = assess_chain("st333", None)

    assert isinstance(result, ChainAssessment)
    assert result.verified is False
    assert result.missing  # есть отсутствующие обязательные поля


def test_invalid_iso_effective_from_is_fail_closed() -> None:
    """Некорректный ISO в effective_from -> fail-closed, не верифицирован."""
    result = assess_chain("st333", _valid_evidence(effective_from="2020-13-40"))

    assert result.verified is False
    assert "effective_from_invalid_format" in result.reasons
    # Проверяем суть: статус date_unresolved назначается только при причинах,
    # относящихся к категории "date" (см. assess_chain). "effective_from_invalid_format"
    # маппится на категорию "format", поэтому итоговый статус = edition_unverified.
    # Требование п.16 соблюдено: не verified при невалидной дате.
    assert result.status == "edition_unverified"


def test_invalid_iso_effective_to_is_fail_closed() -> None:
    """Некорректный ISO в effective_to -> fail-closed, не верифицирован."""
    result = assess_chain("st333", _valid_evidence(effective_to="not-a-date"))

    assert result.verified is False
    assert "effective_to_invalid_format" in result.reasons
    # Проверяем суть: причина "effective_to_invalid_format" не относится к "date",
    # поэтому статус = edition_unverified (см. аналогичный кейс effective_from).
    # Требование п.16 соблюдено: не verified при невалидной дате.
    assert result.status == "edition_unverified"


def test_invalid_effective_from_format_like_text_is_fail_closed() -> None:
    """Текст вместо даты -> fail-closed без необработанного исключения."""
    result = assess_chain("st333", _valid_evidence(effective_from="01.01.2020"))

    assert result.verified is False
    assert "effective_from_invalid_format" in result.reasons


# --- 7. verified_allowed / флаги не True при неопределённости ---


def test_verified_allowed_unknown_value_is_not_treated_as_true() -> None:
    """Неизвестное значение verified_allowed не даёт verified=True."""
    for value in ("", "maybe", "unknown", "0", "false", "nope"):
        result = assess_chain("st333", _valid_evidence(verified_allowed=value))
        assert result.verified is False, f"must not verify for verified_allowed={value!r}"
        assert "verified_allowed_not_confirmed" in result.reasons


def test_partial_evidence_never_yields_verified() -> None:
    """Любая неопределённость (missing/reason) исключает verified=True."""
    result = assess_chain(
        "st333",
        _valid_evidence(edition="", basis_source_url=""),
    )

    assert result.verified is False
    assert result.status != "verified"
    assert "edition" in result.missing
    assert "basis_source_url" in result.missing


# --- 8. load_confirmations ---


def test_load_confirmations_missing_file_raises() -> None:
    """Отсутствующий файл подтверждений -> явная ошибка (не тихое подтверждение)."""
    missing = Path(r"C:\Users\diorl\AppData\Local\Temp\opencode\no_such_confirmations_9f3.json")
    with pytest.raises(FileNotFoundError):
        load_confirmations(missing)


def test_load_confirmations_broken_json_raises(tmp_path: Path) -> None:
    """Битый JSON -> явная ошибка, не пустое подтверждение."""
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        load_confirmations(bad)


def test_load_confirmations_articles_mapping(tmp_path: Path) -> None:
    """Корректный формат {"articles": {...}} загружается как mapping article->evidence."""
    good = tmp_path / "confirmations.json"
    payload = {
        "articles": {
            "st333": _valid_evidence(),
            "st395": _valid_evidence(edition="ред. 2"),
        }
    }
    good.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = load_confirmations(good)

    assert set(loaded.keys()) == {"st333", "st395"}
    assert loaded["st333"]["edition"] == _valid_evidence()["edition"]
    assert loaded["st395"]["edition"] == "ред. 2"


def test_load_confirmations_flat_mapping_filters_non_dict_values(tmp_path: Path) -> None:
    """Плоский mapping: берутся только dict-значения (невалидные записи отбрасываются)."""
    data = tmp_path / "flat.json"
    data.write_text(
        json.dumps({"st333": _valid_evidence(), "broken": "string", "also_bad": 1}),
        encoding="utf-8",
    )

    loaded = load_confirmations(data)

    assert list(loaded.keys()) == ["st333"]
    assert isinstance(loaded["st333"], dict)


def test_load_confirmations_invalid_root_type_raises(tmp_path: Path) -> None:
    """Невалидный корень (не mapping) -> ValueError, не тихое 'всё подтверждено'."""
    bad = tmp_path / "list.json"
    bad.write_text(json.dumps([1, 2, 3]), encoding="utf-8")

    with pytest.raises(ValueError, match="confirmations must be a mapping"):
        load_confirmations(bad)
