"""Краевые случаи официальных редакций: периоды, реестр, кэш, fail-closed."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from app.services.norm_editions import (
    NormEditionRecord,
    NormEditionRegistry,
    load_registry,
    save_registry,
)
from app.verification.laws import LawRegistry


def _write_registry(path: Path, entries: list[dict[str, object]]) -> Path:
    registry = NormEditionRegistry.model_validate({"schema_version": 1, "entries": entries})
    save_registry(registry, path)
    return path


def _entry(
    *,
    code: str = "ГК",
    article: str = "395",
    start: str = "2024-01-01",
    end: str | None = "2024-12-31",
    confirmed: bool = True,
    label: str = "официальная редакция",
) -> dict[str, object]:
    return {
        "code": code,
        "article": article,
        "edition_label": label,
        "effective_from": start,
        "effective_to": end,
        "source": {"name": "Официальный портал", "url_or_id": "https://actual.pravo.gov.ru/x"},
        "confirmed": confirmed,
        "confirmed_at": "2026-12-19T10:00:00+00:00" if confirmed else None,
    }


class TestEditionPeriods:
    def test_gap_between_periods_is_not_confirmed(self, tmp_path: Path) -> None:
        reg_path = _write_registry(
            tmp_path / "registry.json",
            [
                _entry(start="2020-01-01", end="2020-12-31"),
                _entry(start="2022-01-01", end=None),
            ],
        )
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)

        norm = registry.norms["ГК"]["395"]
        assert norm.is_in_force(date(2020, 6, 1)) is True
        assert norm.is_in_force(date(2021, 6, 1)) is False  # разрыв между периодами
        assert norm.is_in_force(date(2023, 1, 1)) is True

        reason = registry.missing("ГК", "395", date(2021, 6, 1))
        assert "не действует на 2021-06-01" in reason
        assert "подтверждённые периоды" in reason
        assert "2020-01-01" in reason
        assert "None" not in reason

    def test_date_before_first_period_is_not_confirmed(self, tmp_path: Path) -> None:
        reg_path = _write_registry(
            tmp_path / "registry.json",
            [_entry(start="2024-01-01", end="2024-12-31")],
        )
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)

        assert registry.contains("ГК", "395") is True
        assert registry.in_force("ГК", "395", date(2023, 12, 31)) is False
        assert registry.in_force("ГК", "395", date(2024, 1, 1)) is True

    def test_open_ended_period_has_no_upper_bound(self, tmp_path: Path) -> None:
        reg_path = _write_registry(
            tmp_path / "registry.json",
            [_entry(start="2024-09-01", end=None)],
        )
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)

        assert registry.in_force("ГК", "395", date(2024, 8, 31)) is False
        assert registry.in_force("ГК", "395", date(2024, 9, 1)) is True
        assert registry.in_force("ГК", "395", date(2035, 1, 1)) is True

    def test_partially_invalid_registry_fails_closed(self, tmp_path: Path) -> None:
        reg_path = tmp_path / "registry.json"
        reg_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "entries": [
                        _entry(article="1"),
                        {  # битая запись: нет source и confirmed_at при confirmed=true
                            "code": "ГК",
                            "article": "2",
                            "edition_label": "битая",
                            "effective_from": "2024-01-01",
                            "effective_to": None,
                            "confirmed": True,
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)

        # Целый реестр не применяется: частично валидный файл не расширяет доверие.
        assert registry.contains("ГК", "1") is False
        assert registry.contains("ГК", "2") is False

    def test_manual_law_is_overridden_by_confirmed_registry_ranges(self, tmp_path: Path) -> None:
        laws_dir = tmp_path / "laws"
        laws_dir.mkdir()
        # FILE_CODES: gkk.json -> ГК
        (laws_dir / "gkk.json").write_text(
            json.dumps(
                {
                    "code": "ГК",
                    "name": "Тест",
                    "articles": [
                        {
                            "article": "395",
                            "title": "Ответственность за неисполнение денежного обязательства",
                            "valid_from": "1995-01-01",
                            "valid_to": None,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        reg_path = _write_registry(
            tmp_path / "registry.json",
            [_entry(code="ГК РФ", article="395", start="2024-01-01", end="2024-12-31")],
        )

        registry = LawRegistry.load(laws_dir, editions_registry_path=reg_path)
        norm = registry.norms["ГК"]["395"]

        assert norm.title == "Ответственность за неисполнение денежного обязательства"
        assert norm.edition_verified is True
        assert norm.is_in_force(date(2024, 6, 1)) is True
        # Реестр подтверждает только 2024 год: дата вне периода не подтверждена.
        assert norm.is_in_force(date(2025, 6, 1)) is False

    def test_load_registry_cache_refreshes_after_atomic_replacement(self, tmp_path: Path) -> None:
        reg_path = tmp_path / "registry.json"
        _write_registry(reg_path, [_entry(article="100", start="2024-01-01", end="2024-12-31")])
        first = load_registry(reg_path)
        assert {e.article for e in first.entries} == {"100"}

        # Атомарная замена как в save_registry: новый набор должен стать видимым.
        replacement = NormEditionRegistry(
            entries=[NormEditionRecord.model_validate(_entry(article="200", start="2025-01-01", end=None))]
        )
        save_registry(replacement, reg_path)
        second = load_registry(reg_path)

        assert {e.article for e in second.entries} == {"200"}

    def test_empty_corpus_file_does_not_break_loading(self, tmp_path: Path) -> None:
        laws_dir = tmp_path / "laws"
        laws_dir.mkdir()
        (laws_dir / "gkk.json").write_text(
            json.dumps(
                {
                    "code": "ГК",
                    "name": "Тест",
                    "articles": [{"article": "309", "title": "Общие положения"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text("", encoding="utf-8")

        registry = LawRegistry.load(laws_dir, corpus_path=corpus)

        assert registry.contains("ГК", "309") is True
        assert len(registry.norms.get("ГК", {})) == 1

    def test_overlapping_confirmed_periods_are_not_ambiguous_for_in_force(self, tmp_path: Path) -> None:
        reg_path = _write_registry(
            tmp_path / "registry.json",
            [
                _entry(start="2024-01-01", end="2024-12-31", label="ред. 1"),
                _entry(start="2024-06-01", end=None, label="ред. 2"),
            ],
        )
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)
        norm = registry.norms["ГК"]["395"]

        # Перекрытие данных не должно ломать проверку: дата покрыта подтверждённым периодом.
        assert norm.is_in_force(date(2024, 7, 1)) is True
        assert norm.is_in_force(date(2025, 1, 1)) is True
        assert norm.edition == "ред. 2"


class TestCorpusPrecedence:
    def _corpus_line(self, *, edition: str, title: str) -> str:
        return (
            json.dumps(
                {
                    "code": "ГК",
                    "article": "395",
                    "title": title,
                    "edition": edition,
                    "source_url": "https://actual.pravo.gov.ru/x",
                },
                ensure_ascii=False,
            )
            + "\n"
        )

    def test_official_verified_corpus_record_replaces_unverified_first(self, tmp_path: Path) -> None:
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text(
            self._corpus_line(
                edition="Локальная выгрузка (ГАРАНТ), требует проверки редакции специалистом",
                title="Старый заголовок",
            )
            + self._corpus_line(
                edition="с 23.10.2026, актуальная",
                title="Ответственность за неисполнение денежного обязательства",
            ),
            encoding="utf-8",
        )

        registry = LawRegistry.load(tmp_path / "laws", corpus_path=corpus)

        norm = registry.norms["ГК"]["395"]
        assert norm.edition_verified is True
        assert norm.edition == "с 23.10.2026, актуальная"
        assert norm.title == "Ответственность за неисполнение денежного обязательства"

    def test_verified_manual_record_is_not_overridden_by_corpus(self, tmp_path: Path) -> None:
        laws_dir = tmp_path / "laws"
        laws_dir.mkdir()
        (laws_dir / "gkk.json").write_text(
            json.dumps(
                {
                    "code": "ГК",
                    "name": "Тест",
                    "articles": [{"article": "395", "title": "Ручная проверенная запись"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text(
            self._corpus_line(
                edition="с 23.10.2026, актуальная",
                title="Из корпуса",
            ),
            encoding="utf-8",
        )

        registry = LawRegistry.load(laws_dir, corpus_path=corpus)

        norm = registry.norms["ГК"]["395"]
        assert norm.edition_verified is True
        assert norm.title == "Ручная проверенная запись"

    def test_two_unverified_corpus_records_keep_first(self, tmp_path: Path) -> None:
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text(
            self._corpus_line(edition="требует проверки 1", title="Первый")
            + self._corpus_line(edition="требует проверки 2", title="Второй"),
            encoding="utf-8",
        )

        registry = LawRegistry.load(tmp_path / "laws", corpus_path=corpus)

        norm = registry.norms["ГК"]["395"]
        assert norm.edition_verified is False
        assert norm.title == "Первый"
