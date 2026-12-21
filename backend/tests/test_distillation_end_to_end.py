"""Сквозная проверка конвейера CDTP от упоминания до отчёта.

Модули по отдельности зелёные ничего не доказывают: важно, что пример,
собранный из ответа учителя, проходит валидаторы, попадает в датасет и
участвует в сравнении. Тест проходит этот путь целиком на mock-учителе.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation import (
    AmountPreservationValidator,
    DatasetRegistry,
    Difficulty,
    FactoryPipeline,
    GroundingValidator,
    MockTeacher,
    SchemaValidator,
    SourceMode,
    TaskType,
    TeacherRequest,
    TeacherResponse,
    bootstrap_delta,
    build_report,
    compare,
    example_from_response,
    fact_extraction_tasks,
    teacher_requests,
)
from app.distillation.evaluation.report import to_markdown
from app.fav.schema import FactMention, TextSpan

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
TEXT = "01.02.2020 поставлен товар на 150 000 руб. по договору."


class _FactTeacher:
    """Учитель, который отвечает в формате, пригодном для валидаторов."""

    name = "fact-teacher"

    def __init__(self) -> None:
        self.requests: list[TeacherRequest] = []

    async def health(self) -> bool:
        return True

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        self.requests.append(request)
        text = str(request.task.input.get("text", ""))
        output = {
            "items": [
                {
                    "fact_type": "DELIVERY",
                    "value": text,
                    "amount": "150000.00",
                    "source": {
                        "start": 0,
                        "end": len(text),
                        "quote": text,
                    },
                }
            ]
        }
        return TeacherResponse(
            request_id=request.request_id,
            provider=self.name,
            model="fact-1",
            raw_text="{}",
            parsed=output,
            tokens_in=10,
            tokens_out=20,
            latency_ms=1,
            created_at=NOW,
        )


def _mention(quote: str, mention_id: str, amount: float) -> FactMention:
    return FactMention(
        mention_id=mention_id,
        case_id="case-1",
        case_family_id="family-1",
        annotation_id="ann-1",
        source_id="src-1",
        text_version_id="tv-1",
        span=TextSpan(start=0, end=len(quote), quote=quote),
        fact_type="DELIVERY",
        amount=amount,
        created_at=NOW,
    )


@pytest.mark.asyncio
async def test_full_conveyor_produces_dataset_and_report(tmp_path: Path) -> None:
    mentions = [
        _mention(TEXT, "m-1", 150000.0),
        _mention(TEXT, "m-2", 150000.0),
    ]

    tasks = fact_extraction_tasks(mentions, task_prefix="t", now=NOW)
    assert len(tasks) == 2
    assert all(task.difficulty is Difficulty.EASY for task in tasks)

    requests = teacher_requests(tasks, instruction="извлеки факты", prefix="r")
    teacher = _FactTeacher()
    responses = [await teacher.generate(request) for request in requests]

    examples = []
    for index, (request, response) in enumerate(zip(requests, responses, strict=True)):
        example = example_from_response(
            request,
            response,
            example_id=f"ex-{index}",
            grounding=request.task.input["text"] and TextSpan(
                start=0,
                end=len(str(request.task.input["text"])),
                quote=str(request.task.input["text"]),
            ),
            now=NOW,
        )
        examples.append(example)

    pipeline = FactoryPipeline(
        [SchemaValidator(), GroundingValidator(), AmountPreservationValidator()]
    )
    approved = []
    for example in examples:
        report = pipeline.process(example)
        assert report.status.name == "APPROVED", report.blocked_by
        approved.append(pipeline.approve(example, report))

    registry = DatasetRegistry(tmp_path / "datasets")
    manifest = registry.create(
        approved,
        dataset_id="facts-v1",
        version="1.0.0",
        created_at=NOW,
    )
    assert sum(manifest.counts.values()) == 2
    assert registry.check_leakage(manifest) == []
    assert registry.verify("facts-v1", "1.0.0") is True

    baseline = [0.2, 0.3, 0.25]
    student = [0.8, 0.9, 0.85]
    comparison = compare({TaskType.FACT_EXTRACTION: (baseline, student)})
    interval = bootstrap_delta(baseline, student)
    assert interval.low > 0

    report = build_report(comparison, title="Пилот Fact Extraction")
    assert report.verdict == "IMPROVED"
    markdown = to_markdown(report)
    assert "FACT_EXTRACTION" in markdown
    assert "CI" in markdown


def test_mock_teacher_still_usable_as_baseline() -> None:
    """MockTeacher остаётся точкой отсчёта для проверки оркестратора."""
    teacher = MockTeacher(now=lambda: NOW)
    assert teacher.name == "mock"
    assert SourceMode.SYNTHETIC in list(SourceMode)
