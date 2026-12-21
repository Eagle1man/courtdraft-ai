"""Манифест: сборка, misses вместо выброса, дедуп, валидация раздела 14."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from manifest import (
    PracticeCandidate,
    build_manifest,
    build_result,
    make_stats,
    validate_manifest,
)
from models import (
    CaptchaBlocked,
    CurrentEdition,
    Manifest,
    Miss,
    NormResult,
    PracticeItem,
)

TODAY = date.today()
GENERATED_AT = datetime(2026, 12, 11, 6, 10, tzinfo=UTC)
HASH = "a" * 64


def _candidate(**overrides: object) -> PracticeCandidate:
    payload: dict[str, object] = {
        "doc_ref": "docs_00001",
        "title": "Кассационное определение Верховного Суда РФ № 5-УА26-12",
        "court": "Верховный Суд РФ",
        "instance": "кассация",
        "date": TODAY - timedelta(days=30),
        "level": "кассация ВС",
        "trust": "official",
        "articles": ("ст. 75 УПК",),
        "summary_auto": "Суд признал доказательство недопустимым. Вывод мотивирован.",
    }
    payload.update(overrides)
    return PracticeCandidate.model_validate(payload)


def _unchanged(ref: str = "ст. 75 УПК") -> NormResult:
    return NormResult(
        ref=ref,
        status="unchanged_since_2026-03-14",
        current_edition=CurrentEdition(in_force_from=date(2018, 10, 30), anchor_hash=HASH),
    )


def test_build_manifest_with_practice_and_norms() -> None:
    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        norms=[_unchanged()],
        practice=[_candidate()],
    )
    manifest = build_manifest(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        results=[result],
        stats=make_stats(fetched=10, new=1, duplicates=8, rejected=1),
    )

    assert manifest.tasks_done == 1
    assert manifest.results[0].practice[0].doc_ref == "docs_00001"
    assert manifest.results[0].practice[0].needs_manual_check is False


def test_incomplete_requisites_become_miss() -> None:
    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        practice=[_candidate(court=None)],
    )

    assert result.practice == []
    assert len(result.misses) == 1
    assert result.misses[0].suggestion == "ручной поиск в официальной карточке"


def test_future_practice_date_becomes_miss() -> None:
    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        practice=[_candidate(date=TODAY + timedelta(days=10))],
    )

    assert result.practice == []
    assert result.misses


def test_practice_without_case_number_becomes_miss() -> None:
    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        practice=[_candidate(title="Кассационное определение по вопросу экспертизы")],
    )

    assert result.practice == []
    assert result.misses


def test_duplicate_doc_ref_prefers_official_trust() -> None:
    aggregator = _candidate(trust="aggregator")
    official = _candidate()

    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        practice=[aggregator, official],
    )

    assert len(result.practice) == 1
    assert result.practice[0].trust == "official"


def test_misses_and_captcha_are_deduplicated() -> None:
    miss = Miss(what="практика по ст. 199 УПК", reason="не найдено", suggestion="ручной поиск")
    captcha = CaptchaBlocked(domain="bsr.sudrf.ru", until=date(2026, 12, 12))

    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        misses=[miss, miss],
        captcha_blocked=[captcha, captcha],
    )

    assert len(result.misses) == 1
    assert len(result.captcha_blocked) == 1


def test_practice_is_sorted_by_date_desc() -> None:
    older = _candidate(doc_ref="docs_00001", date=TODAY - timedelta(days=60))
    newer = _candidate(
        doc_ref="docs_00002",
        title="Апелляционное определение № 2-1/2025",
        date=TODAY - timedelta(days=10),
    )

    result = build_result(task_id="nt_7f3a9c2e_20261210", practice=[older, newer])

    assert [item.doc_ref for item in result.practice] == ["docs_00002", "docs_00001"]


def test_norm_result_changed_requires_change_date() -> None:
    with pytest.raises(ValidationError):
        NormResult(ref="ст. 199 УПК", status="changed_after_2026-03-14")


def test_norm_result_unchanged_requires_current_edition() -> None:
    with pytest.raises(ValidationError):
        NormResult(ref="ст. 75 УПК", status="unchanged_since_2026-03-14")


def test_summary_is_limited_to_three_sentences() -> None:
    with pytest.raises(ValidationError):
        PracticeItem(
            doc_ref="docs_00001",
            title="Кассационное определение № 5-УА26-12",
            court="Верховный Суд РФ",
            instance="кассация",
            date=TODAY - timedelta(days=10),
            level="кассация ВС",
            trust="official",
            articles=("ст. 75 УПК",),
            summary_auto="Первое. Второе. Третье. Четвёртое.",
        )


def test_manifest_roundtrip_through_validate() -> None:
    result = build_result(task_id="nt_7f3a9c2e_20261210", norms=[_unchanged()])
    manifest = build_manifest(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        results=[result],
        stats=make_stats(fetched=1, new=1, duplicates=0, rejected=0),
    )

    restored = validate_manifest(manifest.model_dump(mode="json"))

    assert restored == manifest


def test_manifest_rejects_duplicate_task_ids() -> None:
    result = build_result(task_id="nt_7f3a9c2e_20261210")
    with pytest.raises(ValidationError):
        Manifest(
            package_id="pkg_week_2026-W50",
            generated_at=GENERATED_AT,
            tasks_done=2,
            results=[result, result],
            stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
        )


def test_judge_practice_is_ranked_by_norm_overlap() -> None:
    key = "jg_0123456789abcdef"
    low = _candidate(
        doc_ref="docs_00001",
        judge_key=key,
        norm_overlap=1,
        date=TODAY - timedelta(days=1),
    )
    high = _candidate(
        doc_ref="docs_00002",
        judge_key=key,
        norm_overlap=3,
        date=TODAY - timedelta(days=30),
    )
    neutral = _candidate(doc_ref="docs_00003", date=TODAY - timedelta(days=2))

    result = build_result(
        task_id="nt_7f3a9c2e_20261210",
        practice=[low, high, neutral],
        judge_key=key,
    )

    assert [item.doc_ref for item in result.practice] == [
        "docs_00002",
        "docs_00001",
        "docs_00003",
    ]
    assert result.practice[0].norm_overlap == 3
    assert result.practice[0].judge_key == key
    assert result.judge_key == key
