"""Детерминированный учитель-заглушка для проверки конвейера CDTP.

Не делает сетевых вызовов и не обращается к LLM: ответ полностью определяется
входным запросом. Это позволяет тестировать пайплайн дистилляции на CPU-only
машине разработки до подключения реального провайдера.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

from app.distillation.schema import SourceMode, TeacherRequest, TeacherResponse
from app.distillation.teacher.base import TeacherError

_MAX_INSTRUCTION_LENGTH = 10_000


class MockTeacher:
    """Детерминированный провайдер учителя."""

    name = "mock"

    def __init__(
        self,
        *,
        model: str = "mock-teacher",
        tokens_per_call: int = 0,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.model = model
        self.tokens_per_call = tokens_per_call
        self._now = now if now is not None else lambda: datetime.now(UTC)

    async def health(self) -> bool:
        """Заглушка всегда готова."""
        return True

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        """Построить детерминированный ответ по запросу."""
        if len(request.instruction) > _MAX_INSTRUCTION_LENGTH:
            msg = (
                "Инструкция слишком длинная: "
                f"{len(request.instruction)} > {_MAX_INSTRUCTION_LENGTH}"
            )
            raise TeacherError(msg)

        payload: dict[str, object] = {
            "task_id": request.task.task_id,
            "task_type": request.task.task_type.value,
            "echo": request.instruction,
        }
        if (
            request.task.source_mode is not SourceMode.SYNTHETIC
            and request.task.input.get("teacher_approved") is not True
        ):
            # Политика отправки несинтетических данных живёт в отдельном модуле;
            # заглушка только помечает ответ, не блокируя проверку конвейера.
            payload["policy_note"] = "non-synthetic"

        raw_text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        parsed: dict[str, object] = dict(payload)

        tokens_in = max(1, (len(request.instruction) + len(request.system_prompt)) // 4)
        tokens_out = max(1, len(raw_text) // 4)
        if self.tokens_per_call > 0:
            # Явный override для тестов/калибровки; по умолчанию считаем по длине.
            tokens_in = self.tokens_per_call
            tokens_out = self.tokens_per_call

        return TeacherResponse(
            request_id=request.request_id,
            provider=self.name,
            model=self.model,
            raw_text=raw_text,
            parsed=parsed,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=0,
            created_at=self._now(),
        )
