"""Реальный LLM-провайдер через Ollama (режим RUNTIME, п.3, п.52).

Работает только при LLM_PROVIDER=ollama. На ноутбуке разработки используется
MockLLMProvider; переключение — только через .env, без правок кода (п.61).

Модель берётся из OLLAMA_MODEL и в коде не зашита (п.3).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.llm.base import LLMError, LLMRequest, LLMResponse, LLMUsage


def _clean_reasoning_marks(text: str) -> str:
    """Убрать служебные метки размышления из ответа.

    Даже при выключенном режиме размышления шаблон чата оставляет
    закрывающий тег в начале ответа: ответ начинался со строки
    «</think>». В проект решения такая строка попадала как текст.

    Удаляются только метки и блоки размышления; сам текст не
    трогается.
    """
    if not text:
        return text
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    cleaned = cleaned.replace("</think>", "").replace("<think>", "")
    return cleaned.strip()


class OllamaProvider:
    """Провайдер поверх HTTP-интерфейса Ollama.

    Не импортирует пакет ollama: используется httpx. Причина — на DEV-машине
    пакет может быть не установлен, а импорт на уровне модуля уронил бы
    весь backend. Импорта нет вообще — это делает зависимость честной (п.55).
    """

    name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout_sec: int = 120,
        num_ctx: int = 8192,
        temperature: float = 0.0,
        top_k: int = 1,
        top_p: float = 1.0,
        repeat_penalty: float = 1.0,
    ) -> None:
        if timeout_sec <= 0:
            raise ValueError(f"timeout_sec must be > 0, got {timeout_sec!r}")
        if num_ctx <= 0:
            raise ValueError(f"num_ctx must be > 0, got {num_ctx!r}")
        if temperature < 0:
            raise ValueError(f"temperature must be >= 0, got {temperature!r}")
        if top_k < 0:
            raise ValueError(f"top_k must be >= 0, got {top_k!r}")
        if not (0 < top_p <= 1.0):
            raise ValueError(f"top_p must be in (0, 1], got {top_p!r}")
        if repeat_penalty <= 0:
            raise ValueError(f"repeat_penalty must be > 0, got {repeat_penalty!r}")
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_sec
        self._num_ctx = num_ctx
        self._temperature = temperature
        self._top_k = top_k
        self._top_p = top_p
        self._repeat_penalty = repeat_penalty


    @staticmethod
    def _resolve_format(request: LLMRequest) -> dict[str, Any] | str | None:
        """Выбрать формат запроса к Ollama с учётом fallback.

        Приоритет: валидная JSON Schema -> json_mode -> без формата.
        Если схема пустая или не является словарём, безопасно откатываемся
        в json_mode (формат "json"), чтобы не падать на границе провайдера.
        """
        schema = request.json_schema
        if schema is not None:
            if isinstance(schema, dict) and schema:
                return schema
            # Невалидная или пустая схема: безопасный fallback в JSON mode.
            return "json"

        if request.json_mode:
            return "json"
        return None

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Вызвать Ollama /api/chat."""
        started = time.perf_counter()

        effective_temperature = (
            request.temperature
            if request.temperature is not None
            else self._temperature
        )

        options: dict[str, Any] = {
            "num_ctx": self._num_ctx,
            "temperature": effective_temperature,
            # top_k=1 (жадный выбор) — главный рычаг дословного цитирования,
            # но только при temperature=0. При temperature>0 жадный top-k
            # подавляет сэмплирование: best-of-N вернул бы N одинаковых
            # ответов, и отбор был бы бессмыслен. В llama.cpp/Ollama top_k=0
            # означает «top-k отключён» — работает обычное сэмплирование.
            "top_k": 0 if effective_temperature > 0 else self._top_k,
            "top_p": self._top_p,
            "repeat_penalty": self._repeat_penalty,
            # Держим модель в памяти: иначе между запросами Ollama выгружает
            # её и каждый следующий вызов платит холодный старт (у нас 48 с
            # против 1.4 с при тёплом кэше). Это главный рычаг ускорения.
            "keep_alive": "30m",
        }
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens
        if request.stop:
            options["stop"] = list(request.stop)

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [m.model_dump() for m in request.messages],
            "stream": False,
            "options": options,
            # РАЗМЫШЛЕНИЕ ВЫКЛЮЧАЕТСЯ ПО УМОЛЧАНИЮ.
            #
            # У моделей семейства Qwen3 в Ollama включён режим размышления
            # по умолчанию, и весь ответ уходит в отдельное поле thinking.
            # Поле content при этом пустое: система получала пустой текст
            # и считала, что модель не ответила.
            #
            # На этой машине размышление ещё и дорого: 1.7B на процессоре
            # i3 тратит на рассуждение минуты, а в проект решения оно всё
            # равно не попадает — следы рассуждений в тексте акта недопустимы.
            "think": bool(request.reasoning) if request.reasoning is not None else False,
        }
        response_format = self._resolve_format(request)
        if response_format is not None:
            payload["format"] = response_format

        url = f"{self._base_url}/api/chat"

        async def _post(payload_to_send: dict[str, Any]) -> dict[str, Any]:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, json=payload_to_send)
                response.raise_for_status()
                data = response.json()
            if not isinstance(data, dict):
                raise LLMError("Ollama вернула не-JSON-объект в ответе")
            return data

        try:
            data = await _post(payload)
        except httpx.TimeoutException as exc:
            raise LLMError(f"Ollama не ответила за {self._timeout} c: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:300]
            # Повторный fallback: если сервер не принял schema-format,
            # повторяем запрос в json_mode без схемы.
            if (
                request.json_schema is not None
                and isinstance(payload.get("format"), dict)
            ):
                fallback_payload = dict(payload)
                fallback_payload["format"] = "json"
                try:
                    data = await _post(fallback_payload)
                except Exception:
                    raise LLMError(
                        f"Ollama ошибка {exc.response.status_code}: {detail}"
                    ) from exc
            else:
                raise LLMError(f"Ollama ошибка {exc.response.status_code}: {detail}") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Нет связи с Ollama ({url}): {exc}") from exc

        text = (data.get("message") or {}).get("content", "")
        text = _clean_reasoning_marks(text)

        return LLMResponse(
            text=text,
            usage=LLMUsage(
                prompt_tokens=int(data.get("prompt_eval_count", 0)),
                completion_tokens=int(data.get("eval_count", 0)),
            ),
            model=str(data.get("model", self._model)),
            provider=self.name,
            is_mock=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            finish_reason=str(data.get("done_reason", "stop")),
        )

    async def generate_json(
        self,
        request: LLMRequest,
        *,
        default: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Получить JSON. При сбое — default, а не исключение.

        Агентам нужна устойчивость: отсутствие структурированного ответа
        должно приводить к пометке «требует проверки», а не к падению пайплайна.
        """
        json_request = request.model_copy(update={"json_mode": True})
        try:
            response = await self.generate(json_request)
        except LLMError:
            return dict(default or {})

        parsed = self._parse_json(response.text)
        if parsed is not None:
            return parsed

        # Модель может вернуть валидный JSON внутри обёртки ```json ... ```.
        fenced = re.search(r"```(?:json)?\s*(.+?)```", response.text, re.DOTALL)
        if fenced:
            parsed = self._parse_json(fenced.group(1))
            if parsed is not None:
                return parsed

        return dict(default or {})

    async def health(self) -> bool:
        """Проверить, что Ollama отвечает и нужная модель загружена."""
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.get(f"{self._base_url}/api/tags")
                response.raise_for_status()
                names = {m.get("name", "") for m in response.json().get("models", [])}
        except httpx.HTTPError:
            return False

        if not names:
            return False

        # Тег может быть записан как "qwen3.5" или "qwen3.5:4b".
        base = self._model.split(":")[0]
        return any(name == self._model or name.split(":")[0] == base for name in names)

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any] | None:
        """Разобрать JSON-объект, терпимо к лишнему тексту вокруг."""
        candidate = text.strip()
        block = re.search(r"\{.*\}", candidate, re.DOTALL)
        if block:
            candidate = block.group(0)
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
