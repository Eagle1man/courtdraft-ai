"""Официальные сведения о редакциях: API портала, парсер, реестр, LawRegistry."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.corpus.errors import CorpusError
from app.corpus.official import (
    API,
    OFFICIAL_ACTS,
    PortalClient,
    fetch_official_edition,
    parse_official_html,
    select_redaction_period,
)
from app.services.norm_editions import NormEditionRegistry, save_registry
from app.verification.laws import LawRegistry

HTML = """<!DOCTYPE html><html><body>
<p class="H">Статья 333<span class="W9">19</span>. Размеры государственной пошлины</p>
<p>1. По делам, рассматриваемым судами, государственная пошлина уплачивается в размерах.</p>
<p class="H">Статья 333<span class="W9">20</span>. Особенности уплаты</p>
<p>1. Особенности уплаты государственной пошлины при обращении в суды.</p>
</body></html>"""


def _payload(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def _redaction(
    redid: int,
    moment: str,
    caption: str,
    *,
    actual: bool = False,
    official: bool = True,
    completed: bool = True,
) -> dict[str, Any]:
    return {
        "redid": redid,
        "reddatetimed": f"{moment}T03:00:00",
        "reddate": moment.replace("-", ""),
        "redcaption": caption,
        "redofficial": official,
        "redcompleted": completed,
        "hascontent": True,
        "contentcomplete": True,
        "actual": actual,
        "redstatus": "актуальная" if actual else "недействующая",
    }


def _client_with_redactions(redactions: list[dict[str, Any]]) -> PortalClient:
    payload = _payload({"error": "", "redactions": redactions})
    return PortalClient(get=lambda url: payload, sleep=lambda value: None, min_delay=0)


class TestDottedArticleNumbers:
    def test_dotted_number_restored_and_split(self) -> None:
        articles = parse_official_html(HTML, code="НК")
        by_number = {article.number: article for article in articles}
        assert "333.19" in by_number
        assert "333.20" in by_number
        assert by_number["333.19"].title.startswith("Размеры государственной пошлины")
        assert "33319" not in by_number


class TestRedactionPeriod:
    def test_as_of_selects_latest_complete_official_not_future(self) -> None:
        redactions = [
            _redaction(1, "2024-08-08", "на 08.08.2024, недействующая"),
            _redaction(2, "2024-09-08", "на 08.09.2024, недействующая"),
            _redaction(3, "2025-01-01", "с 01.01.2025, недействующая"),
            _redaction(4, "2027-01-01", "на 01.01.2027, не вступившая в силу редакция"),
            {
                **_redaction(5, "2025-06-01", "актуальная"),
                "redstatus": "актуальная",
                "actual": True,
            },
        ]
        client = _client_with_redactions(redactions)
        period = select_redaction_period(
            client, "hash", OFFICIAL_ACTS["НК.2"], as_of=date(2024, 12, 31)
        )
        assert period.redaction["redid"] == 2
        assert period.effective_from == date(2024, 9, 8)
        assert period.effective_to == date(2024, 12, 31)

    def test_as_of_rejects_future_not_effective_redaction(self) -> None:
        redactions = [
            _redaction(1, "2025-01-01", "с 01.01.2025, актуальная", actual=True),
            _redaction(2, "2027-01-01", "на 01.01.2027, не вступившая в силу редакция"),
        ]
        client = _client_with_redactions(redactions)
        period = select_redaction_period(
            client, "hash", OFFICIAL_ACTS["ГК.1"], as_of=date(2027, 2, 1)
        )
        assert period.redaction["redid"] == 1
        assert period.effective_from == date(2025, 1, 1)
        assert period.effective_to == date(2026, 12, 31)

    def test_as_of_before_any_redaction_rejected(self) -> None:
        client = _client_with_redactions([_redaction(1, "2025-01-01", "актуальная", actual=True)])
        with pytest.raises(CorpusError, match="нет официальной редакции"):
            select_redaction_period(
                client, "hash", OFFICIAL_ACTS["ГК.1"], as_of=date(2020, 1, 1)
            )

    def test_as_of_ignores_incomplete_redaction(self) -> None:
        redactions = [
            _redaction(1, "2024-01-01", "актуальная", actual=True),
            _redaction(2, "2025-01-01", "битая", completed=False),
        ]
        client = _client_with_redactions(redactions)
        period = select_redaction_period(
            client, "hash", OFFICIAL_ACTS["ГПК"], as_of=date(2025, 6, 1)
        )
        assert period.redaction["redid"] == 1


class TestFetchOfficialEdition:
    def test_fetch_edition_builds_provenance_records(self) -> None:
        responses: list[dict[str, Any]] = [
            {
                "docs": [
                    {
                        "docid": 57056,
                        "dochash": "nk2hash",
                        "docpassing": "Кодекс Российской Федерации от 05.08.2000 № 117-ФЗ",
                    }
                ]
            },
            {
                "error": "",
                "redactions": [
                    _redaction(501259, "2026-11-30", "с 30.11.2026, актуальная", actual=True),
                    _redaction(501268, "2028-01-01", "на 01.01.2028, не вступившая в силу редакция"),
                ],
            },
            {"redtext": HTML},
        ]
        calls: list[str] = []

        def get(url: str) -> bytes:
            calls.append(url)
            return _payload(responses[len(calls) - 1])

        client = PortalClient(get=get, sleep=lambda value: None, min_delay=0)
        result = fetch_official_edition("НК.2", client=client)
        assert len(calls) == 3
        assert calls[0].startswith(API + "attrsearch/")
        assert "redactions/" in calls[1]
        assert "redtext" in calls[2]
        assert len(result.records) == 2
        record = result.records[0]
        assert record["code"] == "НК"
        assert record["article"] == "333.19"
        assert record["official"] is True
        assert record["edition"] == "с 30.11.2026, актуальная"
        assert record["effective_from"] == "2026-11-30"
        assert record["effective_to"] == "2027-12-31"
        assert record["source_url"].startswith("https://actual.pravo.gov.ru/")
        assert record["redid"] == 501259
        assert len(str(record["source_sha256"])) == 64
        assert record["source"]["locator"] == "redid:501259:art:333.19"

    def test_unknown_act_rejected(self) -> None:
        with pytest.raises(CorpusError, match="неизвестный акт"):
            fetch_official_edition("ЖК", client=PortalClient(get=lambda url: b"{}"))


class TestLawRegistryWithEditions:
    def _write_registry(self, path: Path, entries: list[dict[str, Any]]) -> Path:
        registry = NormEditionRegistry.model_validate({"schema_version": 1, "entries": entries})
        save_registry(registry, path)
        return path

    def _entry(
        self,
        *,
        code: str = "ГК",
        article: str = "807",
        start: str = "2024-01-01",
        end: str | None = "2025-12-31",
        confirmed: bool = True,
    ) -> dict[str, Any]:
        return {
            "code": code,
            "article": article,
            "edition_label": "официальная редакция",
            "effective_from": start,
            "effective_to": end,
            "source": {"name": "Официальный портал", "url_or_id": "https://actual.pravo.gov.ru/x"},
            "confirmed": confirmed,
            "confirmed_at": "2026-12-19T10:00:00+00:00" if confirmed else None,
        }

    def test_confirmed_registry_confirms_missing_norm_and_period(self, tmp_path: Path) -> None:
        reg_path = self._write_registry(tmp_path / "registry.json", [self._entry()])
        laws_dir = tmp_path / "laws"
        laws_dir.mkdir()
        registry = LawRegistry.load(laws_dir, editions_registry_path=reg_path)
        assert registry.contains("ГК", "807")
        norm = registry.norms["ГК"]["807"]
        assert norm.edition_verified is True
        assert norm.is_in_force(date(2024, 6, 1)) is True
        assert norm.is_in_force(date(2025, 12, 31)) is True
        assert norm.is_in_force(date(2026, 1, 1)) is False
        assert norm.is_in_force(date(2023, 12, 31)) is False

    def test_unconfirmed_registry_entry_ignored(self, tmp_path: Path) -> None:
        reg_path = self._write_registry(
            tmp_path / "registry.json", [self._entry(confirmed=False)]
        )
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)
        assert registry.contains("ГК", "807") is False

    def test_multiple_editions_give_multiple_ranges(self, tmp_path: Path) -> None:
        entries = [
            self._entry(start="2024-01-01", end="2024-12-31"),
            self._entry(start="2025-01-01", end=None),
        ]
        reg_path = self._write_registry(tmp_path / "registry.json", entries)
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)
        norm = registry.norms["ГК"]["807"]
        assert norm.edition_ranges == (
            (date(2024, 1, 1), date(2024, 12, 31)),
            (date(2025, 1, 1), None),
        )
        assert norm.is_in_force(date(2024, 6, 1)) is True
        assert norm.is_in_force(date(2030, 1, 1)) is True

    def test_registry_code_with_rf_suffix_and_unverified_corpus_overridden(
        self, tmp_path: Path
    ) -> None:
        laws_dir = tmp_path / "laws"
        laws_dir.mkdir()
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text(
            json.dumps(
                {
                    "code": "ГК",
                    "article": "395",
                    "title": "Ответственность",
                    "edition": "требует проверки редакции специалистом",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        reg_path = self._write_registry(
            tmp_path / "registry.json",
            [self._entry(code="ГК РФ", article="395", start="2024-01-01", end=None)],
        )
        registry = LawRegistry.load(
            laws_dir, corpus_path=corpus, editions_registry_path=reg_path
        )
        norm = registry.norms["ГК"]["395"]
        assert norm.edition_verified is True
        assert norm.is_in_force(date(2026, 12, 19)) is True

    def test_broken_registry_does_not_expand_trust(self, tmp_path: Path) -> None:
        reg_path = tmp_path / "registry.json"
        reg_path.write_text("{not json", encoding="utf-8")
        registry = LawRegistry.load(tmp_path / "laws", editions_registry_path=reg_path)
        assert registry.contains("ГК", "807") is False
