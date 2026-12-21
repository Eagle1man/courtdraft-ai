"""Подключённые детекторы уголовного контура: 48 часов и пропуски детализации.

Раньше `detention_check` и `billing_gaps` существовали только в тестах и
приёмочном скрипте: оркестратор их не вызывал, поэтому находки не попадали
в результат анализа. Здесь проверяется и разбор текста, и то, что находки
доходят до `AnalysisResult`.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.config import Settings
from app.criminal import skills
from app.criminal.agent import run_analysis
from app.criminal.vault import CaseVault
from app.verification.laws import LawRegistry

DETENTION_START = "Время фактического задержания: 12.01.2026, 10 ч 05 мин."


def _detention_text(end: str) -> str:
    return f"Протокол задержания. {DETENTION_START} {end}"


async def _analyze(texts: dict[str, str]):  # noqa: ANN202
    return await run_analysis(
        case_id="case-1",
        texts=texts,
        vault=CaseVault.build("case-1", list(texts.values())),
        settings=Settings(),
        registry=LawRegistry(),
    )


# ── 48 часов задержания ───────────────────────────────────────────────────


def test_detention_moments_are_parsed_as_naive_datetimes() -> None:
    start, end = skills.parse_detention_moments(
        _detention_text("Освобождён: 15.01.2026, 11 ч 05 мин.")
    )

    assert start == datetime(2026, 1, 12, 10, 5)
    assert end == datetime(2026, 1, 15, 11, 5)
    assert start is not None and start.tzinfo is None


def test_73_hours_is_blocked() -> None:
    start, end = skills.parse_detention_moments(
        _detention_text("Освобождён: 15.01.2026, 11 ч 05 мин.")
    )
    assert start is not None and end is not None

    finding = skills.detention_check(start, end)

    assert finding is not None
    assert finding.code == "DETENTION_OVER_48H"
    assert finding.severity is skills.Severity.BLOCK


def test_47_hours_is_not_blocked() -> None:
    text = _detention_text("Предъявлено обвинение: 14.01.2026, 09 ч 05 мин.")
    start, end = skills.parse_detention_moments(text)
    assert start is not None and end is not None

    finding = skills.detention_check(start, end)

    assert finding is not None
    assert finding.code == "DETENTION_OK"
    assert finding.severity is not skills.Severity.BLOCK


async def test_agent_reports_detention_overrun() -> None:
    result = await _analyze({
        "protocol.txt": _detention_text("Освобождён: 15.01.2026, 11 ч 05 мин."),
    })

    finding = next(
        item for item in result.findings_view() if item.code == "DETENTION_OVER_48H"
    )
    assert finding.severity is skills.Severity.BLOCK


async def test_agent_does_not_block_without_detention_data() -> None:
    result = await _analyze({"protocol.txt": "Протокол допроса от 15.03.2024."})

    codes = [finding.code for finding in result.findings_view()]
    assert not any(code.startswith("DETENTION_") for code in codes)


# ── Пропуски в детализации ────────────────────────────────────────────────

BILLING = (
    "13.03.2026; 10:15:00; +79161234567; 120\n"
    "16.03.2026; 11:20:30; +79161234567; 60\n"
)


def test_billing_parser_reads_strict_lines() -> None:
    records = skills.parse_billing_documents({"billing.txt": BILLING})

    assert [record.duration_sec for record in records] == [120, 60]
    assert skills.billing_window(records) == (records[0].when, records[1].when)


def test_billing_gap_between_14_and_15_march_is_reported() -> None:
    records = skills.parse_billing_documents({"billing.txt": BILLING})
    assert records

    findings = skills.billing_gaps(records, skills.billing_window(records))

    assert [finding.code for finding in findings] == ["BILLING_DAY_GAPS"]
    assert "2 дн." in findings[0].reason


async def test_agent_reports_billing_day_gaps() -> None:
    result = await _analyze({"billing.txt": BILLING})

    assert "BILLING_DAY_GAPS" in [finding.code for finding in result.findings_view()]


async def test_agent_is_silent_without_billing_data() -> None:
    result = await _analyze({"claim.txt": "Исковое заявление о взыскании долга."})

    codes = [finding.code for finding in result.findings_view()]
    assert not any(code.startswith("BILLING_") for code in codes)


# ── Битые форматы не должны ронять анализ ─────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "Время фактического задержания: 12.01.2026.",  # дата без времени
        "Время фактического задержания: 10 ч 05 мин.",  # время без даты
        "Время фактического задержания: 31.02.2026, 10 ч 05 мин.",  # нет такой даты
        "Время фактического задержания: 12.01.2026, 25 ч 05 мин.",  # нет такого часа
        "Время фактического задержания — 12.01.2026 10:05.",  # другой формат
    ],
)
def test_broken_detention_format_is_ignored(text: str) -> None:
    assert skills.parse_detention_moments(text) == (None, None)


def test_broken_billing_line_is_ignored() -> None:
    assert skills.parse_billing_documents({"billing.txt": "13.03.2026; 10:15; 123; abc"}) == []
