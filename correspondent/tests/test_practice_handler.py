"""Tests for nightly practice handler."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import exchange
from adapters.base import Allowlist, BaseAdapter, FetchResponse
from adapters.http import AdapterRunResult, HttpConfig, PoliteFetcher, null_transport
from models import DocCandidate, KnowledgeBundle, PracticeItem, ResultItem, TaskV2
from nightly import NightlyConfig, practice_nightly_config, run_nightly
from practice_handler import PracticeHandlerConfig, build_practice_handler
from tests.helpers import make_task

KEY = b"k" * 32
NOW = datetime.now(UTC).replace(microsecond=0)
NORM = "\u0441\u0442. 158 \u0447. 2 \u0423\u041a"
NORM_159 = "\u0441\u0442. 159 \u0423\u041a"
NORM_158 = "\u0441\u0442. 158 \u0423\u041a"
TITLE = "\u041f\u0440\u0438\u0433\u043e\u0432\u043e\u0440 \u043f\u043e \u0434\u0435\u043b\u0443"
TITLE = (
    TITLE
    + " \u043e \u0445\u0438\u0449\u0435\u043d\u0438\u0438"
    + " \u0438\u043c\u0443\u0449\u0435\u0441\u0442\u0432\u0430"
)
COURT = "\u0420\u0430\u0439\u043e\u043d\u043d\u044b\u0439 \u0441\u0443\u0434"
INST = "\u041f\u0435\u0440\u0432\u0430\u044f \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u044f"
TEXT = (
    "\u0422\u0435\u043a\u0441\u0442 \u0441\u0443\u0434\u0435\u0431\u043d\u043e\u0433\u043e "
    "\u0430\u043a\u0442\u0430."
)
NOT_FOUND = "\u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u043e"


def _task(
    *,
    task_id: str = "nt_aaaaaaaa_20261210",
    norms: list[tuple[str, str]] | None = None,
    mode: str = "case",
    package_id: str | None = None,
) -> TaskV2:
    return make_task(
        task_id=task_id,
        norms=norms or [(NORM, "2026-03-14")],
        mode=mode,  # type: ignore[arg-type]
        package_id=package_id,
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
    )


@dataclass
class FakeAdapter(BaseAdapter):
    domain: str = "example.test"
    allowlist: Allowlist = Allowlist(domains=frozenset({"example.test"}))
    links: list[str] | None = None
    outcomes: dict[str, AdapterRunResult] | None = None
    discover_error: Exception | None = None
    fetch_error: Exception | None = None
    config_enabled: bool = True

    def __post_init__(self) -> None:
        self._config = HttpConfig(enabled=self.config_enabled)
        self._fetcher = PoliteFetcher(
            config=self._config,
            transport=null_transport,
            allowlist=self.allowlist,
        )
        self.links = [] if self.links is None else self.links
        self.outcomes = {} if self.outcomes is None else self.outcomes

    def discover(self, query: str | None = None) -> list[str]:
        if self.discover_error is not None:
            raise self.discover_error
        return list(self.links or [])

    def parse(self, response: FetchResponse) -> DocCandidate | None:
        return None

    def health(self) -> bool:
        return True

    def fetch_and_parse(self, url: str) -> AdapterRunResult:
        if self.fetch_error is not None:
            raise self.fetch_error
        if self.outcomes and url in self.outcomes:
            return self.outcomes[url]
        return AdapterRunResult(status="error", reason="not_found")


def _practice_item(
    *,
    doc_ref: str = "docs_00001",
    case_no: str = "2-100/2026",
    articles: tuple[str, ...] = (NORM_158,),
) -> PracticeItem:
    return PracticeItem(
        doc_ref=doc_ref,
        title=TITLE,
        court=COURT,
        instance=INST,
        date=date(2025, 5, 10),
        level=INST,
        trust="official",
        articles=articles,
        case_no=case_no,
    )


def _doc_candidate(url: str = "https://example.test/doc/1") -> DocCandidate:
    return DocCandidate(
        url=url,
        kind="practice",
        requisites={
            "title": TITLE,
            "court": COURT,
            "case_no": "2-100/2026",
            "instance": INST,
            "level": INST,
            "date": "2025-05-10",
            "articles": [NORM_158],
            "trust": "official",
        },
        text=TEXT,
        trust="official",
    )


def _ok_outcome(
    url: str = "https://example.test/doc/1",
    *,
    doc_ref: str = "docs_00001",
    case_no: str = "2-100/2026",
    articles: tuple[str, ...] = (NORM_158,),
) -> AdapterRunResult:
    item = _practice_item(doc_ref=doc_ref, case_no=case_no, articles=articles)
    return AdapterRunResult(
        status="ok",
        reason="parsed",
        items=(_doc_candidate(url),),
        practice_items=(item,),
    )


def test_successful_selection_builds_result_and_bundle() -> None:
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter], limit=10))
    result = handler(_task())
    assert isinstance(result, ResultItem)
    assert result.task_id == "nt_aaaaaaaa_20261210"
    assert len(result.practice) == 1
    assert result.practice[0].case_no == "2-100/2026"
    assert result.misses == []
    bundle = handler.get_last_bundle()  # type: ignore[attr-defined]
    assert isinstance(bundle, KnowledgeBundle)
    assert len(bundle.practice) == 1
    stats = handler.get_last_stats()  # type: ignore[attr-defined]
    assert stats is not None
    assert stats.fetched == 1
    assert stats.new == 1
    assert stats.rejected == 0


def test_no_article_match_is_reported_but_not_in_result_text() -> None:
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome(articles=(NORM_159,))},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    result = handler(_task(norms=[(NORM, "2026-03-14")]))
    assert result.practice == []
    assert len(result.misses) == 1
    assert NOT_FOUND in result.misses[0].what.lower()
    report = handler.get_last_report()  # type: ignore[attr-defined]
    assert report is not None
    assert report.reasons.get("no_article_match") == 1
    dumped = json.dumps(result.model_dump(mode="json"), ensure_ascii=False)
    assert "no_article_match" not in dumped


def test_empty_refs_returns_valid_result() -> None:
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[FakeAdapter()]))

    class _Shim:
        task_id = "nt_emptyref_20261210"
        mode = "case"
        norms: list[Any] = []
        package_id = None
        created_at = NOW
        judge = None

    result = handler(_Shim())  # type: ignore[arg-type]
    assert isinstance(result, ResultItem)
    assert result.practice == []
    assert NOT_FOUND in result.misses[0].what.lower()


def test_case_and_batch_modes_work() -> None:
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    case_result = handler(_task(task_id="nt_case0001_20261210", mode="case"))
    batch_result = handler(
        _task(task_id="nt_batch001_20261210", mode="package", package_id="pkg_batch_001")
    )
    assert case_result.practice
    assert batch_result.practice
    report = handler.get_last_report()  # type: ignore[attr-defined]
    assert report is not None
    assert report.mode == "package"


def test_disabled_adapters_return_empty_valid_result_no_exception() -> None:
    adapter = FakeAdapter(
        config_enabled=False,
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    result = handler(_task())
    assert isinstance(result, ResultItem)
    assert result.practice == []
    assert result.misses
    assert NOT_FOUND in result.misses[0].what.lower()
    report = handler.get_last_report()  # type: ignore[attr-defined]
    assert report is not None
    assert report.skipped_disabled >= 1


def test_adapter_exception_does_not_crash_handler() -> None:
    adapter = FakeAdapter(links=["https://example.test/doc/1"], fetch_error=RuntimeError("boom"))
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    result = handler(_task())
    assert isinstance(result, ResultItem)
    assert result.practice == []
    report = handler.get_last_report()  # type: ignore[attr-defined]
    assert report is not None
    assert report.reasons.get("adapter_error", 0) >= 1


def test_discover_exception_does_not_crash_handler() -> None:
    adapter = FakeAdapter(discover_error=RuntimeError("discover boom"))
    adapter.links = []
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    result = handler(_task())
    assert isinstance(result, ResultItem)
    assert result.practice == []


def test_limit_is_respected() -> None:
    outcomes = {
        "https://example.test/doc/1": _ok_outcome(
            "https://example.test/doc/1", doc_ref="docs_00001", case_no="2-100/2026"
        ),
        "https://example.test/doc/2": _ok_outcome(
            "https://example.test/doc/2", doc_ref="docs_00002", case_no="2-101/2026"
        ),
        "https://example.test/doc/3": _ok_outcome(
            "https://example.test/doc/3", doc_ref="docs_00003", case_no="2-102/2026"
        ),
    }
    adapter = FakeAdapter(links=list(outcomes.keys()), outcomes=outcomes)
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter], limit=2))
    result = handler(_task())
    assert len(result.practice) == 2


def test_duplicate_practice_is_not_added_twice() -> None:
    same = _ok_outcome("https://example.test/doc/1", doc_ref="docs_00001", case_no="2-100/2026")
    adapter = FakeAdapter(
        links=["https://example.test/doc/1", "https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": same},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter], limit=10))
    result = handler(_task())
    assert len(result.practice) == 1


def test_report_and_stats_have_no_pii_or_document_text() -> None:
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    handler(_task())
    report = handler.get_last_report()  # type: ignore[attr-defined]
    stats = handler.get_last_stats()  # type: ignore[attr-defined]
    report_data = report.to_dict() if report else None
    stats_data = stats.model_dump() if stats else None
    raw = json.dumps({"report": report_data, "stats": stats_data}, ensure_ascii=False)
    for token in ["Иванов", "Петров", "паспорт", "адрес", TEXT]:
        assert token not in raw


def test_handler_compatible_with_nightly_run(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_nightly01_20261210")
    exchange.write_task(folder, task, KEY)
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    report = run_nightly(NightlyConfig(exchange=folder, handler=handler, now=lambda: NOW), key=KEY)
    assert report.processed == 1
    assert report.failed == 0
    assert report.results[0]["state"] == "done"
    manifest_path = folder / "results" / f"{task.task_id}.result.json"
    bundle_path = folder / "results" / f"{task.task_id}.knowledge.json"
    assert manifest_path.is_file()
    assert bundle_path.is_file()
    manifest = exchange.read_manifest(manifest_path, KEY)
    bundle = exchange.read_bundle(bundle_path, KEY)
    assert manifest.content_ref == bundle_path.name
    assert len(manifest.results[0].practice) == 1
    assert len(bundle.practice) == 1


def test_repeated_run_does_not_duplicate(tmp_path: Path) -> None:
    folder = tmp_path / "exchange"
    task = _task(task_id="nt_repeat001_20261210")
    exchange.write_task(folder, task, KEY)
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    config = NightlyConfig(exchange=folder, handler=handler, now=lambda: NOW, cooldown_hours=24)
    first = run_nightly(config, key=KEY)
    second = run_nightly(config, key=KEY)
    assert first.processed == 1
    manifests = [p for p in (folder / "results").glob("*.json") if p.name.endswith(".result.json")]
    assert len(manifests) == 1
    assert second.failed == 0


def test_results_schema_readable_by_bridge_contract() -> None:
    adapter = FakeAdapter(
        links=["https://example.test/doc/1"],
        outcomes={"https://example.test/doc/1": _ok_outcome()},
    )
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    result = handler(_task())
    bundle = handler.get_last_bundle()  # type: ignore[attr-defined]
    parsed_result = ResultItem.model_validate(result.model_dump(mode="json"))
    assert parsed_result.task_id == result.task_id
    assert parsed_result.practice[0].case_no == "2-100/2026"
    assert bundle is not None
    parsed_bundle = KnowledgeBundle.model_validate(bundle.model_dump(mode="json"))
    assert parsed_bundle.package_id == bundle.package_id
    assert parsed_bundle.practice[0].doc_ref == result.practice[0].doc_ref
    from manifest import build_manifest, make_stats

    manifest = build_manifest(
        package_id="pkg_task_nt_aaaaaaaa_20261210",
        generated_at=NOW,
        results=[parsed_result],
        stats=make_stats(fetched=1, new=1, duplicates=0, rejected=0),
        content_ref="nt_aaaaaaaa_20261210.knowledge.json",
    )
    payload = manifest.model_dump(mode="json")
    assert payload["results"][0]["practice"][0]["case_no"] == "2-100/2026"
    assert "content_ref" in payload


def test_practice_nightly_config_uses_disabled_default_handler(tmp_path: Path) -> None:
    config = practice_nightly_config(tmp_path / "exchange", now=lambda: NOW)
    assert isinstance(config, NightlyConfig)
    assert config.handler is not None
    result = config.handler(_task())
    assert isinstance(result, ResultItem)
    assert result.practice == []


def test_adapter_disabled_status_result_treated_as_disabled() -> None:
    class DisabledAdapter(FakeAdapter):
        def fetch_and_parse(self, url: str) -> AdapterRunResult:
            return AdapterRunResult(status="disabled", reason="network disabled")

    adapter = DisabledAdapter(links=["https://example.test/doc/1"], config_enabled=True)
    handler = build_practice_handler(PracticeHandlerConfig(adapters=[adapter]))
    result = handler(_task())
    assert result.practice == []
    assert NOT_FOUND in result.misses[0].what.lower()
