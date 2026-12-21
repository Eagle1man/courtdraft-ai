"""Проверка локальности конфигурации при старте.

CourtDraft AI работает только с локальными провайдерами. Материалы дела
не должны уходить во внешний сервис из-за опечатки в .env или случайного
включения облачного провайдера. Проверка fail-closed: при сомнении
приложение не поднимается.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.fav.egress import EgressDenied, assert_local_url

if TYPE_CHECKING:
    from app.config import Settings

_LOCAL_LLM_PROVIDERS = frozenset({"mock", "ollama"})
_LOCAL_EMBEDDING_PROVIDERS = frozenset({"mock", "local"})


class LocalOnlyViolation(RuntimeError):  # noqa: N818 - имя задано контрактом задачи
    """Конфигурация указывает на внешний адрес или облачный провайдер."""


def _provider_value(provider: object) -> str:
    """Нормализовать значение провайдера из enum или строки."""
    value = getattr(provider, "value", provider)
    return str(value).strip().lower()


def check_local_only(settings: Settings) -> None:
    """Проверить, что конфигурация не выводит данные дела наружу.

    Fail-closed: облачный провайдер или нелокальный адрес Ollama вызывают
    LocalOnlyViolation, и приложение не должно стартовать.
    """
    llm_provider = _provider_value(settings.llm_provider)
    if llm_provider not in _LOCAL_LLM_PROVIDERS:
        raise LocalOnlyViolation(
            f"Провайдер LLM не является локальным: {llm_provider!r}. "
            "Разрешены только mock/ollama."
        )

    embedding_provider = _provider_value(settings.embedding_provider)
    if embedding_provider not in _LOCAL_EMBEDDING_PROVIDERS:
        raise LocalOnlyViolation(
            f"Провайдер эмбеддингов не является локальным: {embedding_provider!r}. "
            "Разрешены только mock/local."
        )

    if bool(settings.ollama_enabled):
        base_url = str(settings.ollama_base_url)
        try:
            assert_local_url(
                base_url, allow_cgnat=bool(settings.allow_cgnat_local_hosts)
            )
        except EgressDenied as exc:
            raise LocalOnlyViolation(
                f"Базовый адрес Ollama не является локальным: {base_url!r}"
            ) from exc


def describe_check(settings: Settings) -> str:
    """Короткое описание результата проверки для лога запуска."""
    llm_provider = _provider_value(settings.llm_provider)
    embedding_provider = _provider_value(settings.embedding_provider)
    ollama_enabled = bool(settings.ollama_enabled)
    ollama_state = "enabled" if ollama_enabled else "disabled"
    return (
        "LOCAL ONLY проверка пройдена: "
        f"llm={llm_provider}, embeddings={embedding_provider}, ollama={ollama_state}"
    )
