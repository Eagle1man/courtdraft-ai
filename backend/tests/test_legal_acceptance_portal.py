"""Локальный портал юридической приёмки реестра редакций норм."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from scripts.legal_acceptance_portal import (
    ACCESS_CODE_ALPHABET,
    ACCESS_CODE_LENGTH,
    CHECKLIST,
    CHECKLIST_IDS,
    DEFAULT_REGISTRY_PATH,
    MAX_BODY_BYTES,
    MAX_UNLOCK_ATTEMPTS,
    PORTAL_VERSION,
    AcceptanceState,
    create_server,
)

TEST_TOKEN = "test-token-1234567890"


def _entry(
    code: str,
    article: str,
    start: str,
    *,
    label: str = "с 01.01.2026, актуальная",
    end: str | None = None,
    confirmed: bool = True,
) -> dict[str, Any]:
    return {
        "code": code,
        "article": article,
        "edition_label": label,
        "effective_from": start,
        "effective_to": end,
        "source": {
            "name": "Официальный интернет-портал правовой информации "
            "(actual.pravo.gov.ru, API /api/ebpi/)",
            "url_or_id": (
                f"https://actual.pravo.gov.ru/content/content.html#hash={'a' * 64}&bpa=ebpi&redid=1"
            ),
        },
        "confirmed": confirmed,
        "confirmed_at": "2026-12-19T12:00:00Z" if confirmed else None,
    }


def _write_registry(path: Path) -> Path:
    payload = {
        "schema_version": 1,
        "entries": [
            _entry(
                "ГК",
                "807",
                "2025-01-12",
                label="на 12.01.2025, недействующая",
                end="2025-07-06",
            ),
            _entry("ГК", "807", "2026-06-10", label="с 10.06.2026, актуальная"),
            _entry(
                "ГПК", "131", "2026-01-01", label="на 01.01.2026, недействующая", end="2026-03-23"
            ),
            _entry("ГПК", "131", "2026-09-01", label="с 01.09.2026, актуальная"),
            _entry("ГК", "99999", "2026-01-01", confirmed=False),
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class _Portal:
    server: Any
    base: str
    registry: Path
    acceptance_dir: Path
    sha: str
    access_code: str | None = None

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        body: Any = None,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        data: bytes | None
        if raw_body is not None:
            data = raw_body
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        else:
            data = None
        req_headers = {"Accept": "application/json"}
        if data is not None:
            req_headers["Content-Type"] = "application/json"
        if headers:
            req_headers.update(headers)
        request = Request(self.base + path, data=data, headers=req_headers, method=method)
        try:
            with urlopen(request, timeout=5) as response:
                return (
                    response.status,
                    {k.lower(): v for k, v in response.headers.items()},
                    response.read(),
                )
        except HTTPError as error:
            return (
                error.code,
                {k.lower(): v for k, v in error.headers.items()},
                error.read(),
            )

    def json(
        self,
        path: str,
        *,
        method: str = "GET",
        body: Any = None,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, Any, dict[str, str]]:
        status, resp_headers, raw = self.request(
            path, method=method, body=body, headers=headers, raw_body=raw_body
        )
        return status, json.loads(raw.decode("utf-8")), resp_headers


@pytest.fixture()
def portal(tmp_path: Path) -> Iterator[_Portal]:
    registry = _write_registry(tmp_path / "registry.json")
    acceptance_dir = tmp_path / "acceptance"
    server = create_server(
        registry_path=registry,
        acceptance_dir=acceptance_dir,
        host="127.0.0.1",
        port=0,
        token=TEST_TOKEN,
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    raw_host, port = server.server_address[:2]
    host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
    try:
        yield _Portal(
            server=server,
            base=f"http://{host}:{port}",
            registry=registry,
            acceptance_dir=acceptance_dir,
            sha=_sha(registry),
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def network_portal(tmp_path: Path) -> Iterator[_Portal]:
    """Портал, открытый для телефона в локальной сети (вход по коду)."""
    registry = _write_registry(tmp_path / "registry.json")
    acceptance_dir = tmp_path / "acceptance"
    access_code = "TESTCODE"
    server = create_server(
        registry_path=registry,
        acceptance_dir=acceptance_dir,
        host="0.0.0.0",
        port=0,
        token=TEST_TOKEN,
        access_code=access_code,
        allow_network=True,
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    _host, port = server.server_address[:2]
    try:
        yield _Portal(
            server=server,
            base=f"http://127.0.0.1:{port}",
            registry=registry,
            acceptance_dir=acceptance_dir,
            sha=_sha(registry),
            access_code=access_code,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _payload(sha: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "decision": "accepted",
        "registry_sha256": sha,
        "full_name": "Иванов Иван Иванович",
        "role": "Адвокат, уполномоченное лицо заказчика",
        "decision_date": date.today().isoformat(),
        "scope": "Пилотные дела по нормам ГК и ГПК",
        "conditions": "Ограничения пакета приёмки приняты",
        "remarks": "",
        "checklist": dict.fromkeys(CHECKLIST_IDS, True),
        "confirm": True,
        "signature_kind": "simple_local_typed",
    }
    payload.update(overrides)
    return payload


def _post(
    portal: _Portal,
    payload: Any,
    *,
    token: str | None = TEST_TOKEN,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    req_headers = dict(headers or {})
    if token is not None:
        req_headers["X-Acceptance-Token"] = token
    return portal.json("/api/acceptance", method="POST", body=payload, headers=req_headers)


class TestStaticAndSummary:
    def test_index_and_assets_served_with_csp_and_token(self, portal: _Portal) -> None:
        status, headers, raw = portal.request("/")
        assert status == 200
        assert headers["content-type"].startswith("text/html")
        assert "script-src 'self'" in headers["content-security-policy"]
        assert headers["x-frame-options"] == "DENY"
        assert headers["cache-control"] == "no-store"
        text = raw.decode("utf-8")
        assert f'name="acceptance-token" content="{TEST_TOKEN}"' in text
        assert "__ACCEPTANCE_TOKEN__" not in text
        assert "/app.js" in text and "/styles.css" in text
        assert "Чек-лист и подпись" in text

        for asset, content_type in (
            ("/app.js", "text/javascript"),
            ("/styles.css", "text/css"),
        ):
            status, headers, raw = portal.request(asset)
            assert status == 200
            assert headers["content-type"].startswith(content_type)
            assert raw

    def test_summary_contains_registry_metadata_and_pilot_norms(self, portal: _Portal) -> None:
        status, data, _headers = portal.json("/api/summary")
        assert status == 200
        assert data["entries"] == 5
        assert data["confirmed"] == 4
        assert data["unconfirmed"] == 1
        assert data["unique_norms"] == 3
        assert data["sha256"] == portal.sha
        assert data["registry_sha256"] == portal.sha
        assert data["by_code"] == {"ГК": 3, "ГПК": 2}
        assert data["today"] == date.today().isoformat()
        assert data["portal_version"] == PORTAL_VERSION
        assert len(data["checklist"]) == len(CHECKLIST) == 10
        assert [item["id"] for item in data["checklist"]] == list(CHECKLIST_IDS)
        assert data["decisions"]
        assert data["latest"] is None
        gk807 = next(
            item
            for item in data["pilot_norms"]
            if item["code"] == "ГК" and item["article"] == "807"
        )
        assert len(gk807["entries"]) == 2
        assert gk807["entries"][0]["effective_from"] == "2025-01-12"
        assert gk807["entries"][1]["source_url"].startswith("https://actual.pravo.gov.ru/")
        missing = next(
            item
            for item in data["pilot_norms"]
            if item["code"] == "НК" and item["article"] == "333.19"
        )
        assert missing["entries"] == []

    def test_real_registry_matches_known_control_numbers(self, tmp_path: Path) -> None:
        if not DEFAULT_REGISTRY_PATH.is_file():
            pytest.skip("реестр проекта отсутствует")
        state = AcceptanceState(
            registry_path=DEFAULT_REGISTRY_PATH,
            acceptance_dir=tmp_path / "acceptance",
            token="x",
        )
        summary = state.summary()
        assert summary["entries"] == 9004
        assert summary["confirmed"] == 9004
        assert summary["unconfirmed"] == 0
        assert summary["unique_norms"] == 3134
        assert summary["sha256"] == _sha(DEFAULT_REGISTRY_PATH)
        assert summary["by_code"] == {"ГК": 4802, "ГПК": 1465, "НК": 2218, "СК": 519}
        gk807 = next(
            item
            for item in summary["pilot_norms"]
            if item["code"] == "ГК" and item["article"] == "807"
        )
        assert len(gk807["entries"]) == 3
        assert all(item["confirmed"] for item in gk807["entries"])
        assert all(
            item["source_url"].startswith("https://actual.pravo.gov.ru/")
            for item in gk807["entries"]
        )
        nk = next(
            item
            for item in summary["pilot_norms"]
            if item["code"] == "НК" and item["article"] == "333.19"
        )
        assert len(nk["entries"]) == 3

    def test_unknown_paths_return_404_json(self, portal: _Portal) -> None:
        status, data, _headers = portal.json("/not-found")
        assert status == 404
        assert "error" in data
        status, data, _headers = portal.json("/api/acceptance/../../etc/passwd")
        assert status == 404
        status, data, _headers = portal.json("/api/acceptance/act-20260101-000000-zzzzzz")
        assert status == 404
        assert "error" in data


class TestRegistrySearch:
    def test_filter_by_code_and_article(self, portal: _Portal) -> None:
        query = urlencode({"code": "ГК", "article": "807"})
        status, data, _headers = portal.json(f"/api/registry?{query}")
        assert status == 200
        assert data["total"] == 2
        assert data["page"] == 1
        assert data["total_pages"] == 1
        assert {item["article"] for item in data["items"]} == {"807"}
        assert data["items"][0]["source_url"].startswith("https://actual.pravo.gov.ru/")
        assert "text" not in data["items"][0]
        assert data["codes"] == ["ГК", "ГПК"]

    def test_pagination_and_page_size_clamp(self, portal: _Portal) -> None:
        query = urlencode({"page": 2, "page_size": 2})
        status, data, _headers = portal.json(f"/api/registry?{query}")
        assert status == 200
        assert data["total"] == 5
        assert data["page"] == 2
        assert data["page_size"] == 2
        assert data["total_pages"] == 3
        assert len(data["items"]) == 2

        query = urlencode({"page": 999, "page_size": 1000})
        status, data, _headers = portal.json(f"/api/registry?{query}")
        assert status == 200
        assert data["page_size"] == 100
        assert data["page"] == data["total_pages"] == 1
        assert len(data["items"]) == 5

    def test_bad_pagination_is_400(self, portal: _Portal) -> None:
        status, data, _headers = portal.json("/api/registry?page=abc")
        assert status == 400
        assert "error" in data


class TestAcceptanceSigning:
    def test_token_required(self, portal: _Portal) -> None:
        payload = _payload(portal.sha)
        status, data, _headers = _post(portal, payload, token=None)
        assert status == 403
        assert "токен" in data["error"].lower()
        status, data, _headers = _post(portal, payload, token="wrong")
        assert status == 403
        assert not portal.acceptance_dir.exists()

    def test_submit_accepted_creates_json_and_markdown(self, portal: _Portal) -> None:
        status, data, _headers = _post(portal, _payload(portal.sha))
        assert status == 201, data
        assert data["ok"] is True
        act_id = data["id"]
        assert act_id.startswith("act-")
        assert data["decision"] == "accepted"
        record = data["record"]
        assert record["schema_version"] == 1
        assert record["id"] == act_id
        assert record["full_name"] == "Иванов Иван Иванович"
        assert record["decision_label"] == "Принять реестр (для пилотных дел)"
        assert record["registry"]["sha256"] == portal.sha
        assert record["registry"]["entries"] == 5
        assert record["signature"]["is_qualified_electronic_signature"] is False
        assert all(item["checked"] is True for item in record["checklist"])

        json_path = portal.acceptance_dir / f"{act_id}.json"
        md_path = portal.acceptance_dir / f"{act_id}.md"
        assert json_path.is_file() and md_path.is_file()
        assert json.loads(json_path.read_text(encoding="utf-8"))["id"] == act_id
        markdown = md_path.read_text(encoding="utf-8")
        assert markdown.startswith("# Акт юридической приёмки")
        assert "Иванов Иван Иванович" in markdown
        assert portal.sha in markdown
        assert "| 1 | Реестр получен и идентифицирован | да |" in markdown
        assert "не является\nюридическим заключением" in markdown or "не является" in markdown

        status, latest, _headers = portal.json("/api/acceptance/latest")
        assert status == 200
        assert latest["record"]["id"] == act_id

        status, record_resp, _headers = portal.json(f"/api/acceptance/{act_id}")
        assert status == 200
        assert record_resp["id"] == act_id

        status, headers, raw = portal.request(f"/api/acceptance/{act_id}/md")
        assert status == 200
        assert headers["content-type"].startswith("text/markdown")
        assert "attachment" in headers["content-disposition"]
        assert raw.decode("utf-8") == markdown

    def test_repeat_signing_keeps_history_and_updates_latest(self, portal: _Portal) -> None:
        status, first, _headers = _post(portal, _payload(portal.sha))
        assert status == 201
        second_payload = _payload(
            portal.sha,
            decision="accepted_with_remarks",
            remarks="Проверить спорную редакцию по конкретному делу.",
        )
        status, second, _headers = _post(portal, second_payload)
        assert status == 201
        assert second["id"] != first["id"]
        assert len(list(portal.acceptance_dir.glob("act-*.json"))) == 2
        status, latest, _headers = portal.json("/api/acceptance/latest")
        assert latest["record"]["id"] == second["id"]
        assert latest["record"]["remarks"] == "Проверить спорную редакцию по конкретному делу."

    def test_markdown_escapes_user_text(self, portal: _Portal) -> None:
        payload = _payload(
            portal.sha,
            decision="accepted_with_remarks",
            full_name="Петров | Пётр",
            remarks="Строка 1\nСтрока 2 | <script>alert(1)</script>",
        )
        status, data, _headers = _post(portal, payload)
        assert status == 201
        markdown = Path(portal.acceptance_dir / f"{data['id']}.md").read_text(encoding="utf-8")
        assert "Петров \\| Пётр" in markdown
        assert "Строка 1<br>Строка 2 \\| <script>alert(1)</script>" in markdown


class TestValidation:
    @pytest.mark.parametrize(
        ("overrides", "expected_fragment"),
        [
            ({"full_name": ""}, "ФИО"),
            ({"full_name": "Я"}, "ФИО"),
            ({"role": ""}, "Должность"),
            ({"decision": "maybe"}, "решен"),
            ({"decision_date": "2026-99-99"}, "дату"),
            ({"decision_date": (date.today() + timedelta(days=1)).isoformat()}, "будущем"),
            ({"confirm": False}, "подтвердить"),
            ({"registry_sha256": "0" * 64}, "изменился"),
            ({"checklist": {}}, "Чек-лист"),
            (
                {"checklist": {**dict.fromkeys(CHECKLIST_IDS, True), "gk_sample": False}},
                "все пункты",
            ),
            ({"decision": "accepted_with_remarks", "remarks": ""}, "замечания"),
            ({"decision": "rejected", "remarks": ""}, "замечания"),
        ],
    )
    def test_invalid_payloads_rejected(
        self, portal: _Portal, overrides: dict[str, Any], expected_fragment: str
    ) -> None:
        status, data, _headers = _post(portal, _payload(portal.sha, **overrides))
        assert status in (400, 409), data
        assert "error" in data
        if status == 400:
            assert expected_fragment.lower() in data["error"].lower()
        else:
            assert expected_fragment.lower() in data["error"].lower()
        assert not portal.acceptance_dir.exists()

    def test_rejected_decision_allows_unchecked_items(self, portal: _Portal) -> None:
        payload = _payload(
            portal.sha,
            decision="rejected",
            remarks="Реестр не принят: требуется дополнительная сверка.",
            checklist=dict.fromkeys(CHECKLIST_IDS, False),
        )
        status, data, _headers = _post(portal, payload)
        assert status == 201, data
        assert data["record"]["decision"] == "rejected"
        assert all(item["checked"] is False for item in data["record"]["checklist"])

    def test_wrong_content_type_and_bad_json(self, portal: _Portal) -> None:
        status, _headers, _raw = portal.request(
            "/api/acceptance",
            method="POST",
            raw_body=b"{}",
            headers={"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "text/plain"},
        )
        assert status == 415
        status, data, _headers = portal.json(
            "/api/acceptance",
            method="POST",
            raw_body=b"not-json",
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 400
        assert "JSON" in data["error"]

    def test_oversized_body_is_rejected(self, portal: _Portal) -> None:
        status, data, _headers = portal.json(
            "/api/acceptance",
            method="POST",
            raw_body=b"{" + b" " * 70000 + b"}",
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 413
        assert "error" in data

    def test_wrong_method_and_path(self, portal: _Portal) -> None:
        status, data, _headers = portal.json("/api/acceptance", method="POST", body={})
        assert status == 403
        status, data, _headers = portal.json("/api/unknown", method="POST", body={})
        assert status == 404


class TestSafety:
    def test_loopback_only(self, tmp_path: Path) -> None:
        registry = _write_registry(tmp_path / "registry.json")
        with pytest.raises(ValueError, match="loopback"):
            create_server(
                registry_path=registry,
                acceptance_dir=tmp_path / "acceptance",
                host="0.0.0.0",
                port=0,
            )

    def test_bad_registry_rejected(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError):
            AcceptanceState(registry_path=bad, acceptance_dir=tmp_path / "acceptance")
        bad.write_text(
            json.dumps({"schema_version": 1, "entries": [{"code": "ГК"}]}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="нет поля"):
            AcceptanceState(registry_path=bad, acceptance_dir=tmp_path / "acceptance")

    def test_missing_registry_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(OSError):
            AcceptanceState(
                registry_path=tmp_path / "missing.json",
                acceptance_dir=tmp_path / "acceptance",
            )

    def test_token_is_random_per_state(self, tmp_path: Path) -> None:
        registry = _write_registry(tmp_path / "registry.json")
        first = AcceptanceState(registry_path=registry, acceptance_dir=tmp_path / "a")
        second = AcceptanceState(registry_path=registry, acceptance_dir=tmp_path / "b")
        assert first.token != second.token
        assert len(first.token) >= 32

    def test_latest_ignores_broken_records(self, portal: _Portal) -> None:
        portal.acceptance_dir.mkdir(parents=True, exist_ok=True)
        (portal.acceptance_dir / "act-20260101-000000-aaaaaa.json").write_text(
            "not json", encoding="utf-8"
        )
        status, data, _headers = portal.json("/api/acceptance/latest")
        assert status == 200
        assert data["record"] is None
        status, data, _headers = _post(portal, _payload(portal.sha))
        assert status == 201
        status, latest, _headers = portal.json("/api/acceptance/latest")
        assert latest["record"]["id"] == data["id"]


class TestNetworkAccess:
    """Доступ с телефона/другого устройства: только по коду, без утечки данных."""

    def test_network_mode_requires_explicit_flag_and_strong_code(self, tmp_path: Path) -> None:
        registry = _write_registry(tmp_path / "registry.json")
        with pytest.raises(ValueError, match="loopback"):
            create_server(
                registry_path=registry,
                acceptance_dir=tmp_path / "acceptance",
                host="0.0.0.0",
                port=0,
                access_code="TESTCODE",
            )
        server = create_server(
            registry_path=registry,
            acceptance_dir=tmp_path / "acceptance",
            host="0.0.0.0",
            port=0,
            allow_network=True,
        )
        try:
            generated = server.state.access_code
            assert generated is not None
            assert len(generated) == ACCESS_CODE_LENGTH
            assert set(generated) <= set(ACCESS_CODE_ALPHABET)
            assert server.state.network_access is True
        finally:
            server.server_close()

        with pytest.raises(ValueError, match="короткий"):
            create_server(
                registry_path=registry,
                acceptance_dir=tmp_path / "acceptance",
                host="0.0.0.0",
                port=0,
                access_code="ABC",
                allow_network=True,
            )
        with pytest.raises(ValueError, match="Некорректный адрес"):
            create_server(
                registry_path=registry,
                acceptance_dir=tmp_path / "acceptance",
                host="not-an-ip",
                port=0,
                access_code="TESTCODE",
                allow_network=True,
            )
        local = create_server(
            registry_path=registry,
            acceptance_dir=tmp_path / "acceptance",
            host="127.0.0.1",
            port=0,
        )
        try:
            assert local.state.access_required is False
            assert local.state.network_access is False
        finally:
            local.server_close()

    def test_gate_blocks_page_and_api_until_unlocked(self, network_portal: _Portal) -> None:
        status, headers, raw = network_portal.request("/")
        assert status == 200
        assert headers["content-type"].startswith("text/html")
        assert "script-src 'self'" in headers["content-security-policy"]
        html = raw.decode("utf-8")
        assert "Введите код доступа" in html
        assert "/gate.js" in html
        assert "/app.js" not in html
        assert "Чек-лист и подпись" not in html
        assert f'name="acceptance-token" content="{TEST_TOKEN}"' in html
        assert "__ACCEPTANCE_TOKEN__" not in html

        for asset, content_type in (
            ("/app.js", "text/javascript"),
            ("/gate.js", "text/javascript"),
            ("/styles.css", "text/css"),
        ):
            status, resp_headers, raw = network_portal.request(asset)
            assert status == 200
            assert resp_headers["content-type"].startswith(content_type)
            assert raw

        status, data, _headers = network_portal.json("/api/summary")
        assert status == 401
        assert data["auth_required"] is True
        status, data, _headers = network_portal.json("/api/registry")
        assert status == 401
        status, data, _headers = network_portal.json("/api/acceptance/latest")
        assert status == 401
        status, data, _headers = _post(network_portal, _payload(network_portal.sha))
        assert status == 401
        assert not network_portal.acceptance_dir.exists()

        status, data, _headers = network_portal.json(
            "/api/unlock", method="POST", body={"code": network_portal.access_code}
        )
        assert status == 403
        status, data, _headers = network_portal.json(
            "/api/unlock",
            method="POST",
            body={"code": "WRONGCD1"},
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 401
        assert "set-cookie" not in _headers

        status, data, headers = network_portal.json(
            "/api/unlock",
            method="POST",
            body={"code": " testcode "},
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 200, data
        assert data == {"ok": True}
        cookie_header = headers["set-cookie"]
        assert f"portal_access={network_portal.server.state.session_token}" in cookie_header
        assert "HttpOnly" in cookie_header
        assert "SameSite=Strict" in cookie_header
        assert "Max-Age=43200" in cookie_header
        cookie = cookie_header.split(";", 1)[0]
        auth = {"Cookie": cookie}

        status, headers, raw = network_portal.request("/", headers=auth)
        assert status == 200
        index = raw.decode("utf-8")
        assert "Чек-лист и подпись" in index
        assert "/app.js" in index
        assert "Введите код доступа" not in index

        status, data, _headers = network_portal.json("/api/summary", headers=auth)
        assert status == 200
        assert data["entries"] == 5

        status, data, _headers = _post(network_portal, _payload(network_portal.sha), headers=auth)
        assert status == 201, data
        record = data["record"]
        assert record["portal"]["access_code_required"] is True
        assert record["portal"]["local_only"] is False
        assert record["portal"]["bind"] == "network"

        forged = {"Cookie": f"portal_access={'x' * 32}"}
        status, data, _headers = network_portal.json("/api/summary", headers=forged)
        assert status == 401

        # Чужой/битый заголовок Cookie не должен ломать сервер.
        status, data, _headers = network_portal.json(
            "/api/summary", headers={"Cookie": "portal_access"}
        )
        assert status == 401

    def test_unlock_rate_limited_after_repeated_failures(self, network_portal: _Portal) -> None:
        for attempt in range(MAX_UNLOCK_ATTEMPTS):
            status, data, _headers = network_portal.json(
                "/api/unlock",
                method="POST",
                body={"code": f"WRONG{attempt:03d}"},
                headers={"X-Acceptance-Token": TEST_TOKEN},
            )
            assert status == 401
            assert "set-cookie" not in _headers
        status, data, headers = network_portal.json(
            "/api/unlock",
            method="POST",
            body={"code": network_portal.access_code},
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 429
        assert data["retry_after"] >= 1
        assert "set-cookie" not in headers
        assert "retry-after" in headers

    def test_unlock_rejects_bad_content_type_json_and_large_body(
        self, network_portal: _Portal
    ) -> None:
        status, _headers, _raw = network_portal.request(
            "/api/unlock",
            method="POST",
            raw_body=b"{}",
            headers={"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "text/plain"},
        )
        assert status == 415
        status, data, _headers = network_portal.json(
            "/api/unlock",
            method="POST",
            raw_body=b"not-json",
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 400
        assert "JSON" in data["error"]
        status, data, _headers = network_portal.json(
            "/api/unlock",
            method="POST",
            raw_body=b'{"' + b" " * 5000 + b'"}',
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 413
        assert "error" in data
        status, data, _headers = network_portal.json(
            "/api/unlock",
            method="POST",
            body=["TESTCODE"],
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 400


def test_portal_defaults_are_local(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Портал не требует сети: все запросы идут только к 127.0.0.1."""
    registry = _write_registry(tmp_path / "registry.json")
    server = create_server(
        registry_path=registry,
        acceptance_dir=tmp_path / "acceptance",
        host="127.0.0.1",
        port=0,
    )
    try:
        assert server.url.startswith("http://127.0.0.1:")
        assert server.state.token not in ("", "test-token")
    finally:
        server.server_close()
    # Заведомо недоступный внешний порт не должен использоваться порталом.
    with pytest.raises(URLError):
        urlopen("http://127.0.0.1:1/", timeout=0.2)


def test_network_bind_host_limited_to_local_addresses() -> None:
    from scripts.legal_acceptance_portal import _validate_network_host

    for host in ("0.0.0.0", "::", "192.168.0.16", "10.0.0.5", "100.96.127.9", "127.0.0.1"):
        _validate_network_host(host)
    for host in ("8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"):
        with pytest.raises(ValueError, match="локальным"):
            _validate_network_host(host)


def test_markdown_regenerated_from_json_if_md_missing(portal: _Portal) -> None:
    status, data, _headers = _post(portal, _payload(portal.sha))
    assert status == 201, data
    act_id = data["id"]
    md_path = portal.acceptance_dir / f"{act_id}.md"
    expected = md_path.read_text(encoding="utf-8")
    md_path.unlink()
    status, _headers, raw = portal.request(f"/api/acceptance/{act_id}/md")
    assert status == 200
    assert raw.decode("utf-8") == expected
    # JSON-акт цел — повторная загрузка не меняет и не дублирует файлы.
    assert (portal.acceptance_dir / f"{act_id}.json").is_file()
    assert not md_path.exists()


def test_signature_kind_must_be_simple_local_typed(portal: _Portal) -> None:
    status, data, _headers = _post(
        portal, _payload(portal.sha, signature_kind="qualified_electronic_signature")
    )
    assert status == 400
    assert "подпись" in data["error"].lower()
    assert not portal.acceptance_dir.exists()
    payload = _payload(portal.sha)
    payload.pop("signature_kind")
    status, data, _headers = _post(portal, payload)
    assert status == 201, data
    assert data["record"]["signature"]["kind"] == "simple_local_typed"


def test_unlock_rate_limit_per_client_does_not_block_other_device(
    tmp_path: Path,
) -> None:
    registry = _write_registry(tmp_path / "registry.json")
    state = AcceptanceState(
        registry_path=registry,
        acceptance_dir=tmp_path / "acceptance",
        assets_dir=tmp_path,
        token=TEST_TOKEN,
        access_code="TESTCODE",
    )
    for _ in range(MAX_UNLOCK_ATTEMPTS):
        ok, retry_after = state.try_unlock("WRONG000", client_key="192.168.0.50")
        assert ok is False
        assert retry_after == 0
    ok, retry_after = state.try_unlock("WRONG000", client_key="192.168.0.50")
    assert ok is False
    assert retry_after >= 1
    # Другое устройство входит нормально, несмотря на исчерпанный лимит соседа.
    ok, retry_after = state.try_unlock("testcode", client_key="192.168.0.16")
    assert ok is True
    assert retry_after == 0


def test_unlock_global_rate_limit_is_higher_than_per_client(tmp_path: Path) -> None:
    registry = _write_registry(tmp_path / "registry.json")
    state = AcceptanceState(
        registry_path=registry,
        acceptance_dir=tmp_path / "acceptance",
        assets_dir=tmp_path,
        token=TEST_TOKEN,
        access_code="TESTCODE",
    )
    from scripts.legal_acceptance_portal import MAX_GLOBAL_UNLOCK_ATTEMPTS

    for index in range(MAX_GLOBAL_UNLOCK_ATTEMPTS):
        ok, retry_after = state.try_unlock(
            "WRONG000", client_key=f"192.168.0.{index % 200 + 1}"
        )
        assert ok is False
        # До глобального порога неудачное значение без блокировки.
        if retry_after:
            assert index >= MAX_UNLOCK_ATTEMPTS
    ok, retry_after = state.try_unlock("testcode", client_key="192.168.1.99")
    assert ok is False
    assert retry_after >= 1


def _assert_security_headers(headers: dict[str, str]) -> None:
    csp = headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert headers.get("x-frame-options") == "DENY"
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("cache-control") == "no-store"
    assert headers.get("referrer-policy") == "no-referrer"
    assert headers.get("cross-origin-resource-policy") == "same-origin"
    assert headers.get("permissions-policy") == "camera=(), microphone=(), geolocation=()"


class TestSecurityHeadersAndNetworkEdgeCases:
    def test_security_headers_on_json_summary_401_and_404(
        self, portal: _Portal, network_portal: _Portal
    ) -> None:
        status, _data, headers = portal.json("/api/summary")
        assert status == 200
        _assert_security_headers(headers)

        status, data, headers = network_portal.json("/api/summary")
        assert status == 401
        assert data["auth_required"] is True
        _assert_security_headers(headers)

        status, data, headers = portal.json("/not-found")
        assert status == 404
        assert "error" in data
        _assert_security_headers(headers)

    def test_unknown_post_path_network_mode_requires_no_action(self, network_portal: _Portal) -> None:
        # Неизвестный API POST в network-режиме: без cookie возвращает 401 (не раскрывает маршрут),
        # с cookie — 404. Действие не выполняется.
        status, data, headers = network_portal.json("/api/unknown", method="POST", body={})
        assert status == 401
        assert data.get("auth_required") is True
        assert "set-cookie" not in headers
        assert not network_portal.acceptance_dir.exists()

        status, _data, headers = network_portal.json(
            "/api/unlock",
            method="POST",
            body={"code": "TESTCODE"},
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 200
        cookie = headers["set-cookie"].split(";", 1)[0]
        status, data, headers = network_portal.json(
            "/api/unknown", method="POST", body={}, headers={"Cookie": cookie}
        )
        assert status == 404
        assert "error" in data
        assert not network_portal.acceptance_dir.exists()
    def test_unlock_rejects_non_string_code_without_500(
        self, network_portal: _Portal
    ) -> None:
        for bad_code in (123, None, ["a"]):
            status, data, headers = network_portal.json(
                "/api/unlock",
                method="POST",
                body={"code": bad_code},
                headers={"X-Acceptance-Token": TEST_TOKEN},
            )
            assert status in (400, 401), (bad_code, status, data)
            assert status != 500
            assert "set-cookie" not in headers

    def test_acceptance_rejects_non_object_json_list(self, portal: _Portal) -> None:
        status, data, headers = portal.json(
            "/api/acceptance",
            method="POST",
            body=[1, 2, 3],
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 400
        assert "JSON" in data["error"]
        assert not portal.acceptance_dir.exists()
        _assert_security_headers(headers)

    def test_repeat_signing_creates_second_act_and_latest_is_newer(
        self, portal: _Portal
    ) -> None:
        status, first, _headers = _post(portal, _payload(portal.sha))
        assert status == 201, first
        second_payload = _payload(
            portal.sha,
            decision="accepted_with_remarks",
            remarks="Повторная подпись: второй акт должен сохраниться отдельно.",
        )
        status, second, _headers = _post(portal, second_payload)
        assert status == 201, second
        assert second["id"] != first["id"]

        json_files = sorted(portal.acceptance_dir.glob("act-*.json"))
        assert len(json_files) == 2
        assert (portal.acceptance_dir / f"{first['id']}.json").is_file()
        assert (portal.acceptance_dir / f"{second['id']}.json").is_file()

        status, latest, _headers = portal.json("/api/acceptance/latest")
        assert status == 200
        assert latest["record"]["id"] == second["id"]
        assert latest["record"]["id"] != first["id"]

class TestServerVersionAndSecurityHeaders:
    def test_server_header_has_no_python_and_has_version(self, portal: _Portal) -> None:
        status, headers, _raw = portal.request("/")
        assert status == 200
        server = headers.get("server", "")
        assert "Python" not in server
        assert server == f"CourtDraftAcceptance/{PORTAL_VERSION}"

        # default send_error path (unsupported method) must also be safe
        status, headers, raw = portal.request("/", method="OPTIONS")
        assert status == 501
        assert "Python" not in headers.get("server", "")
        assert headers.get("server", "") == f"CourtDraftAcceptance/{PORTAL_VERSION}"
        _assert_security_headers(headers)
        body = raw.decode("utf-8").lower()
        assert "<!doctype" not in body
        assert "<html" not in body

    def test_security_headers_on_error_responses(
        self, portal: _Portal, network_portal: _Portal
    ) -> None:
        # 400
        status, headers, _raw = portal.request("/api/registry?page=bad")
        assert status == 400
        _assert_security_headers(headers)

        # 401 (network mode requires access code cookie)
        status, headers, _raw = network_portal.request("/api/summary")
        assert status == 401
        _assert_security_headers(headers)

        # 403
        status, _data, headers = _post(portal, _payload(portal.sha), token="wrong")
        assert status == 403
        _assert_security_headers(headers)

        # 404
        status, headers, _raw = portal.request("/no-such-path")
        assert status == 404
        _assert_security_headers(headers)

        # 413
        status, headers, _raw = portal.request(
            "/api/acceptance",
            method="POST",
            raw_body=b"x" * (MAX_BODY_BYTES + 1),
            headers={"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "application/json"},
        )
        assert status == 413
        _assert_security_headers(headers)

        # 415
        status, headers, _raw = portal.request(
            "/api/acceptance",
            method="POST",
            body=_payload(portal.sha),
            headers={"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "text/plain"},
        )
        assert status == 415
        _assert_security_headers(headers)

    def test_summary_returns_portal_version(self, portal: _Portal) -> None:
        status, data, _headers = portal.json("/api/summary")
        assert status == 200
        assert data["portal_version"] == PORTAL_VERSION

class TestEdgeCasesContract:
    def test_loopback_with_explicit_access_code_requires_gate_and_unlock(
        self, tmp_path: Path
    ) -> None:
        """Loopback + явный --access-code: доступ защищён кодом (контракт зафиксирован)."""
        registry = _write_registry(tmp_path / "registry.json")
        acceptance_dir = tmp_path / "acceptance"
        server = create_server(
            registry_path=registry,
            acceptance_dir=acceptance_dir,
            host="127.0.0.1",
            port=0,
            token=TEST_TOKEN,
            access_code="TESTCODE",
        )
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        raw_host, port = server.server_address[:2]
        host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
        base = f"http://{host}:{port}"
        local = _Portal(
            server=server,
            base=base,
            registry=registry,
            acceptance_dir=acceptance_dir,
            sha=_sha(registry),
            access_code="TESTCODE",
        )
        try:
            assert server.state.access_required is True
            assert server.state.access_code == "TESTCODE"
            assert server.state.network_access is False

            status, data, headers = local.json("/api/summary")
            assert status == 401
            assert data["auth_required"] is True
            _assert_security_headers(headers)

            status, headers, raw = local.request("/")
            assert status == 200
            assert headers["content-type"].startswith("text/html")
            assert b"gate.js" in raw
            _assert_security_headers(headers)

            # wrong code
            status, data, headers = local.json(
                "/api/unlock",
                method="POST",
                body={"code": "WRONG"},
                headers={"X-Acceptance-Token": TEST_TOKEN},
            )
            assert status == 401
            assert "set-cookie" not in headers

            # correct code (case/space normalized)
            status, data, headers = local.json(
                "/api/unlock",
                method="POST",
                body={"code": " testcode "},
                headers={"X-Acceptance-Token": TEST_TOKEN},
            )
            assert status == 200
            assert data["ok"] is True
            cookie = headers["set-cookie"]
            lowered = cookie.lower()
            assert "httponly" in lowered
            assert "samesite=strict" in lowered
            assert "path=/" in lowered
            assert "max-age=43200" in lowered
            assert "secure" not in lowered
            assert "domain=" not in lowered

            status, data, _headers = local.json(
                "/api/summary", headers={"Cookie": "portal_access=" + server.state.session_token}
            )
            assert status == 200
            assert data["sha256"] == local.sha
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_unlock_without_access_code_on_loopback_returns_ok(self, portal: _Portal) -> None:
        # Контракт: на loopback без access_code gate выключен, но unlock-эндпоинт
        # остаётся рабочим (токен обязателен) и возвращает ok+cookie.
        status, data, headers = portal.json(
            "/api/unlock",
            method="POST",
            body={"code": "ANY"},
            headers={"X-Acceptance-Token": "wrong"},
        )
        assert status == 403
        assert "set-cookie" not in headers

        status, data, headers = portal.json(
            "/api/unlock",
            method="POST",
            body={"code": "ANY"},
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 200
        assert data == {"ok": True}
        cookie = headers.get("set-cookie", "")
        assert "portal_access=" in cookie
        assert "HttpOnly" in cookie
        assert "SameSite=Strict" in cookie
        assert "Path=/" in cookie
        assert "Max-Age=43200" in cookie
        assert "secure" not in cookie.lower()
        assert "domain=" not in cookie.lower()

    def test_missing_and_broken_content_length(self, portal: _Portal, network_portal: _Portal) -> None:
        # broken Content-Length
        status, data, headers = portal.json(
            "/api/acceptance",
            method="POST",
            body=_payload(portal.sha),
            headers={"X-Acceptance-Token": TEST_TOKEN, "Content-Length": "oops"},
        )
        assert status == 400
        assert "Content-Length" in data["error"]
        _assert_security_headers(headers)

        # missing/zero Content-Length on acceptance
        import http.client
        from urllib.parse import urlsplit

        def raw_post(base: str, path: str, headers: dict[str, str], body: bytes = b"") -> tuple[int, dict[str, str], bytes]:
            u = urlsplit(base)
            c = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
            try:
                c.putrequest("POST", path)
                for k, v in headers.items():
                    c.putheader(k, v)
                c.endheaders(body)
                resp = c.getresponse()
                return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
            finally:
                c.close()

        status, hdrs, raw = raw_post(
            portal.base,
            "/api/acceptance",
            {"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "application/json", "Content-Length": "0"},
            b"",
        )
        data = json.loads(raw.decode("utf-8"))
        assert status == 400
        assert "Content-Length" in data["error"]

        # negative Content-Length is rejected as bad request
        status, hdrs, raw = raw_post(
            portal.base,
            "/api/acceptance",
            {"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "application/json", "Content-Length": "-1"},
            b"",
        )
        data = json.loads(raw.decode("utf-8"))
        assert status == 400

        # missing Content-Length header entirely (http.client will send none if we don't set)
        status, hdrs, raw = raw_post(
            portal.base,
            "/api/acceptance",
            {"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "application/json"},
            b"",
        )
        data = json.loads(raw.decode("utf-8"))
        assert status == 400
        assert "Content-Length" in data["error"]

        # unlock broken/missing/negative
        status, data, _ = network_portal.json(
            "/api/unlock",
            method="POST",
            body={"code": "TESTCODE"},
            headers={"X-Acceptance-Token": TEST_TOKEN, "Content-Length": "bad"},
        )
        assert status == 400
        status, hdrs, raw = raw_post(
            network_portal.base,
            "/api/unlock",
            {"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "application/json", "Content-Length": "0"},
            b"",
        )
        assert status == 400
        status, hdrs, raw = raw_post(
            network_portal.base,
            "/api/unlock",
            {"X-Acceptance-Token": TEST_TOKEN, "Content-Type": "application/json", "Content-Length": "-5"},
            b"",
        )
        assert status == 400

    def test_acceptance_and_unlock_oversized_body_returns_413(
        self, portal: _Portal, network_portal: _Portal
    ) -> None:
        status, data, headers = portal.json(
            "/api/acceptance",
            method="POST",
            raw_body=b"{" + b"a" * (MAX_BODY_BYTES + 10) + b"}",
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 413
        assert "error" in data
        _assert_security_headers(headers)

        status, data, headers = network_portal.json(
            "/api/unlock",
            method="POST",
            raw_body=b"{" + b"a" * 5000 + b"}",
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 413
        assert "error" in data
        _assert_security_headers(headers)

    def test_acceptance_rejects_non_string_fields_and_whitespace_names(self, portal: _Portal) -> None:
        cases = [
            {"full_name": "   ", "role": "Роль"},
            {"full_name": "Имя", "role": "   "},
            {"full_name": 123, "role": "Роль"},
            {"full_name": "Имя", "role": None},
            {"full_name": "Имя", "role": "Роль", "scope": 123},
            {"full_name": "Имя", "role": "Роль", "conditions": ["x"]},
            {"full_name": "Имя", "role": "Роль", "remarks": {"a": 1}},
        ]
        for extra in cases:
            status, data, _headers = _post(portal, _payload(portal.sha, **extra))
            assert status == 400, (extra, status, data)
            assert "error" in data
        assert not portal.acceptance_dir.exists()

    def test_acceptance_invalid_dates(self, portal: _Portal) -> None:
        bad_dates = [
            "2026-99-99",
            "20-12-2026",
            "2026/12/20",
            "not-a-date",
            "",
            "   ",
            (date.today() + timedelta(days=1)).isoformat(),
        ]
        for bad in bad_dates:
            status, data, _headers = _post(portal, _payload(portal.sha, decision_date=bad))
            assert status == 400, (bad, status, data)
        # wrong type
        status, data, _headers = _post(portal, _payload(portal.sha, decision_date=123))
        assert status == 400
        assert not portal.acceptance_dir.exists()

    def test_acceptance_checklist_contract_extra_keys_ignored_missing_or_nonbool_rejected(
        self, portal: _Portal
    ) -> None:
        # extra keys are ignored by current contract (server reads known CHECKLIST_IDS)
        checklist = dict.fromkeys(CHECKLIST_IDS, True)
        checklist["unexpected_extra"] = False
        status, data, _headers = _post(portal, _payload(portal.sha, checklist=checklist))
        assert status == 201, data
        saved = data["record"]["checklist"]
        assert {item["id"] for item in saved} == set(CHECKLIST_IDS)
        assert all(item["checked"] is True for item in saved)

        # missing key
        checklist2 = dict.fromkeys(CHECKLIST_IDS, True)
        checklist2.pop(CHECKLIST_IDS[0])
        status, data, _headers = _post(portal, _payload(portal.sha, checklist=checklist2))
        assert status == 400

        # non-bool value
        checklist3 = dict.fromkeys(CHECKLIST_IDS, True)
        checklist3[CHECKLIST_IDS[0]] = "yes"
        status, data, _headers = _post(portal, _payload(portal.sha, checklist=checklist3))
        assert status == 400

        # checklist wrong type
        status, data, _headers = _post(portal, _payload(portal.sha, checklist=["ok"]))
        assert status == 400

    def test_acceptance_signature_kind_wrong_type_rejected(self, portal: _Portal) -> None:
        for bad in (None, 123, ["simple_local_typed"], {"kind": "simple_local_typed"}):
            status, data, _headers = _post(portal, _payload(portal.sha, signature_kind=bad))
            assert status == 400, (bad, status, data)
        assert not any(portal.acceptance_dir.glob("act-*.json"))

    def test_http_methods_on_root_and_summary_no_leak_no_500(self, portal: _Portal) -> None:
        for method in ("HEAD", "OPTIONS", "PUT", "DELETE", "PATCH"):
            for path in ("/", "/api/summary"):
                status, headers, raw = portal.request(path, method=method)
                assert status != 500, (method, path, status)
                # BaseHTTPRequestHandler returns 501 for unimplemented methods; we keep that.
                assert status == 501, (method, path, status, raw[:200])
                _assert_security_headers(headers)
                # no HTML/asset leakage on method errors
                body = raw.lower()
                assert b"__acceptance_token__" not in body
                assert b"<form" not in body
                # JSON error payload (or empty for HEAD)
                if method != "HEAD":
                    data = json.loads(raw.decode("utf-8"))
                    assert "error" in data

        # HEAD on GET-supported routes: our handler has no do_HEAD, so 501 (documented contract).
        status, headers, raw = portal.request("/api/acceptance/latest", method="HEAD")
        assert status == 501
        _assert_security_headers(headers)

    def test_unknown_api_path_network_mode_requires_cookie_then_404(self, network_portal: _Portal) -> None:
        # Without cookie -> 401 (no path existence leak)
        status, data, headers = network_portal.json("/api/unknown")
        assert status == 401
        assert data.get("auth_required") is True
        _assert_security_headers(headers)

        # With cookie -> 404
        status, _data, headers = network_portal.json(
            "/api/unlock",
            method="POST",
            body={"code": "TESTCODE"},
            headers={"X-Acceptance-Token": TEST_TOKEN},
        )
        assert status == 200
        cookie = headers["set-cookie"].split(";", 1)[0]
        status, data, headers = network_portal.json("/api/unknown", headers={"Cookie": cookie})
        assert status == 404
        assert "error" in data
        _assert_security_headers(headers)

        # POST unknown API path: unauthenticated -> 401, authenticated -> 404
        status, data, headers = network_portal.json("/api/unknown", method="POST", body={})
        assert status == 401
        status, data, headers = network_portal.json(
            "/api/unknown", method="POST", body={}, headers={"Cookie": cookie}
        )
        assert status == 404
        assert "error" in data
