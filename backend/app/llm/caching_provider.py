"""Кэширующая обёртка над LLMProvider.

Зачем на уровне провайдера, а не в агенте: генерация проекта вызывает модель
из нескольких мест (черновик разделов, повторная генерация, reverify, repair
формата), и все они ходят через `LLMProvider.generate`. Обёртка перехватывает
их одним кодом, поэтому кэш не нужно подключать в каждом агенте заново.

Ключ кэша считает `ResponseCache.make_key` из провайдера, модели, температуры,
max_tokens, сообщений (значит, и системного промпта) и режима JSON/схемы.
Ответ из кэша помечается `LLMResponse.cached = True`: вызывающий код видит,
что модель не вызывалась.

Почему кэш не применяется при высокой температуре: при temperature>0 модель
намеренно должна давать разные ответы (best-of-N отбор). Возврат одного и
того же текста сломал бы отбор, поэтому выше `max_temperature` обёртка
пропускает запрос напрямую.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from app.llm.base import LLMError, LLMProvider, LLMRequest, LLMResponse

if TYPE_CHECKING:
    from app.model_routing.cache import ResponseCache


def _parse_json_object(text: str) -> dict[str, Any] | None:
    """Разобрать JSON-объект, терпимо к обёртке ```json ...```.

    Логика повторяет провайдеры: кэширующая обёртка не должна менять
    контракт `generate_json` — при неудаче вернуть default, а не бросить.
    """
    candidate = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.+?)```", candidate, re.DOTALL)
    if fenced:
        candidate = fenced.group(1).strip()
    block = re.search(r"\{.*\}", candidate, re.DOTALL)
    if block:
        candidate = block.group(0)
    try:
        parsed = json.loads(candidate)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


class CachingLLMProvider:
    """Провайдер-декоратор: отдаёт ответ из кэша, если запрос повторяется.

    Реализует тот же `LLMProvider`, поэтому агенты о кэше не знают.
    """

    def __init__(
        self,
        inner: LLMProvider,
        cache: ResponseCache,
        *,
        max_temperature: float = 0.1,
    ) -> None:
        if max_temperature < 0:
            raise ValueError("max_temperature must be >= 0")
        self._inner = inner
        self._cache = cache
        self._max_temperature = max_temperature
        # Protocol объявляет `name` изменяемым атрибутом, поэтому не property.
        self.name = inner.name

    @property
    def inner(self) -> LLMProvider:
        """Провайдер без обёртки. Нужен проверкам конфигурации и тестам."""
        return self._inner

    @property
    def _model(self) -> str:
        return str(getattr(self._inner, "_model", "") or "")

    def __getattr__(self, item: str) -> Any:
        # Прозрачность: health-проверки и код стенда читают атрибуты
        # (_base_url, _timeout, _num_ctx), не зная об обёртке.
        return getattr(self._inner, item)

    def _effective_temperature(self, request: LLMRequest) -> float:
        if request.temperature is not None:
            return request.temperature
        return float(getattr(self._inner, "_temperature", 0.0) or 0.0)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        if self._effective_temperature(request) > self._max_temperature:
            return await self._inner.generate(request)
        # task=role: роль уже входит в ключ, но и как задача она отделяет
        # извлечение от генерации, даже если тексты сообщений совпали.
        return await self._cache.generate(
            self._inner,
            request,
            task=request.role.value,
        )

    async def generate_json(
        self,
        request: LLMRequest,
        *,
        default: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        json_request = (
            request if request.json_mode else request.model_copy(update={"json_mode": True})
        )
        try:
            response = await self.generate(json_request)
        except LLMError:
            return dict(default or {})
        parsed = _parse_json_object(response.text)
        return parsed if parsed is not None else dict(default or {})

    async def health(self) -> bool:
        return await self._inner.health()
