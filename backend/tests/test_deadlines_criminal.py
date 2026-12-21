"""Уголовные процессуальные сроки (УПК РФ): расчёт, границы, переносы.

Проверяем не «формулу вообще», а ст. 128 УПК РФ: течение со следующих
суток, перенос окончания с нерабочего дня, особую точку отсчёта для
осуждённого под стражей и честный `unknown`, когда даты нет.
"""

from __future__ import annotations

import json
from datetime import date

from app.verification.deadlines import (
    DEFAULT_RULES,
    RULES,
    SCHEDULE_PATH,
    DeadlineInput,
    compute_expiry,
    evaluate,
    load_rules,
    resolve_rule,
    rule_by_id,
    schedule_meta,
)


def _evaluate(kind: str, start: str, filed: str, **kwargs: object):  # type: ignore[no-untyped-def]
    return evaluate(
        DeadlineInput(
            kind=kind,  # type: ignore[arg-type]
            process="criminal",
            start_date=start,
            filed_date=filed,
            **kwargs,  # type: ignore[arg-type]
        )
    )


class TestCriminalAppeal:
    def test_fifteen_days_boundary_is_not_expired(self) -> None:
        # 01.06.2026 — понедельник; отсчёт со 02.06, 15 суток — 17.06.
        report = _evaluate("criminal_appeal", "2026-06-01", "2026-06-17")
        assert report.status == "near"
        assert report.expires_on == "2026-06-17"
        assert report.days_left == 0

    def test_fifteen_days_overdue(self) -> None:
        report = _evaluate("criminal_appeal", "2026-06-01", "2026-06-18")
        assert report.status == "expired"
        assert report.days_left == -1
        assert "срок истёк" in report.reasons[0]

    def test_weekend_expiry_moves_to_monday(self) -> None:
        # Приговор 01.05.2026: 02.05 + 15 = 17.05 (воскресенье) -> 18.05.
        report = _evaluate("criminal_appeal", "2026-05-01", "2026-05-18")
        assert report.expires_on == "2026-05-18"
        assert report.days_left == 0

    def test_detained_counts_from_copy_delivery(self) -> None:
        report = _evaluate(
            "criminal_appeal",
            "2026-06-01",
            "2026-06-26",
            detained=True,
            copy_served_date="2026-06-10",
        )
        assert report.start_date == "2026-06-10"
        assert report.expires_on == "2026-06-26"
        assert report.days_left == 0

    def test_detained_without_copy_date_is_unknown(self) -> None:
        report = _evaluate("criminal_appeal", "2026-06-01", "2026-06-20", detained=True)
        assert report.status == "unknown"
        assert "copy_served_date_missing" in report.reasons[0]

    def test_detained_with_bad_copy_date_is_unknown(self) -> None:
        report = _evaluate(
            "criminal_appeal",
            "2026-06-01",
            "2026-06-20",
            detained=True,
            copy_served_date="10.06.2026",
        )
        assert report.status == "unknown"
        assert "copy_served_date_not_parsed" in report.reasons[0]

    def test_copy_date_without_detained_is_ignored(self) -> None:
        # Признак стражи не выставлен: срок считается от приговора,
        # но в caveats видно, что дата вручения копии передана и не учтена.
        report = _evaluate(
            "criminal_appeal",
            "2026-06-01",
            "2026-06-20",
            copy_served_date="2026-06-10",
        )
        assert report.start_date == "2026-06-01"
        assert report.expires_on == "2026-06-17"
        assert any("не установлен" in caveat for caveat in report.caveats)


class TestCriminalCassation:
    def test_three_months_and_weekend_roll(self) -> None:
        # 30.04.2026 -> следующие сутки 01.05 + 3 месяца = 01.08 (суббота) -> 03.08.
        report = _evaluate("criminal_cassation", "2026-04-30", "2026-08-03")
        assert report.expires_on == "2026-08-03"
        assert report.days_left == 0

    def test_three_months_overdue(self) -> None:
        report = _evaluate("criminal_cassation", "2026-04-30", "2026-08-04")
        assert report.status == "expired"
        assert report.days_left == -1


class TestCriminalRemarks:
    def test_three_days_boundary(self) -> None:
        # 01.06 + 1 сутки = 02.06, ещё 3 суток = 05.06 (пятница).
        report = _evaluate("criminal_remarks", "2026-06-01", "2026-06-05")
        assert report.expires_on == "2026-06-05"
        assert report.days_left == 0

    def test_three_days_weekend_roll(self) -> None:
        # 03.06 -> 04.06 + 3 = 07.06 (воскресенье) -> 08.06 (понедельник).
        report = _evaluate("criminal_remarks", "2026-06-03", "2026-06-08")
        assert report.expires_on == "2026-06-08"
        assert report.days_left == 0

    def test_three_days_overdue(self) -> None:
        report = _evaluate("criminal_remarks", "2026-06-03", "2026-06-09")
        assert report.status == "expired"


class TestCriminalDetention:
    def test_forty_eight_hours_boundary(self) -> None:
        report = _evaluate("criminal_detention", "2026-06-01", "2026-06-03")
        assert report.expires_on == "2026-06-03"
        assert report.days_left == 0
        assert report.rule is not None
        assert report.rule["period"]["hours"] == 48

    def test_forty_eight_hours_overdue(self) -> None:
        report = _evaluate("criminal_detention", "2026-06-01", "2026-06-04")
        assert report.status == "expired"
        assert report.days_left == -1

    def test_detention_is_not_rolled_from_weekend(self) -> None:
        rule = rule_by_id("criminal_detention")
        assert rule is not None
        # Суббота 06.06 + 48 часов = понедельник 08.06; переноса «ещё на день» нет.
        assert compute_expiry(rule, date(2026, 6, 6)).isoformat() == "2026-06-08"


class TestCriminalNoFixedTerm:
    def test_article_125_is_unknown_not_zero_days(self) -> None:
        report = _evaluate("criminal_125", "2026-06-01", "2026-06-01")
        assert report.status == "unknown"
        assert report.expires_on is None
        assert "term_not_fixed" in report.reasons[0]

    def test_article_125_stays_unknown_even_if_filed_late(self) -> None:
        report = _evaluate("criminal_125", "2026-06-01", "2027-06-01")
        assert report.status == "unknown"

    def test_criminal_other_requires_explicit_rule(self) -> None:
        report = _evaluate("criminal_other", "2026-06-01", "2026-06-10")
        assert report.status == "unknown"
        assert "term_not_fixed" in report.reasons[0]


class TestBackwardCompatibility:
    def test_civil_appeal_keeps_one_month_and_no_roll(self) -> None:
        # 31.01.2026 + 1 месяц = 28.02 (суббота). Гражданское правило
        # не переносит срок: поведение до изменения должно сохраниться.
        report = evaluate(
            DeadlineInput(
                kind="appeal",
                process="civil",
                start_date="2026-01-31",
                filed_date="2026-02-28",
            )
        )
        assert report.expires_on == "2026-02-28"
        assert report.days_left == 0
        assert not any("ст. 128" in caveat for caveat in report.caveats)

    def test_civil_limitation_three_years(self) -> None:
        report = evaluate(
            DeadlineInput(
                kind="limitation",
                start_date="2023-01-01",
                filed_date="2026-01-01",
            )
        )
        assert report.expires_on == "2026-01-01"
        assert report.status == "near"

    def test_arbitration_cassation_two_months(self) -> None:
        report = evaluate(
            DeadlineInput(
                kind="cassation",
                process="arbitration",
                start_date="2026-04-30",
                filed_date="2026-06-30",
            )
        )
        assert report.expires_on == "2026-06-30"

    def test_criminal_kind_does_not_leak_into_civil_resolution(self) -> None:
        assert resolve_rule("appeal", "criminal") is None
        assert resolve_rule("criminal_appeal", "criminal") is not None


class TestScheduleConfig:
    def test_config_exists_and_has_criminal_rules(self) -> None:
        payload = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
        assert payload["updated_at"] == "2026-12-10"
        assert "УПК РФ" in payload["edition"]
        ids = {rule["rule_id"] for rule in payload["rules"]}
        assert {
            "criminal_appeal",
            "criminal_cassation",
            "criminal_remarks",
            "criminal_125",
            "criminal_detention",
            "criminal_other",
        } <= ids

    def test_loaded_rules_match_default_set(self) -> None:
        assert {rule.rule_id for rule in RULES} == {rule.rule_id for rule in DEFAULT_RULES}

    def test_missing_config_falls_back_to_builtin(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        loaded = load_rules(tmp_path / "no-such-schedule.json")
        assert loaded == DEFAULT_RULES

    def test_corrupted_config_falls_back_to_builtin(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        broken = tmp_path / "schedule.json"
        broken.write_text("{not json", encoding="utf-8")
        assert load_rules(broken) == DEFAULT_RULES

    def test_schedule_meta_exposes_edition(self) -> None:
        meta = schedule_meta()
        assert meta["updated_at"] == "2026-12-10"
        edition = meta["edition"]
        assert isinstance(edition, dict)
        assert "УПК РФ" in edition
