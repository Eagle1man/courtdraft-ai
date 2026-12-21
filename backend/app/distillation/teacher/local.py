"""Локальный учитель: обёртка над существующим LLMProvider проекта.

Не создаёт второй фабрики провайдеров и не делает прямых HTTP-вызовов.
Вся генерация делегируется переданному LLMProvider.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.distillation.schema import TeacherRequest, TeacherResponse
from app.distillation.teacher.base import TeacherError
from app.llm.base import LLMMessage, LLMProvider, LLMRequest


class LocalTeacher:
    """Учитель, использующий локальный/проектный LLMProvider."""

    name = "local"

    def __init__(
        self,
        provider: LLMProvider,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._provider = provider
        self._now = now if now is not None else lambda: datetime.now(UTC)

    async def health(self) -> bool:
        """Проверяет доступность провайдера. Любая ошибка -> False."""
        try:
            return bool(await self._provider.health())
        except Exception:
            return False

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        """Генерирует ответ учителя через LLMProvider проекта."""
        instruction = request.instruction
        if request.task.expected_output_schema:
            instruction = f"{instruction}\n\nВерни только JSON по схеме."

        prompt = f"{request.system_prompt}\n\n{instruction}"
        llm_request = LLMRequest(
            messages=[LLMMessage(role="user", content=prompt)],
            max_tokens=request.max_tokens,
            temperature=request.temperature,
        )

        started = time.perf_counter()
        try:
            llm_response = await self._provider.generate(llm_request)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            raise TeacherError(
                f"Ошибка провайдера {type(self._provider).__name__}: {exc}"
            ) from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        raw_text = llm_response.text
        parsed = self._try_parse_json(raw_text)

        tokens_in = llm_response.usage.prompt_tokens
        tokens_out = llm_response.usage.completion_tokens
        if tokens_in <= 0:
            tokens_in = max(1, len(prompt) // 4)
        if tokens_out <= 0:
            tokens_out = max(1, len(raw_text) // 4)

        provider_name = f"local:{type(self._provider).__name__}"
        model = getattr(self._provider, "model", "")
        if not isinstance(model, str):
            model = ""

        return TeacherResponse(
            request_id=request.request_id,
            provider=provider_name,
            model=model,
            raw_text=raw_text,
            parsed=parsed,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=max(0, latency_ms),
            created_at=self._now(),
        )

    @staticmethod
    def _try_parse_json(text: str) -> dict[str, Any] | None:
        """Пытается разобрать JSON-объект из текста ответа."""
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            return None
        return value if isinstance(value, dict) else None
