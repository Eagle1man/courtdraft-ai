"""Тесты harvest: сбор публичной практики в knowledge-пакет exchange."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from adapters.http import AdapterRunResult
from cli import main
from harvest import HarvestConfig, HarvestError, run_harvest
from models import DocCandidate, KnowledgeBundle

NOW = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)


def _candidate(
    *,
    url: str = "https://vsrf.ru/documents/act-1001/",
    case_no: str = "5-КГ25-100",
    court: str = "Верховный Суд Российской Федерации",
    date: str = "2026-03-12",
    instance: str = "Кассация",
    region: str = "Российская Федерация",
    articles: list[str] | None = None,
    title: str = "Определение Судебной коллегии по делу 5-КГ25-100",
    text: str = "Судебная коллегия рассмотрела дело и установила важные обстоятельства. " * 3,
) -> DocCandidate:
    return DocCandidate(
        url=url,
        kind="practice",
        requisites={
            "title": title,
            "court": court,
            "case_no": case_no,
            "date": date,
            "instance": instance,
            "region": region,
            "level": instance,
            "articles": articles or ["ст. 309 ГК"],
            "doc_id": url.rstrip("/").split("/")[-1],
        },
        text=text,
        trust="official",
    )


class FakeAdapter:
    domain = "fake.example"

    def __init__(
        self,
        *,
        links: list[str] | None = None,
        results: dict[str, AdapterRunResult] | None = None,
        discover_error: Exception | None = None,
    ) -> None:
        self._links = links or []
        self._results = results or {}
        self._discover_error = discover_error
        self.fetch_calls: list[str] = []
        self.discover_calls = 0

    def discover(self) -> list[str]:
        self.discover_calls += 1
        if self._discover_error is not None:
            raise self._discover_error
        return list(self._links)

    def fetch_and_parse(self, url: str) -> AdapterRunResult:
        self.fetch_calls.append(url)
        return self._results[url]


def test_empty_exchange_no_adapters_produces_no_package(tmp_path: Path) -> None:
    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[], now=NOW))

    assert report.package_path is None
    assert (tmp_path / "results").is_dir()
    assert not list((tmp_path / "results").glob("*.knowledge.json"))
    assert report.summary()["counts"]["saved"] == 0


def test_disabled_adapters_default_no_network_no_package(tmp_path: Path) -> None:
    # По умолчанию build_adapters(settings=None) даёт отключённые адаптеры.
    adapter = FakeAdapter(
        links=["https://vsrf.ru/documents/act-1001/"],
        results={
            "https://vsrf.ru/documents/act-1001/": AdapterRunResult(
                status="disabled", reason="network disabled"
            )
        },
    )
    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    assert report.package_path is None
    assert adapter.fetch_calls == ["https://vsrf.ru/documents/act-1001/"]
    summary = report.summary()
    assert summary["counts"]["disabled"] == 1
    assert summary["counts"]["saved"] == 0


def test_fake_adapters_build_package(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-1001/"
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(_candidate(url=url),))},
    )

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    assert report.package_path is not None
    assert report.package_path is not None
    bundle_path = Path(report.package_path)
    assert bundle_path.is_file()
    bundle = KnowledgeBundle.model_validate_json(bundle_path.read_text(encoding="utf-8"))
    assert len(bundle.practice) == 1
    item = bundle.practice[0]
    assert item.court == "Верховный Суд Российской Федерации"
    assert item.date.isoformat() == "2026-03-12"
    assert item.articles == ("ст. 309 ГК",)
    assert item.source_url == url
    assert report.summary()["counts"]["saved"] == 1


def test_incomplete_card_skipped_with_reason(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-no-region/"
    bad = _candidate(url=url)
    # убираем region
    req = dict(bad.requisites)
    req.pop("region", None)
    bad_candidate = DocCandidate(
        url=bad.url, kind=bad.kind, requisites=req, text=bad.text, trust=bad.trust
    )
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(bad_candidate,))},
    )

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    assert report.package_path is None
    items = report.summary()["items"]
    skipped = [i for i in items if i["status"] == "skipped:incomplete"]
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "missing:region"
    assert skipped[0]["case_ref"] == "5-КГ25-100"


def test_duplicate_skipped(tmp_path: Path) -> None:
    url1 = "https://vsrf.ru/documents/act-1001/"
    url2 = "https://vsrf.ru/documents/act-1001-copy/"
    cand = _candidate(url=url1)
    cand2 = _candidate(url=url2)  # same case_ref/date/instance
    adapter = FakeAdapter(
        links=[url1, url2],
        results={
            url1: AdapterRunResult(status="ok", reason="parsed", items=(cand,)),
            url2: AdapterRunResult(status="ok", reason="parsed", items=(cand2,)),
        },
    )

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    summary = report.summary()
    assert summary["counts"]["saved"] == 1
    assert summary["counts"]["duplicates"] == 1
    assert report.package_path is not None
    bundle = KnowledgeBundle.model_validate_json(
        Path(report.package_path).read_text(encoding="utf-8")
    )
    assert len(bundle.practice) == 1


def test_blocked_and_disabled_statuses_in_report(tmp_path: Path) -> None:
    blocked_url = "https://vsrf.ru/documents/blocked/"
    disabled_url = "https://vsrf.ru/documents/disabled/"
    unsupported_url = "https://vsrf.ru/documents/unsupported/"
    adapter = FakeAdapter(
        links=[blocked_url, disabled_url, unsupported_url],
        results={
            blocked_url: AdapterRunResult(
                status="blocked", reason="http_403", blocked=(blocked_url,)
            ),
            disabled_url: AdapterRunResult(status="disabled", reason="network disabled"),
            unsupported_url: AdapterRunResult(
                status="unsupported", reason="unsupported:post_required"
            ),
        },
    )

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    summary = report.summary()["counts"]
    assert summary["blocked"] == 1
    assert summary["disabled"] == 1
    assert summary["unsupported"] == 1
    assert summary["saved"] == 0
    assert report.package_path is None


def test_limit_respected(tmp_path: Path) -> None:
    links = [f"https://vsrf.ru/documents/act-{i}/" for i in range(1, 6)]
    results = {
        url: AdapterRunResult(
            status="ok",
            reason="parsed",
            items=(
                _candidate(
                    url=url,
                    case_no=f"5-КГ25-{i}",
                    title=f"Определение суда по делу 5-КГ25-{i}",
                ),
            ),
        )
        for i, url in enumerate(links, start=1)
    }
    adapter = FakeAdapter(links=links, results=results)

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], limit=2, now=NOW))

    assert len(adapter.fetch_calls) == 2
    assert report.summary()["counts"]["saved"] == 2


def test_atomic_write_no_tmp_leftovers(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-1001/"
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(_candidate(url=url),))},
    )

    run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    leftovers = list((tmp_path / "results").glob("*.tmp-*"))
    assert leftovers == []
    report_leftovers = list((tmp_path / "reports").glob("*.tmp-*"))
    assert report_leftovers == []


def test_report_has_no_document_text_or_pii(tmp_path: Path) -> None:
    secret_text = "Иванов Иван Иванович паспорт 1234 567890 сумма 1000000"
    url = "https://vsrf.ru/documents/act-1001/"
    cand = _candidate(url=url, text=secret_text)
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(cand,))},
    )

    run_harvest(
        HarvestConfig(
            exchange=tmp_path,
            adapters=[adapter],
            report_dir=tmp_path / "reports",
            now=NOW,
        )
    )

    report_files = list((tmp_path / "reports").glob("*.json"))
    assert len(report_files) == 1
    raw = report_files[0].read_text(encoding="utf-8")
    assert secret_text not in raw
    assert "Иванов" not in raw
    assert "паспорт" not in raw
    assert "1000000" not in raw
    payload = json.loads(raw)
    # отчёт содержит только служебные поля
    assert "counts" in payload
    assert "items" in payload
    # в items нет текста
    for item in payload["items"]:
        assert "text" not in item
        assert "summary" not in item


def test_cli_without_allow_network_does_not_enable_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    # подменяем build_adapters чтобы убедиться: вызван с settings=None
    called: dict[str, object] = {}

    def fake_build_adapters(settings: object = None) -> list[object]:
        called["settings"] = settings
        return []

    monkeypatch.setattr("harvest.build_adapters", fake_build_adapters)

    code = main(["harvest", "--exchange", str(exchange), "--limit", "5"])

    assert code == 0
    assert called["settings"] is None
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["saved"] == 0
    assert payload["limit"] == 5


def test_cli_with_allow_network_uses_build_adapters_from_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    called: dict[str, object] = {}
    monkeypatch.setenv("CORRESPONDENT_NETWORK_ACK", "yes")

    def fake_build_adapters(settings: object = None) -> list[object]:
        called["settings"] = settings
        return []

    monkeypatch.setattr("harvest.build_adapters", fake_build_adapters)
    monkeypatch.setattr("harvest._requests_transport", lambda: (lambda request, timeout: None))
    monkeypatch.setenv("CORRESPONDENT_NETWORK_TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("CORRESPONDENT_NETWORK_MAX_PAGES", "3")
    monkeypatch.setenv("CORRESPONDENT_NETWORK_RESPECT_ROBOTS", "1")
    monkeypatch.setenv("CORRESPONDENT_NETWORK_USER_AGENT", "TestAgent/1.0")

    code = main(["harvest", "--exchange", str(exchange), "--allow-network", "--limit", "2"])

    assert code == 0
    settings = called["settings"]
    assert isinstance(settings, dict)
    assert settings["network_enabled"] is True
    assert settings["network_timeout_seconds"] == 7.0
    assert settings["network_max_pages"] == 3
    assert settings["network_respect_robots"] is True
    assert settings["network_user_agent"] == "TestAgent/1.0"
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["saved"] == 0


def test_deterministic_with_fixed_now(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-1001/"
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(_candidate(url=url),))},
    )

    report1 = run_harvest(HarvestConfig(exchange=tmp_path / "a", adapters=[adapter], now=NOW))
    # second run needs fresh adapter with same data
    adapter2 = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(_candidate(url=url),))},
    )
    report2 = run_harvest(HarvestConfig(exchange=tmp_path / "b", adapters=[adapter2], now=NOW))

    assert report1.package_path is not None
    assert report2.package_path is not None
    assert Path(report1.package_path).name == Path(report2.package_path).name
    assert report1.summary()["generated_at"] == report2.summary()["generated_at"]
    b1 = json.loads(Path(report1.package_path).read_text(encoding="utf-8"))
    b2 = json.loads(Path(report2.package_path).read_text(encoding="utf-8"))
    assert b1 == b2


def test_package_readable_by_import_practice_parser(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-1001/"
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(_candidate(url=url),))},
    )
    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))
    assert report.package_path is not None
    bundle_path = Path(report.package_path)

    # schema check
    bundle = KnowledgeBundle.model_validate_json(bundle_path.read_text(encoding="utf-8"))
    assert bundle.practice

    # import_practice parser
    import importlib.util
    import sys

    script = Path(r"D:\courtdraft-ai-t1079\backend\scripts\import_practice.py")
    spec = importlib.util.spec_from_file_location("import_practice_testmod", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    # script inserts sys.path entries; run in isolated name
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    items = mod._load_bundle_items(bundle_path)
    assert len(items) == 1
    item = items[0]
    # PracticeText содержит case_no; импортёр берёт его как case_ref.
    assert item["case_ref"] == "5-КГ25-100"
    assert item["case_no"] == "5-КГ25-100"
    assert item["court"]
    assert item["decision_date"] == "2026-03-12"
    assert item["instance"] == "Кассация"
    assert item["region"] == "Российская Федерация"
    assert item["articles"] == ["ст. 309 ГК"]
    assert item["source_url"] == url


def test_discover_error_reported_no_crash(tmp_path: Path) -> None:
    adapter = FakeAdapter(discover_error=RuntimeError("boom"))
    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    assert report.package_path is None
    errors = [i for i in report.summary()["items"] if i["status"] == "error"]
    assert len(errors) == 1
    assert errors[0]["reason"] == "discover:RuntimeError"


def test_invalid_limit_raises(tmp_path: Path) -> None:
    with pytest.raises(HarvestError):
        run_harvest(HarvestConfig(exchange=tmp_path, adapters=[], limit=0, now=NOW))


def test_missing_case_ref_skipped(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-1001/"
    cand = _candidate(url=url, case_no="")
    # empty case_no becomes missing
    req = dict(cand.requisites)
    req["case_no"] = ""
    bad = DocCandidate(
        url=cand.url,
        kind=cand.kind,
        requisites=req,
        text=cand.text,
        trust=cand.trust,
    )
    adapter = FakeAdapter(
        links=[url],
        results={url: AdapterRunResult(status="ok", reason="parsed", items=(bad,))},
    )

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))
    skipped = [i for i in report.summary()["items"] if i["status"] == "skipped:incomplete"]
    assert skipped[0]["reason"] == "missing:case_ref"


def test_cli_harvest_allow_network_missing_requests_shows_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exchange = tmp_path / "exchange"
    monkeypatch.setenv("CORRESPONDENT_NETWORK_ACK", "yes")

    def fake_build_adapters(settings: object = None) -> list[object]:
        return []

    def boom_transport() -> None:
        raise HarvestError(
            "для --allow-network нужен пакет requests (или иной HTTP-транспорт); "
            "сеть не включена"
        )

    monkeypatch.setattr("harvest.build_adapters", fake_build_adapters)
    monkeypatch.setattr("harvest._requests_transport", boom_transport)

    code = main(["harvest", "--exchange", str(exchange), "--allow-network"])

    assert code == 2
    err = capsys.readouterr().err
    assert "requests" in err
    assert "Traceback" not in err
