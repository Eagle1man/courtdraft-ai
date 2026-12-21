"""Явный клиент LLM для passport-AI.

Явный mock-режим (`PASSPORT_LLM_MODE=mock`) использует `MockPassportLLM` и отдаёт
заранее заданный JSON без сети. Режимы `auto`/`host` не подменяются mock-ответом:
если реальный провайдер недоступен или не настроен, вызывающий код получает
понятную ошибку и должен показать деградацию, а не выдуманный результат.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Protocol

from app.masking import MaskingError, assert_external_safe


class LLMClient(Protocol):
    name: str

    async def generate_json(self, system: str, user: str) -> dict[str, Any]: ...


class LLMError(RuntimeError):
    pass


class PassportLLMUnavailableError(LLMError):
    """Реальный LLM-провайдер для passport недоступен при выключенном mock-режиме."""


def _parse_json(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    if not t.startswith("{"):
        b = re.search(r"\{.*\}", t, re.S)
        if not b:
            raise LLMError("В ответе нет JSON-объекта")
        t = b.group(1)
    data = json.loads(t)
    if not isinstance(data, dict):
        raise LLMError("JSON не объект")
    return data


class MockPassportLLM:
    """Явный mock для тестов/сборки: отдаёт заранее заданный JSON без сети."""

    name = "mock-passport"

    def __init__(self, answer: dict[str, Any] | None = None) -> None:
        self.answer = answer or {}

    async def generate_json(self, system: str, user: str) -> dict[str, Any]:
        data = json.loads(json.dumps(self.answer))
        return data if isinstance(data, dict) else {}


class OpenAICompat:
    """OpenAI-совместимый endpoint через фабрику `app.llm`.

    Прямые httpx-вызовы не выполняются: провайдер создаётся через
    `build_llm_provider(...)`, чтобы сохранялись проверки облака/PII.
    """

    name = "openai-compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 120.0,
        temperature: float = 0.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.temperature = temperature

    def _build_provider(self) -> Any:
        # Импорт внутри функции, чтобы избежать циклов при загрузке пакета.
        from app.config import LLMProviderName, get_settings
        from app.llm import build_llm_provider

        cfg = get_settings()
        overrides: dict[str, Any] = {
            "llm_provider": LLMProviderName.OPENAI,
            "openai_base_url": self.base_url,
            "openai_api_key": self.api_key,
            "openai_model": self.model,
            "openai_timeout_sec": max(1, int(self.timeout)),
            "openai_temperature": self.temperature,
        }
        # Сохраняем политику облака из настроек: build_llm_provider сам вернёт
        # mock при allow_cloud_llm=false или пустом ключе.
        provider_settings = cfg.model_copy(update=overrides)
        return build_llm_provider(provider_settings)

    async def generate_json(self, system: str, user: str) -> dict[str, Any]:
        try:
            assert_external_safe(system + "\n" + user)
        except MaskingError as exc:
            raise LLMError(str(exc)) from exc

        provider = self._build_provider()
        provider_name = str(getattr(provider, "name", ""))
        if provider_name == "mock":
            raise PassportLLMUnavailableError(
                "Облачный LLM для passport запрещён настройками или не настроен; "
                "сетевой вызов не выполнен. Включите PASSPORT_LLM_MODE=mock для явного mock-режима."
            )

        from app.llm.base import LLMMessage, LLMRequest, LLMRole

        request = LLMRequest(
            messages=[
                LLMMessage(role="system", content=system),
                LLMMessage(role="user", content=user),
            ],
            role=LLMRole.GENERATION,
            temperature=self.temperature,
            max_tokens=1500,
            json_mode=True,
        )
        response = await provider.generate(request)
        text = str(getattr(response, "text", "") or "")
        try:
            assert_external_safe(text)
        except MaskingError as exc:
            raise LLMError("Ответ модели содержит чувствительные данные") from exc
        return _parse_json(text)


class HostAdapter:
    """Адаптер над хост-провайдером `app.llm`."""

    name = "host"

    def __init__(self, provider: Any) -> None:
        self.provider = provider

    async def generate_json(self, system: str, user: str) -> dict[str, Any]:
        from app.llm.base import LLMMessage, LLMRequest, LLMRole

        request = LLMRequest(
            messages=[
                LLMMessage(role="system", content=system),
                LLMMessage(role="user", content=user),
            ],
            role=LLMRole.GENERATION,
            temperature=0.0,
            max_tokens=1500,
            json_mode=True,
        )
        response = await self.provider.generate(request)
        return _parse_json(response.text)


def _build_host_adapter() -> HostAdapter:
    from app.config import get_settings
    from app.llm import build_llm_provider

    provider = build_llm_provider(get_settings())
    provider_name = str(getattr(provider, "name", ""))
    if provider_name == "mock":
        raise PassportLLMUnavailableError(
            "LLM для passport недоступна: реальный провайдер не настроен. "
            "Включите PASSPORT_LLM_MODE=mock для явного mock-режима."
        )
    return HostAdapter(provider)


def make_llm(mode: str | None = None) -> LLMClient:
    """Создать клиент passport-LLM.

    `mode` по умолчанию берётся из `PASSPORT_LLM_MODE`; если не задан — безопасный `mock`.
    Явный `mock` разрешён для тестов/сборки. Режимы `host`/`auto` не маскируют отсутствие
    реального провайдера подставным ответом.
    """
    selected = (
        mode if mode is not None else (os.getenv("PASSPORT_LLM_MODE") or "mock")
    ).strip().lower()

    if selected == "mock":
        return MockPassportLLM()

    base = os.getenv("PASSPORT_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL", "")
    if selected == "openai":
        if not base:
            raise PassportLLMUnavailableError(
                "LLM для passport недоступна: для режима openai не задан "
                "PASSPORT_LLM_BASE_URL/OPENAI_BASE_URL."
            )
        return OpenAICompat(
            base,
            os.getenv("PASSPORT_LLM_API_KEY", os.getenv("OPENAI_API_KEY", "")),
            os.getenv("PASSPORT_LLM_MODEL", os.getenv("OPENAI_MODEL", "")),
        )

    if selected in {"auto", "host"}:
        if base:
            return OpenAICompat(
                base,
                os.getenv("PASSPORT_LLM_API_KEY", os.getenv("OPENAI_API_KEY", "")),
                os.getenv("PASSPORT_LLM_MODEL", os.getenv("OPENAI_MODEL", "")),
            )
        try:
            return _build_host_adapter()
        except PassportLLMUnavailableError:
            raise
        except Exception as exc:
            if selected == "host":
                raise
            raise PassportLLMUnavailableError(
                "LLM для passport недоступна: не удалось инициализировать реальный провайдер. "
                "Включите PASSPORT_LLM_MODE=mock для явного mock-режима."
            ) from exc

    raise LLMError(
        f"Неизвестный PASSPORT_LLM_MODE={selected!r}. "
        "Допустимые значения: mock, auto, host, openai."
    )
