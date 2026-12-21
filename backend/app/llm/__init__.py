"""Фабрика LLM-провайдеров.

Единственное место в коде, где выбирается реализация LLMProvider.
Агенты вызывают get_llm_provider() и не знают, MOCK это или REAL (п.5, п.61).
"""

from __future__ import annotations

import inspect
import logging
from functools import lru_cache
from typing import Any

from app.config import LLMProviderName, Settings, get_settings
from app.llm.base import LLMProvider
from app.llm.caching_provider import CachingLLMProvider
from app.llm.mock import MockLLMProvider
from app.llm.ollama_provider import OllamaProvider
from app.llm.openai_provider import OpenAIProvider

logger = logging.getLogger(__name__)

# Сигнатура проверяется один раз при импорте модуля: это даёт устойчивость
# к расхождению версий (на стенде может лежать старый ollama_provider.py)
# без маскировки реальных ошибок через try/except TypeError вокруг вызова.
_OLLAMA_INIT_PARAMS = frozenset(
    inspect.signature(OllamaProvider.__init__).parameters
) - {"self"}


def _filter_ollama_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Оставить только параметры, которые поддерживает OllamaProvider.__init__.

    Если на стенде установлен провайдер без части необязательных параметров,
    мы не теряем весь провайдер: передаём только поддерживаемые аргументы и
    пишем предупреждение с именами пропущенных. Реальные ошибки конструктора
    (неверные значения, проблемы сети и т.п.) не перехватываются.
    """
    supported = {name: value for name, value in kwargs.items() if name in _OLLAMA_INIT_PARAMS}
    missing = sorted(name for name in kwargs if name not in _OLLAMA_INIT_PARAMS)
    if missing:
        logger.warning(
            "OllamaProvider.__init__ не принимает параметры: %s. "
            "Переданы только поддерживаемые: %s. "
            "Обновите backend/app/llm/ollama_provider.py из репозитория и перезапустите сервис.",
            ", ".join(missing),
            ", ".join(sorted(supported)),
        )
    return supported


def _with_response_cache(provider: LLMProvider, cfg: Settings) -> LLMProvider:
    """Обернуть реального провайдера кэшем ответов.

    MOCK не кэшируется: он детерминирован и дёшев, а кэш между тестами
    маскировал бы реальное число вызовов. При выключенном флаге обёртки нет
    вовсе — вызывающий код получает ровно то, что построила фабрика.
    """
    if provider.name == "mock" or not cfg.response_cache_enabled:
        return provider
    # Локальный импорт: app.model_routing.cache импортирует app.llm.base,
    # и импорт на уровне модуля замкнул бы цикл пакетов.
    from app.model_routing.cache import get_response_cache

    cache = get_response_cache(cfg)
    if cache is None:
        return provider
    return CachingLLMProvider(
        provider,
        cache,
        max_temperature=cfg.response_cache_max_temperature,
    )


def build_llm_provider(
    settings: Settings | None = None,
    *,
    model: str | None = None,
    timeout_sec: int | None = None,
) -> LLMProvider:
    """Построить провайдера по настройкам.

    `model` переопределяет OLLAMA_MODEL точечно: удобно запускать другую модель
    для одного эксперимента, не трогая общий конфиг. Переопределение удобно
    и для fallback: если целевая модель не отвечает, можно уйти на запасную,
    не меняя глобальный конфиг.

    `timeout_sec` переопределяет дефолт таймаута (OLLAMA_TIMEOUT_SEC /
    OPENAI_TIMEOUT_SEC). Узкий таймаут полезен для health/preflight,
    где важнее быстрый ответ на CPU, чем дождаться ответа.
    """
    cfg = settings or get_settings()

    if cfg.llm_provider is LLMProviderName.OLLAMA:
        if not cfg.ollama_enabled:
            return _with_response_cache(MockLLMProvider(), cfg)

        kwargs: dict[str, Any] = {
            "base_url": cfg.ollama_base_url,
            "model": model or cfg.ollama_model,
            "timeout_sec": cfg.ollama_timeout_sec if timeout_sec is None else timeout_sec,
            "num_ctx": cfg.ollama_num_ctx,
            "temperature": cfg.ollama_temperature,
            "top_k": cfg.ollama_top_k,
            "top_p": cfg.ollama_top_p,
            "repeat_penalty": cfg.ollama_repeat_penalty,
        }
        return _with_response_cache(
            OllamaProvider(**_filter_ollama_kwargs(kwargs)), cfg
        )

    if cfg.llm_provider is LLMProviderName.OPENAI:
        if not cfg.allow_cloud_llm:
            logger.warning(
                "LLM_PROVIDER=openai, но облако запрещено без "
                "ALLOW_CLOUD_LLM=true — возврат в MOCK-режим, "
                "запросы наружу не уходят"
            )
            return _with_response_cache(MockLLMProvider(), cfg)
        if not cfg.openai_api_key:
            logger.warning(
                "LLM_PROVIDER=openai, но OPENAI_API_KEY не задан — "
                "возврат в MOCK-режим"
            )
            return _with_response_cache(MockLLMProvider(), cfg)

        return _with_response_cache(
            OpenAIProvider(
                base_url=cfg.openai_base_url,
                api_key=cfg.openai_api_key,
                model=model or cfg.openai_model,
                model_auto=cfg.openai_model_auto,
                model_filter=cfg.openai_model_filter,
                expected_out_tokens=cfg.openai_expected_out_tokens,
                timeout_sec=cfg.openai_timeout_sec if timeout_sec is None else timeout_sec,
                max_tokens=cfg.openai_max_tokens,
                temperature=cfg.openai_temperature,
                retries=cfg.openai_retries,
                retry_delay=cfg.openai_retry_delay,
                reasoning_effort=cfg.openai_reasoning_effort,
                price_in=cfg.openai_price_in,
                price_out=cfg.openai_price_out,
                price_cache=cfg.openai_price_cache,
                price_ttl_sec=cfg.openai_price_ttl_sec,
                budget_rub=cfg.cloud_budget_rub,
                transport_retries=(
                    None
                    if cfg.openai_transport_retries < 0
                    else cfg.openai_transport_retries
                ),
                empty_retry_budget=cfg.openai_empty_retry_budget,
            ),
            cfg,
        )

    return _with_response_cache(MockLLMProvider(), cfg)


@lru_cache(maxsize=1)
def get_llm_provider() -> LLMProvider:
    """Провайдер для приложения (кешируется на раз)."""
    return build_llm_provider()


def reset_llm_provider_cache() -> None:
    """Сбросить кеш. Нужно в тестах, которые меняют настройки."""
    get_llm_provider.cache_clear()
