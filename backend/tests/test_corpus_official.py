"""Официальный загрузчик кодексов: только API, только актуальная редакция."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.corpus.errors import CorpusError
from app.corpus.official import (
    API,
    CODES,
    PortalClient,
    check_url,
    fetch_codes,
    find_document,
    parse_official_html,
    select_redaction,
)

HTML = """<!DOCTYPE html><html><body>
<p class="H">Статья 105. Убийство</p>
<p>1. Убийство, то есть умышленное причинение смерти другому человеку, наказывается.</p>
<p><span class="mark">(в ред. Федерального закона от 01.01.2020 № 1-ФЗ)</span></p>
<p class="H">Статья 106. Убийство матерью новорожденного ребенка</p>
<p>Убийство матерью новорожденного ребенка наказывается лишением свободы.</p>
</body></html>"""


def _payload(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


class TestUrlGuard:
    def test_foreign_host_rejected(self) -> None:
        with pytest.raises(CorpusError, match="чужому хосту"):
            check_url("http://evil.example/api/ebpi/redtext")

    def test_non_api_path_rejected(self) -> None:
        with pytest.raises(CorpusError, match="вне API-пути"):
            check_url(API + "../private")

    def test_scheme_rejected(self) -> None:
        with pytest.raises(CorpusError, match="недопустимая схема"):
            check_url("file:///etc/passwd")


class TestPortalClient:
    def test_rate_limit_and_request_cap(self) -> None:
        waits: list[float] = []
        client = PortalClient(
            get=lambda url: _payload({"ok": True}),
            sleep=waits.append,
            min_delay=1.0,
            max_requests=2,
        )
        client.json(API + "card/?bpa=ebpi")
        client.json(API + "card/?bpa=ebpi")
        assert len(waits) == 1
        with pytest.raises(CorpusError, match="лимит запросов"):
            client.json(API + "card/?bpa=ebpi")

    def test_bad_json_rejected(self) -> None:
        client = PortalClient(get=lambda url: b"not json", sleep=lambda value: None)
        with pytest.raises(CorpusError, match="не JSON"):
            client.json(API + "card/?bpa=ebpi")


class TestDocumentLookup:
    def test_selects_codex_not_amendment(self) -> None:
        payload = {
            "docs": [
                {
                    "docid": 1,
                    "dochash": "a",
                    "docpassing": "Федеральный закон от 01.01.2020 № 63-ФЗ",
                },
                {
                    "docid": 2,
                    "dochash": "b",
                    "docpassing": "Кодекс Российской Федерации от 13.06.1996 № 63-ФЗ",
                },
            ]
        }
        client = PortalClient(get=lambda url: _payload(payload), sleep=lambda value: None)
        assert find_document(client, CODES["УК"]) == (2, "b")

    def test_ambiguous_document_rejected(self) -> None:
        doc = {
            "docid": 1,
            "dochash": "a",
            "docpassing": "Кодекс Российской Федерации от 13.06.1996 № 63-ФЗ",
        }
        client = PortalClient(
            get=lambda url: _payload({"docs": [doc, doc]}), sleep=lambda value: None
        )
        from app.corpus.official import CODES

        with pytest.raises(CorpusError, match="ровно один"):
            find_document(client, CODES["УК"])


class TestRedaction:
    def _client(self, payload: dict[str, Any]) -> PortalClient:
        return PortalClient(get=lambda url: _payload(payload), sleep=lambda value: None)

    def test_current_official_selected(self) -> None:
        from app.corpus.official import CODES

        payload = {
            "error": "",
            "redactions": [
                {
                    "redid": 1,
                    "reddate": "19960613",
                    "reddatetimed": "1996-06-13T00:00:00",
                    "redcaption": "исходная",
                    "redofficial": True,
                    "redcompleted": True,
                    "hascontent": True,
                    "contentcomplete": True,
                    "actual": False,
                    "redstatus": "недействующая",
                },
                {
                    "redid": 2,
                    "reddate": "20260815",
                    "reddatetimed": "2026-08-15T03:00:00",
                    "redcaption": "актуальная",
                    "redofficial": True,
                    "redcompleted": True,
                    "hascontent": True,
                    "contentcomplete": True,
                    "actual": True,
                    "redstatus": "актуальная",
                },
            ],
        }
        chosen = select_redaction(self._client(payload), "hash", CODES["УК"])
        assert chosen["redid"] == 2

    def test_incomplete_redaction_rejected(self) -> None:
        from app.corpus.official import CODES

        payload = {
            "redactions": [
                {
                    "redid": 2,
                    "redofficial": True,
                    "redcompleted": False,
                    "hascontent": True,
                    "contentcomplete": True,
                    "actual": True,
                    "redstatus": "актуальная",
                }
            ]
        }
        with pytest.raises(CorpusError, match="не официальная или неполная"):
            select_redaction(self._client(payload), "hash", CODES["УК"])

    def test_no_current_redaction_rejected(self) -> None:
        from app.corpus.official import CODES

        with pytest.raises(CorpusError, match="актуальных редакций 0"):
            select_redaction(self._client({"redactions": []}), "hash", CODES["УК"])


class TestHtmlParsing:
    def test_editorial_notes_removed(self) -> None:
        articles = parse_official_html(HTML, code="УК")
        assert [item.number for item in articles] == ["105", "106"]
        assert "в ред." not in articles[0].text
        assert "Убийство" in articles[0].title


class TestFetchCodes:
    def test_end_to_end(self) -> None:
        responses: list[dict[str, Any]] = [
            {
                "docs": [
                    {
                        "docid": 31864,
                        "dochash": "hash1",
                        "docpassing": "Кодекс Российской Федерации от 13.06.1996 № 63-ФЗ",
                    }
                ]
            },
            {
                "error": "",
                "redactions": [
                    {
                        "redid": 496140,
                        "reddatetimed": "2026-08-15T03:00:00",
                        "redcaption": "актуальная",
                        "redofficial": True,
                        "redcompleted": True,
                        "hascontent": True,
                        "contentcomplete": True,
                        "actual": True,
                        "redstatus": "актуальная",
                    }
                ],
            },
            {"redtext": HTML},
        ]
        calls: list[str] = []

        def get(url: str) -> bytes:
            calls.append(url)
            return _payload(responses[len(calls) - 1])

        client = PortalClient(get=get, sleep=lambda value: None, min_delay=0)
        result = fetch_codes(("УК",), client=client)
        assert len(result.records) == 2
        assert result.records[0]["effective_from"] == "2026-08-15"
        assert result.records[0]["edition"] == "актуальная"
        assert result.records[0]["source_sha256"]
        assert result.documents[0].document_hash == "hash1"
        assert len(calls) == 3

    def test_unknown_code_rejected(self) -> None:
        with pytest.raises(CorpusError, match="неподдерживаемые кодексы"):
            fetch_codes(("ГК",), client=PortalClient(get=lambda url: b"{}"))
