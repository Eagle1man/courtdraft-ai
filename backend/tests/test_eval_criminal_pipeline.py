"""Тесты стенда замера уголовного пайплайна (P0+P1).

Проверяются ровно те свойства, ради которых стенд появился: частичная
приёмка, ремонт отклонённых пунктов, выбор best-of-N и отсутствие сети у
fake-провайдера.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from scripts.eval_criminal_pipeline import (
    CaseSpec,
    EvalError,
    EvalOptions,
    FakeScript,
    ScriptedProvider,
    builtin_cases,
    evaluate_case,
    load_cases,
    run_benchmark,
    selection_response,
)


def _case(script: FakeScript, *, case_id: str = "eval-test") -> CaseSpec:
    """Кейс с синтетическими документами встроенного набора."""
    return CaseSpec(
        case_id=case_id,
        documents=builtin_cases()[0].documents,
        fake=script,
    )


async def test_partial_acceptance_two_of_three() -> None:
    script = FakeScript(initial=(selection_response(1, 2, 999),))
    report = await evaluate_case(
        _case(script),
        provider=ScriptedProvider(script),
        options=EvalOptions(repair_attempts=0, best_of=1),
    )
    assert report.status == "PARTIAL"
    assert report.accepted == 2
    assert report.rejected == 1
    assert len(report.problems) == 1
    assert "999" in report.problems[0]
    assert report.pass_rate == pytest.approx(2 / 3)
    assert report.calls == 1
    assert report.repair_calls == 0


async def test_repair_fixes_rejected_item() -> None:
    script = FakeScript(
        initial=(selection_response(1, 2, 999),),
        repairs=(selection_response(3),),
    )
    report = await evaluate_case(
        _case(script),
        provider=ScriptedProvider(script),
        options=EvalOptions(repair_attempts=2, best_of=1),
    )
    assert report.status == "ACCEPTED"
    assert report.accepted == 3
    assert report.rejected == 0
    assert report.repaired == 1
    assert report.repair_calls == 1
    # Один первичный вызов плюс не больше repair_attempts попыток ремонта.
    assert report.calls <= 1 + 2
    assert report.calls == 2
    assert report.pass_rate == pytest.approx(1.0)


async def test_best_of_four_picks_most_accepted() -> None:
    script = FakeScript(
        initial=(
            selection_response(1),
            selection_response(1, 2, 3),
            selection_response(1, 2),
            selection_response(1),
        ),
    )
    report = await evaluate_case(
        _case(script),
        provider=ScriptedProvider(script),
        options=EvalOptions(repair_attempts=0, best_of=4),
    )
    assert report.calls == 4
    assert report.best_of_winner == 2
    assert report.accepted == 3
    assert report.rejected == 0
    assert report.status == "ACCEPTED"


async def test_best_of_one_makes_single_call() -> None:
    script = FakeScript(initial=(selection_response(1, 2, 3),))
    report = await evaluate_case(
        _case(script),
        provider=ScriptedProvider(script),
        options=EvalOptions(repair_attempts=0, best_of=1),
    )
    assert report.calls == 1
    assert report.best_of_winner == 1
    assert report.accepted == 3


async def test_fake_provider_does_not_touch_network(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError("fake-провайдер не должен ходить в сеть")

    # Если fake-путь хоть раз построит HTTP-клиент, тест упадёт.
    monkeypatch.setattr(httpx.AsyncClient, "request", _boom)
    monkeypatch.setattr(httpx.AsyncClient, "send", _boom)

    report = await run_benchmark(
        builtin_cases(),
        EvalOptions(provider="fake", repair_attempts=2, best_of=1),
    )
    assert len(report.cases) == len(builtin_cases())
    assert report.aggregate()["cases"] == len(builtin_cases())
    assert all(case.status in {"ACCEPTED", "PARTIAL"} for case in report.cases)


def test_load_cases_reports_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(EvalError, match="невалидный JSON"):
        load_cases(str(path))


def test_load_cases_reports_missing_file() -> None:
    with pytest.raises(EvalError, match="не найден"):
        load_cases("definitely-missing-cases.json")


async def test_empty_case_list_is_reported() -> None:
    with pytest.raises(EvalError, match="нет кейсов"):
        await run_benchmark([], EvalOptions())


async def test_ollama_without_model_is_reported_without_network() -> None:
    with pytest.raises(EvalError, match="не задана модель"):
        await run_benchmark(
            builtin_cases()[:1],
            EvalOptions(provider="ollama", model=""),
        )


def test_case_json_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "cases.json"
    path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "id": "json-01",
                        "documents": {"doc-1": "Защитник заявил ходатайство."},
                        "expected_facts": ["ходатайство"],
                        "fake": {
                            "initial": [selection_response(1)],
                            "repairs": [],
                        },
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cases = load_cases(str(path))
    assert len(cases) == 1
    assert cases[0].case_id == "json-01"
    assert cases[0].documents[0].source_type == "EVIDENCE"
    assert cases[0].expected_facts == ("ходатайство",)
    assert cases[0].fake is not None
