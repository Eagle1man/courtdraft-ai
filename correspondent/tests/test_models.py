"""Модели задания и документа: инвариант отсутствия контекста дела."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Literal

import pytest
from pydantic import ValidationError

from models import (
    CASE_NUMBER_RE,
    DocCandidate,
    Filters,
    JudgeRef,
    Manifest,
    NormRef,
    TaskV2,
    generate_task_id,
)
from tests.helpers import make_task

MODES: tuple[tuple[Literal["case", "package"], str | None], ...] = (
    ("case", None),
    ("package", "pkg_week_2026-W50"),
)


def test_task_v2_roundtrip() -> None:
    task = make_task()
    restored = TaskV2.model_validate_json(task.model_dump_json())
    assert restored.task_id == task.task_id
    assert restored.mode == "case"
    assert restored.package_id is None
    assert restored.no_case_context is True
    assert restored.scope == "open_only"
    assert [norm.ref for norm in restored.norms] == ["ст. 75 ч.1 УПК", "ст. 199 УПК"]


def test_task_v2_defaults_to_case_mode() -> None:
    # Основной режим — «по делу»: пакет не запрашивается по умолчанию.
    task = make_task()
    assert task.mode == "case"
    assert task.package_id is None


def test_case_mode_without_package_id_is_valid() -> None:
    task = make_task(mode="case", package_id=None)
    assert task.mode == "case"
    assert task.package_id is None


def test_package_mode_requires_package_id() -> None:
    with pytest.raises(ValidationError):
        make_task(mode="package", package_id=None)


def test_case_mode_may_carry_package_id_for_grouping() -> None:
    # Пакет — опция: задание по делу можно сгруппировать для дедупликации
    # и учёта нагрузки. Номер пакета проверяется моделью и не несёт дела.
    task = make_task(mode="case", package_id="pkg_case_2026-001")
    assert task.mode == "case"
    assert task.package_id == "pkg_case_2026-001"


def test_task_v2_rejects_unknown_mode() -> None:
    payload = make_task().model_dump(mode="json")
    payload["mode"] = "batch"
    with pytest.raises(ValidationError):
        TaskV2.model_validate(payload)


def test_no_case_context_is_true_in_both_modes() -> None:
    for mode, package_id in MODES:
        task = make_task(mode=mode, package_id=package_id)
        assert task.no_case_context is True
        restored = TaskV2.model_validate_json(task.model_dump_json())
        assert restored.no_case_context is True


def test_no_case_context_cannot_be_disabled_in_either_mode() -> None:
    for mode, package_id in MODES:
        payload = make_task(mode=mode, package_id=package_id).model_dump(mode="json")
        payload["no_case_context"] = False
        with pytest.raises(ValidationError):
            TaskV2.model_validate(payload)


def test_task_id_is_surrogate_in_both_modes() -> None:
    for mode, package_id in MODES:
        task = make_task(mode=mode, package_id=package_id)
        assert CASE_NUMBER_RE.search(task.task_id) is None
        assert re.fullmatch(r"nt_[0-9a-z]{8,32}_\d{8}", task.task_id)


def test_task_v2_rejects_case_context() -> None:
    payload = make_task().model_dump(mode="json")
    payload["no_case_context"] = False
    with pytest.raises(ValidationError):
        TaskV2.model_validate(payload)


def test_task_v2_rejects_non_positive_window() -> None:
    created = datetime(2026, 12, 10, 3, tzinfo=UTC)
    with pytest.raises(ValidationError):
        make_task(created_at=created, expires_at=created)


def test_task_v2_rejects_lifetime_over_week() -> None:
    created = datetime(2026, 12, 10, 3, tzinfo=UTC)
    with pytest.raises(ValidationError):
        make_task(created_at=created, expires_at=created + timedelta(days=8))


def test_task_v2_rejects_case_number_in_task_id() -> None:
    with pytest.raises(ValidationError):
        make_task(task_id="nt_2-1/2024_20261210")


def test_task_v2_rejects_naive_datetime() -> None:
    with pytest.raises(ValidationError):
        make_task(
            created_at=datetime(2026, 12, 10, 3),
            expires_at=datetime(2026, 12, 17, 3),
        )


def test_generate_task_id_is_random_and_masked() -> None:
    identifiers = {generate_task_id(date(2026, 12, 10)) for _ in range(50)}
    assert len(identifiers) == 50
    assert all(re.fullmatch(r"nt_[0-9a-f]{8}_\d{8}", value) for value in identifiers)


def test_norm_ref_requires_code() -> None:
    with pytest.raises(ValidationError):
        NormRef(ref="статья 75", edition_as_of=date(2026, 3, 14))


def test_norm_ref_rejects_case_number() -> None:
    with pytest.raises(ValidationError):
        NormRef(ref="ст. 75 УПК 2-1/2024", edition_as_of=date(2026, 3, 14))


def test_filters_reject_case_number() -> None:
    with pytest.raises(ValidationError):
        Filters(region="дело № 2-1/2024")


def test_doc_candidate_requires_https() -> None:
    with pytest.raises(ValidationError):
        DocCandidate(
            url="http://pravo.gov.ru/document/1",
            kind="norm",
            text="Статья 75. Недопустимые доказательства",
            trust="official",
        )


def test_manifest_requires_matching_tasks_done() -> None:
    payload = {
        "package_id": "pkg_week_2026-W50",
        "generated_at": "2026-12-11T06:10:00+03:00",
        "tasks_done": 1,
        "results": [],
        "stats": {"fetched": 0, "new": 0, "duplicates": 0, "rejected": 0},
    }
    with pytest.raises(ValidationError):
        Manifest.model_validate(payload)


def _judge(**overrides: object) -> JudgeRef:
    payload: dict[str, object] = {
        "judge_key": "jg_0123456789abcdef",
        "court_code": "СОЮ-61",
        "profile_url": "https://sudact.ru/regular/judge/JdG123456/",
        "region": "Ростовская область",
    }
    payload.update(overrides)
    return JudgeRef.model_validate(payload)


def test_task_v2_carries_judge_by_key_not_name() -> None:
    task = make_task(judge=_judge())

    restored = TaskV2.model_validate_json(task.model_dump_json())

    assert restored.judge is not None
    assert restored.judge.judge_key == "jg_0123456789abcdef"
    assert restored.judge.court_code == "СОЮ-61"


def test_judge_profile_url_rejects_query_and_http() -> None:
    with pytest.raises(ValidationError):
        _judge(profile_url="https://sudact.ru/regular/judge/JdG123456/?case=2-1/2024")
    with pytest.raises(ValidationError):
        _judge(profile_url="http://sudact.ru/regular/judge/JdG123456/")


def test_judge_court_code_rejects_case_number() -> None:
    with pytest.raises(ValidationError):
        _judge(court_code="дело-2-1/2024")


def test_judge_key_format_is_enforced() -> None:
    with pytest.raises(ValidationError):
        _judge(judge_key="Иванов")
    with pytest.raises(ValidationError):
        _judge(judge_key="jg_xyz")
