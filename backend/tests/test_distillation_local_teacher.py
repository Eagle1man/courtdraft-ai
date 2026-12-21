"""Тесты локального учителя на базе LLMProvider проекта."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.schema import (
    Difficulty,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
)
from app.distillation.teacher.base import TeacherError
from app.distillation.teacher.local import LocalTeacher
from app.llm.base import LLMRequest, LLMResponse, LLMUsage


class FakeProvider:
    """Простой провайдер для тестов LocalTeacher."""

    name = "fake"

    def __init__(
        self,
        *,
        text: str = '{"ok": true}',
        prompt_tokens: int = 10,
        completion_tokens: int = 20,
        model: str | None = "fake-model",
        health_result: bool = True,
        raise_on_generate: Exception | None = None,
        raise_on_health: Exception | None = None,
    ) -> None:
        self.text = text
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        if model is not None:
            self.model = model
        self.health_result = health_result
        self.raise_on_generate = raise_on_generate
        self.raise_on_health = raise_on_health
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self.raise_on_generate is not None:
            raise self.raise_on_generate
        return LLMResponse(
            text=self.text,
            usage=LLMUsage(
                prompt_tokens=self.prompt_tokens,
                completion_tokens=self.completion_tokens,
            ),
            model=self.model if isinstance(getattr(self, "model", None), str) else "fake-model",
            provider=self.name,
            is_mock=False,
        )

    async def health(self) -> bool:
        if self.raise_on_health is not None:
            raise self.raise_on_health
        return self.health_result


def _make_task(
    *,
    expected_output_schema: dict[str, object] | None = None,
) -> TaskRecord:
    return TaskRecord(
        task_id="task-001",
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=SourceMode.SYNTHETIC,
        difficulty=Difficulty.EASY,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        input={"text": "Истец просил взыскать 1000 руб."},
        expected_output_schema=expected_output_schema or {},
    )


def _make_request(
    *,
    instruction: str = "Извлеки факты из текста",
    system_prompt: str = "Ты учитель.",
    expected_output_schema: dict[str, object] | None = None,
) -> TeacherRequest:
    return TeacherRequest(
        request_id="req-001",
        task=_make_task(expected_output_schema=expected_output_schema),
        system_prompt=system_prompt,
        instruction=instruction,
        max_tokens=256,
        temperature=0.1,
    )


async def test_successful_json_response_has_parsed() -> None:
    provider = FakeProvider(text='{"facts": ["a"]}')
    teacher = LocalTeacher(provider, now=lambda: datetime(2026, 5, 1, tzinfo=UTC))

    response = await teacher.generate(_make_request())

    assert response.parsed == {"facts": ["a"]}
    assert response.error is None


async def test_non_json_response_keeps_raw_text() -> None:
    provider = FakeProvider(text="не json")
    teacher = LocalTeacher(provider)

    response = await teacher.generate(_make_request())

    assert response.parsed is None
    assert response.raw_text == "не json"
    assert response.error is None


async def test_provider_exception_becomes_teacher_error() -> None:
    provider = FakeProvider(raise_on_generate=RuntimeError("boom"))
    teacher = LocalTeacher(provider)

    with pytest.raises(TeacherError):
        await teacher.generate(_make_request())


async def test_health_true_and_false() -> None:
    healthy = LocalTeacher(FakeProvider(health_result=True))
    unhealthy = LocalTeacher(FakeProvider(health_result=False))

    assert await healthy.health() is True
    assert await unhealthy.health() is False


async def test_health_exception_returns_false() -> None:
    provider = FakeProvider(raise_on_health=RuntimeError("down"))
    teacher = LocalTeacher(provider)

    assert await teacher.health() is False


async def test_provider_name_contains_provider_class() -> None:
    provider = FakeProvider(text='{"ok": true}')
    teacher = LocalTeacher(provider)

    response = await teacher.generate(_make_request())

    assert "FakeProvider" in response.provider
    assert response.provider == "local:FakeProvider"


async def test_model_taken_from_provider_when_present() -> None:
    provider = FakeProvider(text='{"ok": true}', model="qwen-local")
    teacher = LocalTeacher(provider)

    response = await teacher.generate(_make_request())

    assert response.model == "qwen-local"


async def test_prompt_contains_json_instruction_when_schema_not_empty() -> None:
    provider = FakeProvider(text='{"ok": true}')
    teacher = LocalTeacher(provider)
    schema = {"type": "object", "properties": {"facts": {"type": "array"}}}

    await teacher.generate(_make_request(expected_output_schema=schema))

    assert provider.requests
    sent = provider.requests[0]
    prompt_text = "\n".join(m.content for m in sent.messages)
    assert "Верни только JSON" in prompt_text


async def test_latency_and_tokens_non_negative() -> None:
    provider = FakeProvider(text="ответ", prompt_tokens=0, completion_tokens=0)
    teacher = LocalTeacher(provider)

    response = await teacher.generate(_make_request())

    assert response.latency_ms >= 0
    assert response.tokens_in >= 0
    assert response.tokens_out >= 0
    assert response.tokens_in > 0
    assert response.tokens_out > 0
