"""Прогресс генерации проекта: разделы сообщаются по мере работы.

Пользователь ждёт проект до 41 минуты. Один раздел пишется дольше десяти
минут, поэтому «процент» без номера раздела неотличим от зависания.
Здесь проверяется контракт между генератором и вызывающей стороной:
генератор сообщает этап и раздел, но без колбэка работает как раньше.
"""

from __future__ import annotations

import asyncio

from app.agents.draft_agent import generate_draft
from app.agents.draft_progress import DraftProgress
from app.agents.evidence_pack import EvidencePack
from app.llm.base import LLMResponse

_TEXT = (
    "Суд пришёл к выводу, что ответчик нарушил срок оплаты по договору "
    "поставки, и требование истца подлежит удовлетворению в заявленном "
    "размере."
)

TEMPLATE = {
    "name": "test",
    "sections": [
        {
            "key": "established",
            "name": "Установил",
            "purpose": "установленные обстоятельства",
            "prompt_hint": "Изложи установленные обстоятельства.",
            "evidence_categories": ["evidence"],
        },
        {
            "key": "motivating",
            "name": "Мотивировочная часть",
            "purpose": "оценка доказательств",
            "prompt_hint": "Изложи мотивы.",
            "evidence_categories": ["evidence"],
        },
    ],
}


class _FixedLLM:
    """Отвечает одним и тем же допустимым текстом."""

    name = "fixed"
    _model = "fixed"

    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, request):  # noqa: ANN001, ANN201
        self.calls += 1
        return LLMResponse(
            text=_TEXT,
            model="fixed",
            provider="fixed",
            is_mock=False,
            latency_ms=1000,
        )


class TestGenerateDraftProgress:
    def test_two_sections_report_growing_index(self) -> None:
        events: list[DraftProgress] = []

        async def _on_progress(event: DraftProgress) -> None:
            events.append(event)

        async def _run() -> None:
            await generate_draft(
                EvidencePack(case_number="2-115/2026"),
                TEMPLATE,
                provider=_FixedLLM(),
                progress=_on_progress,
            )

        asyncio.run(_run())

        section_events = [e for e in events if e.stage == "generating_section"]
        assert [e.section_index for e in section_events] == [1, 2]
        assert all(e.sections_total == 2 for e in section_events)
        assert [e.section_key for e in section_events] == ["established", "motivating"]
        assert section_events[0].section_name == "Установил"
        # Первым приходит этап с общим числом разделов: клиент видит масштаб
        # работы до первого вызова модели.
        assert events[0].stage == "generating"
        assert events[0].sections_total == 2

    def test_without_callback_generation_is_unchanged(self) -> None:
        provider = _FixedLLM()

        async def _run():  # noqa: ANN202
            return await generate_draft(
                EvidencePack(case_number="2-115/2026"), TEMPLATE, provider=provider
            )

        result = asyncio.run(_run())

        assert provider.calls == 2
        assert [s.key for s in result.sections] == ["established", "motivating"]
        assert all(s.text.strip() for s in result.sections)
