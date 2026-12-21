"""Регрессия: гард резолютивной части не должен терять preflight-ошибки.

Коммит 0371a93: guard заменяет operative, собранную моделью, на rules-версию,
но обязан пропускать секции с error / PREFLIGHT_BLOCKED / пустым текстом,
чтобы не потерять причину блокировки.
"""

from __future__ import annotations

import pytest

import app.agents.draft_agent as draft_agent
from app.agents.draft_agent import SectionDraft, generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.llm.base import LLMProvider, LLMRequest, LLMResponse


class WrongLLM(LLMProvider):
    """Модель, которая присуждает завышенную сумму (чтобы было что заменять)."""

    name = "wrong"

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text=(
                "Взыскать с ответчика в пользу истца задолженность в размере "
                "500 000 руб. 00 коп."
            ),
            is_mock=False,
            model="wrong",
        )

    async def health(self) -> bool:
        return True

    @property
    def model_name(self) -> str:
        return "wrong"


def _pack() -> EvidencePack:
    pack = EvidencePack(
        case_number="2-115/2026",
        court_name="Районный суд г. Москвы",
        category="взыскание задолженности по договору займа",
    )
    pack.items.append(
        EvidenceItem(
            category="claims",
            text=(
                "Истец просит взыскать с ответчика задолженность по договору займа "
                "в размере 500 000 руб., из которых ответчиком оплачено 200 000 руб., "
                "остаток задолженности составляет 300 000 руб., "
                "проценты за пользование займом в размере 12 500 руб., "
                "расходы по оплате государственной пошлины в размере 9 200 руб."
            ),
            source_document="isk.docx",
            source_type="CLAIM",
        )
    )
    return pack


def _operative_template() -> dict[str, object]:
    return {
        "sections": [
            {
                "key": "operative",
                "name": "Резолютивная часть",
                "purpose": "",
                "required_fields": [],
            }
        ]
    }


def _full_template() -> dict[str, object]:
    return {
        "sections": [
            {
                "key": "operative",
                "name": "Резолютивная часть",
                "purpose": "",
                "required_fields": [],
            },
            {
                "key": "motivating",
                "name": "Мотивировочная часть",
                "purpose": "",
                "required_fields": [],
            },
        ]
    }


def _fake_operative(text: str, **kwargs: object) -> SectionDraft:
    base: dict[str, object] = {
        "key": "operative",
        "name": "Резолютивная часть",
        "text": text,
        "built_by": "model",
        "is_mock": False,
        "model": "wrong",
        "error": "",
        "generation_status": "",
        "needs_review": False,
    }
    base.update(kwargs)
    return SectionDraft(**base)  # type: ignore[arg-type]


class TestOperativeGuardBlocked:
    @pytest.mark.asyncio
    async def test_model_operative_replaced_by_rules_when_no_error_no_block(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Модельная operative без ошибки/блока → заменяется rules-версией."""
        real = draft_agent._build_operative_section
        calls = {"n": 0}

        def fake(section: dict[str, object], pack: EvidencePack) -> SectionDraft:
            calls["n"] += 1
            if calls["n"] == 1:
                return _fake_operative(
                    "Взыскать с ответчика 500 000 руб. (полный долг).",
                    built_by="model",
                    error="",
                    generation_status="",
                )
            return real(section, pack)

        monkeypatch.setattr(draft_agent, "_build_operative_section", fake)

        result = await generate_draft(_pack(), _operative_template(), provider=WrongLLM())
        section = result.sections[0]

        assert calls["n"] >= 2  # первый вызов — "модельный", второй — guard
        assert section.built_by == "rules"
        assert "500 000" not in section.text
        assert "300 000" in section.text

    @pytest.mark.asyncio
    async def test_preflight_blocked_operative_with_error_preserved(self) -> None:
        """PREFLIGHT_BLOCKED + непустой error → секция сохраняется как есть."""
        result = await generate_draft(
            _pack(),
            _operative_template(),
            provider=WrongLLM(),
            blocked_sections={"operative": "Нет подтверждённой суммы иска"},
        )
        section = result.sections[0]

        assert section.key == "operative"
        assert section.generation_status == "PREFLIGHT_BLOCKED"
        assert section.error == "Нет подтверждённой суммы иска"
        assert section.text == ""
        assert section.needs_review is True
        # Guard не должен подменять блокированную секцию rules-версией.
        assert section.built_by != "rules"
        assert "300 000" not in section.text

    @pytest.mark.asyncio
    async def test_model_operative_with_error_not_replaced(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Непустой error (не preflight) → не заменяем, ошибку не теряем."""
        real = draft_agent._build_operative_section
        calls = {"n": 0}

        def fake(section: dict[str, object], pack: EvidencePack) -> SectionDraft:
            calls["n"] += 1
            if calls["n"] == 1:
                return _fake_operative(
                    "Взыскать 500 000 руб.",
                    built_by="model",
                    error="LLM timeout",
                    generation_status="GENERATION_ERROR",
                )
            return real(section, pack)

        monkeypatch.setattr(draft_agent, "_build_operative_section", fake)

        result = await generate_draft(_pack(), _operative_template(), provider=WrongLLM())
        section = result.sections[0]

        assert calls["n"] == 1  # guard не должен вызывать rules-замену
        assert section.built_by == "model"
        assert section.error == "LLM timeout"
        assert section.generation_status == "GENERATION_ERROR"
        assert "500 000" in section.text

    @pytest.mark.asyncio
    async def test_rules_operative_not_touched_even_if_empty_or_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Operative от rules не трогается, даже если пустая/с ошибкой."""
        sentinel = _fake_operative(
            "",
            built_by="rules",
            error="внутренняя ошибка сборки",
            generation_status="",
            needs_review=True,
        )

        def fake(section: dict[str, object], pack: EvidencePack) -> SectionDraft:
            return sentinel

        monkeypatch.setattr(draft_agent, "_build_operative_section", fake)

        result = await generate_draft(_pack(), _operative_template(), provider=WrongLLM())
        section = result.sections[0]

        assert section is sentinel
        assert section.built_by == "rules"
        assert section.error == "внутренняя ошибка сборки"
        assert section.text == ""

    @pytest.mark.asyncio
    async def test_whitespace_model_operative_not_replaced(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Пробельный текст от модели → guard не подменяет rules-версией."""
        real = draft_agent._build_operative_section
        calls = {"n": 0}

        def fake(section: dict[str, object], pack: EvidencePack) -> SectionDraft:
            calls["n"] += 1
            if calls["n"] == 1:
                return _fake_operative(
                    "   \n\t  ",
                    built_by="model",
                    error="",
                    generation_status="",
                )
            return real(section, pack)

        monkeypatch.setattr(draft_agent, "_build_operative_section", fake)

        result = await generate_draft(_pack(), _operative_template(), provider=WrongLLM())
        section = result.sections[0]

        # По текущему контракту guard'а: пустой/пробельный текст не заменяется.
        assert calls["n"] == 1
        assert section.built_by == "model"
        assert section.text.strip() == ""

    @pytest.mark.asyncio
    async def test_non_operative_sections_not_affected_by_guard(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Guard действует только на operative; другие секции не трогает."""
        real = draft_agent._build_operative_section
        calls = {"n": 0}

        def fake_counted(section: dict[str, object], pack: EvidencePack) -> SectionDraft:
            calls["n"] += 1
            if calls["n"] == 1:
                # Первый вызов (обычный rules-path для operative) возвращает
                # модельный текст — guard должен заменить его rules-версией.
                return _fake_operative(
                    "Взыскать 500 000 руб.",
                    built_by="model",
                    error="",
                    generation_status="",
                )
            return real(section, pack)

        monkeypatch.setattr(draft_agent, "_build_operative_section", fake_counted)

        # Принудительно направляем motivating в MODEL, чтобы проверить,
        # что guard не трогает не-оперативные секции.
        from app.draft_orchestrator.router import RouteKind, SectionRoute

        real_route = draft_agent.route_sections

        def forced_routes(sections: list[dict[str, object]], **kwargs: object) -> list[SectionRoute]:
            routes = real_route(sections, **kwargs)
            out: list[SectionRoute] = []
            for route in routes:
                if route.key == "motivating":
                    out.append(
                        SectionRoute(
                            key=route.key,
                            title=route.title,
                            kind=RouteKind.MODEL,
                            reason="test: force model",
                        )
                    )
                else:
                    out.append(route)
            return out

        monkeypatch.setattr(draft_agent, "route_sections", forced_routes)

        result = await generate_draft(_pack(), _full_template(), provider=WrongLLM())
        sections = {s.key: s for s in result.sections}

        operative = sections["operative"]
        motivating = sections["motivating"]

        assert operative.built_by == "rules"
        assert "300 000" in operative.text

        # Мотивировочная часть должна остаться модельной (WrongLLM её сгенерировал).
        assert motivating.built_by == "model"
        assert "500 000" in motivating.text


