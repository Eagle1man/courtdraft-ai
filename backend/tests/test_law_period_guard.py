"""Защита от дрейфа: дата события вне подтверждённого периода редакции нормы.

Синтетические данные (tmp_path). Никаких сетевых/LLM/БД вызовов.
Покрывает fail-closed поведение LawRegistry + verify_draft при проверке
as_of (дата события/процессуальная дата) против подтверждённых периодов
редакции из реестра data/law_editions.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import AppEnv, Settings
from app.services.norm_editions import load_registry, lookup
from app.verification.engine import Issue, IssueType, VerificationReport, verify_draft
from app.verification.laws import LawRegistry


def _write_registry(path: Path, entries: list[dict[str, object]]) -> Path:
    path.write_text(
        json.dumps({"schema_version": 1, "entries": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def _confirmed_entry(
    *,
    code: str = "ГК РФ",
    article: str = "807",
    effective_from: str = "2020-01-01",
    effective_to: str | None = "2022-12-31",
    confirmed: bool = True,
    confirmed_at: str | None = "2026-01-10T10:00:00+03:00",
    edition_label: str = "Синтетическая тестовая редакция",
) -> dict[str, object]:
    """Синтетическая запись реестра (тестовые данные, не официальный источник)."""
    return {
        "code": code,
        "article": article,
        "edition_label": edition_label,
        "effective_from": effective_from,
        "effective_to": effective_to,
        "source": {
            "name": "synthetic-test-source",
            "url_or_id": "test://synthetic/gk-807",
        },
        "confirmed": confirmed,
        "confirmed_at": confirmed_at,
    }


def _settings(*, laws_dir: Path, corpus_path: Path, registry_path: Path) -> Settings:
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        laws_dir=laws_dir,
        laws_corpus_path=corpus_path,
        law_editions_registry_path=registry_path,
    )


def _pack() -> EvidencePack:
    pack = EvidencePack(case_number="SYNTH-PERIOD-001")
    pack.items.append(
        EvidenceItem(
            category="claims",
            text="Синтетический тестовый материал дела (не реальные данные).",
            source_document="01_claim.txt",
            source_type="CLAIM",
            order=1,
        )
    )
    return pack


def _draft(citing_text: str) -> DraftResult:
    return DraftResult(
        case_number="SYNTH-PERIOD-001",
        sections=[
            SectionDraft(
                key="motive",
                name="Мотивировочная часть",
                text=citing_text,
                is_mock=False,
            )
        ],
    )


def _law_issues(report: VerificationReport) -> list[Issue]:
    return [
        issue
        for issue in report.issues
        if issue.type in {IssueType.LAW_NOT_FOUND, IssueType.NORM_EDITION_UNVERIFIED}
    ]


def test_confirmed_edition_in_period_does_not_trigger_false_unverified(tmp_path: Path) -> None:
    """Дата события внутри подтверждённого периода: норма применяется, без ложного fail-closed."""
    registry_path = _write_registry(
        tmp_path / "registry.json",
        [_confirmed_entry(effective_from="2020-01-01", effective_to="2022-12-31")],
    )
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()
    corpus_path = tmp_path / "laws.jsonl"
    corpus_path.write_text("", encoding="utf-8")
    settings = _settings(laws_dir=laws_dir, corpus_path=corpus_path, registry_path=registry_path)

    registry = LawRegistry.load(
        laws_dir, corpus_path=corpus_path, editions_registry_path=registry_path
    )
    norm = registry.norms["ГК"]["807"]
    assert norm.edition_verified is True
    assert norm.is_in_force(date(2021, 6, 1)) is True

    report = verify_draft(
        _draft("По договору займа применяются положения ст. 807 ГК РФ."),
        _pack(),
        settings=settings,
        as_of=date(2021, 6, 1),
    )

    assert _law_issues(report) == []
    # Общее состояние проверки не должно деградировать из-за этой нормы.
    assert not any(issue.type is IssueType.NORM_EDITION_UNVERIFIED for issue in report.issues)


def test_event_date_outside_confirmed_period_is_fail_closed(tmp_path: Path) -> None:
    """Дата события вне подтверждённого периода: норма не считается действующей (fail-closed).

    По фактическому поведению verify_draft: при подтверждённых периодах, но дате события
    вне их, норма не выбирается как действующая и фиксируется LAW_NOT_FOUND с причиной
    "не действует на дату события ..." (needs_review=True из-за HIGH severity).
    """
    registry_path = _write_registry(
        tmp_path / "registry.json",
        [_confirmed_entry(effective_from="2020-01-01", effective_to="2022-12-31")],
    )
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()
    corpus_path = tmp_path / "laws.jsonl"
    corpus_path.write_text("", encoding="utf-8")
    settings = _settings(laws_dir=laws_dir, corpus_path=corpus_path, registry_path=registry_path)

    registry = LawRegistry.load(
        laws_dir, corpus_path=corpus_path, editions_registry_path=registry_path
    )
    norm = registry.norms["ГК"]["807"]
    before = date(2019, 12, 31)
    after = date(2023, 1, 1)
    assert norm.is_in_force(before) is False
    assert norm.is_in_force(after) is False
    # Реестр редакций тоже не возвращает запись вне периода.
    reg = load_registry(registry_path)
    assert lookup("ГК РФ", "807", before, registry=reg) is None
    assert lookup("ГК РФ", "807", after, registry=reg) is None

    before_report = verify_draft(
        _draft("Спор возник до периода действия нормы: ст. 807 ГК РФ."),
        _pack(),
        settings=settings,
        as_of=before,
    )
    after_report = verify_draft(
        _draft("Спор возник после периода действия нормы: ст. 807 ГК РФ."),
        _pack(),
        settings=settings,
        as_of=after,
    )

    for report, event_date in ((before_report, before), (after_report, after)):
        assert report.needs_review is True
        law_issues = _law_issues(report)
        assert len(law_issues) == 1
        issue = law_issues[0]
        # Фактическое поведение кода: вне периода подтверждённой редакции —
        # LAW_NOT_FOUND (не NORM_EDITION_UNVERIFIED) с явным указанием даты.
        assert issue.type is IssueType.LAW_NOT_FOUND
        assert "не действует на дату события" in issue.reason
        assert event_date.isoformat() in issue.reason
        assert "807" in issue.reason
        assert "ГК" in issue.reason


def test_unconfirmed_record_is_not_treated_as_confirmed(tmp_path: Path) -> None:
    """Запись confirmed=false не подтверждает редакцию и не создаёт подтверждённый период."""
    registry_path = _write_registry(
        tmp_path / "registry.json",
        [
            _confirmed_entry(
                confirmed=False,
                confirmed_at=None,
                edition_label="Синтетическая НЕподтверждённая редакция",
            )
        ],
    )
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()
    corpus_path = tmp_path / "laws.jsonl"
    corpus_path.write_text("", encoding="utf-8")

    reg = load_registry(registry_path)
    # Реестр lookup учитывает только confirmed записи.
    assert lookup("ГК РФ", "807", date(2021, 6, 1), registry=reg) is None

    loaded = LawRegistry.load(
        laws_dir, corpus_path=corpus_path, editions_registry_path=registry_path
    )
    # Не подтверждённая запись не должна превращаться в подтверждённую норму с периодом.
    assert "ГК" not in loaded.norms or "807" not in loaded.norms.get("ГК", {})


def test_effective_date_boundaries_are_inclusive(tmp_path: Path) -> None:
    """Границы периода включительные: effective_from и effective_to считаются действующими."""
    registry_path = _write_registry(
        tmp_path / "registry.json",
        [_confirmed_entry(effective_from="2020-01-01", effective_to="2022-12-31")],
    )
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()
    corpus_path = tmp_path / "laws.jsonl"
    corpus_path.write_text("", encoding="utf-8")
    settings = _settings(laws_dir=laws_dir, corpus_path=corpus_path, registry_path=registry_path)

    registry = LawRegistry.load(
        laws_dir, corpus_path=corpus_path, editions_registry_path=registry_path
    )
    norm = registry.norms["ГК"]["807"]

    # По коду Norm.is_in_force: start включительно (moment < start -> False),
    # end включительно (moment > end -> False). Обе границы должны проходить.
    assert norm.is_in_force(date(2020, 1, 1)) is True
    assert norm.is_in_force(date(2022, 12, 31)) is True

    reg = load_registry(registry_path)
    assert lookup("ГК РФ", "807", date(2020, 1, 1), registry=reg) is not None
    assert lookup("ГК РФ", "807", date(2022, 12, 31), registry=reg) is not None

    for boundary in (date(2020, 1, 1), date(2022, 12, 31)):
        report = verify_draft(
            _draft("Проверка границы периода действия: ст. 807 ГК РФ."),
            _pack(),
            settings=settings,
            as_of=boundary,
        )
        assert _law_issues(report) == [], boundary.isoformat()
