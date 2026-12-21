from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from urllib.parse import urlsplit

import pytest

from app.services.norm_editions import (
    DEFAULT_REGISTRY_PATH,
    NormEditionRecord,
    NormEditionRegistry,
    load_registry,
    lookup,
    validate_registry,
)

# Текущий подтверждённый набор кодов из официального API (реестр law_editions).
# Расширение на новый официальный код допустимо, но требует осознанного обновления теста.
ALLOWED_CODES: frozenset[str] = frozenset({"ГК", "ГПК", "НК", "СК"})

# Пилотные нормы из ТЗ/плана: должны присутствовать в подтверждённом реестре.
PILOT_NORMS: tuple[tuple[str, str], ...] = (
    ("ГК", "807"),
    ("ГК", "809"),
    ("ГК", "810"),
    ("ГК", "333"),
    ("ГК", "395"),
    ("ГПК", "131"),
    ("ГПК", "132"),
    ("ГПК", "333"),
    ("ГПК", "395"),
    ("НК", "333.19"),
    ("СК", "34"),
    ("СК", "38"),
    ("СК", "39"),
    ("СК", "80"),
    ("СК", "81"),
    ("СК", "119"),
)

OFFICIAL_HOST_SUFFIX = "pravo.gov.ru"
EXPECTED_OFFICIAL_HOST = "actual.pravo.gov.ru"
MIN_ENTRIES = 9000


def _norm_code(value: str) -> str:
    return " ".join(value.strip().upper().split())


def _norm_article(value: str) -> str:
    return " ".join(value.strip().split())


@pytest.fixture(scope="module")
def registry() -> NormEditionRegistry:
    return load_registry()


@pytest.fixture(scope="module")
def entries(registry: NormEditionRegistry) -> list[NormEditionRecord]:
    return registry.entries


def test_default_registry_path_points_to_law_editions_registry() -> None:
    assert DEFAULT_REGISTRY_PATH.name == "registry.json"
    assert DEFAULT_REGISTRY_PATH.parent.name == "law_editions"
    assert DEFAULT_REGISTRY_PATH.exists()


def test_registry_loads_and_validates_via_public_api() -> None:
    loaded = load_registry()
    validated = validate_registry()

    assert isinstance(loaded, NormEditionRegistry)
    assert isinstance(validated, NormEditionRegistry)
    assert loaded.schema_version == 1
    assert validated.schema_version == 1
    assert len(loaded.entries) == len(validated.entries)


def test_registry_schema_and_volume_are_consistent(entries: list[NormEditionRecord]) -> None:
    # Порог ловит случайную усечённую/пустую выгрузку, но не ломается при добавлении записей.
    assert len(entries) >= MIN_ENTRIES
    assert len({(_norm_code(e.code), _norm_article(e.article)) for e in entries}) > 0


def test_all_entries_are_confirmed_and_structurally_complete(
    entries: list[NormEditionRecord],
) -> None:
    for entry in entries:
        assert entry.confirmed is True
        assert entry.confirmed_at is not None
        assert isinstance(entry.confirmed_at, datetime)

        assert entry.code.strip()
        assert entry.article.strip()
        assert entry.edition_label.strip()
        assert isinstance(entry.effective_from, date)

        assert entry.source.name.strip()
        assert entry.source.url_or_id.strip()


def test_codes_are_only_known_official_set(entries: list[NormEditionRecord]) -> None:
    codes = {_norm_code(entry.code) for entry in entries}
    assert codes == ALLOWED_CODES


def test_source_urls_point_to_official_pravo_gov_ru(entries: list[NormEditionRecord]) -> None:
    names: set[str] = set()
    for entry in entries:
        url = entry.source.url_or_id.strip()
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()

        assert parts.scheme == "https"
        assert host == EXPECTED_OFFICIAL_HOST
        assert host == OFFICIAL_HOST_SUFFIX or host.endswith("." + OFFICIAL_HOST_SUFFIX)
        assert parts.path.startswith("/content/content.html")
        assert "hash=" in (parts.query + "#" + parts.fragment)

        names.add(entry.source.name.strip())

    # Фактический реестр собран одним официальным источником; пустых/разнородных имён нет.
    assert len(names) == 1
    name = next(iter(names))
    assert "actual.pravo.gov.ru" in name


def test_effective_dates_are_ordered_and_confirmed_at_is_timezone_aware(
    entries: list[NormEditionRecord],
) -> None:
    for entry in entries:
        if entry.effective_to is not None:
            assert entry.effective_to >= entry.effective_from
        assert entry.confirmed_at is not None
        # Все фактические отметки подтверждения приходят с явным timezone (UTC, суффикс Z).
        assert entry.confirmed_at.tzinfo is not None
        assert entry.confirmed_at.utcoffset() is not None


def test_no_duplicate_code_article_effective_from(entries: list[NormEditionRecord]) -> None:
    keys = [
        (_norm_code(entry.code), _norm_article(entry.article), entry.effective_from.isoformat())
        for entry in entries
    ]
    duplicates = [key for key, count in Counter(keys).items() if count > 1]
    assert duplicates == []


def test_no_overlapping_effective_periods_for_same_article(
    entries: list[NormEditionRecord],
) -> None:
    by_article: dict[tuple[str, str], list[NormEditionRecord]] = {}
    for entry in entries:
        by_article.setdefault((_norm_code(entry.code), _norm_article(entry.article)), []).append(
            entry
        )

    overlaps: list[tuple[str, str, str, str, str, str]] = []
    for (code, article), records in by_article.items():
        ordered = sorted(records, key=lambda item: (item.effective_from, item.effective_to or date.max))
        for left, right in zip(ordered, ordered[1:], strict=False):
            left_end = left.effective_to or date.max
            right_end = right.effective_to or date.max
            if left.effective_from <= right_end and right.effective_from <= left_end:
                overlaps.append(
                    (
                        code,
                        article,
                        left.effective_from.isoformat(),
                        (left.effective_to.isoformat() if left.effective_to else "open"),
                        right.effective_from.isoformat(),
                        (right.effective_to.isoformat() if right.effective_to else "open"),
                    )
                )

    assert overlaps == []


def test_each_code_has_nonzero_unique_articles(entries: list[NormEditionRecord]) -> None:
    by_code: dict[str, set[str]] = {}
    for entry in entries:
        by_code.setdefault(_norm_code(entry.code), set()).add(_norm_article(entry.article))

    assert set(by_code) == ALLOWED_CODES
    for code in ALLOWED_CODES:
        assert len(by_code[code]) > 0


def test_pilot_norms_are_present(entries: list[NormEditionRecord]) -> None:
    present = {(_norm_code(entry.code), _norm_article(entry.article)) for entry in entries}
    missing = [pilot for pilot in PILOT_NORMS if pilot not in present]
    assert missing == []


def test_pilot_norms_resolve_through_public_lookup(
    registry: NormEditionRegistry,
) -> None:
    # Берём дату из фактической записи пилотной нормы: покрытие не обязано быть непрерывным.
    for code, article in PILOT_NORMS:
        matches = [
            entry
            for entry in registry.entries
            if _norm_code(entry.code) == _norm_code(code)
            and _norm_article(entry.article) == _norm_article(article)
        ]
        assert matches, f"pilot norm missing from registry: {code} {article}"

        probe = matches[0]
        probe_date = probe.effective_from
        found = lookup(code, article, probe_date, registry=registry)
        assert found is not None, f"pilot norm not resolved: {code} {article} on {probe_date}"
        assert found.confirmed is True
        assert _norm_code(found.code) == _norm_code(code)
        assert _norm_article(found.article) == _norm_article(article)
        assert found.matches(code=code, article=article, on_date=probe_date)


def test_effective_to_is_absent_only_for_open_ended_entries(
    entries: list[NormEditionRecord],
) -> None:
    with_end = [entry for entry in entries if entry.effective_to is not None]
    without_end = [entry for entry in entries if entry.effective_to is None]

    # Фактическое состояние на 2026-12-19: есть и закрытые, и открытые периоды.
    assert with_end
    assert without_end
    assert len(with_end) + len(without_end) == len(entries)
