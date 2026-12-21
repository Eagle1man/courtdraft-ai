"""Тесты передачи JSON Schema в LLM providers и fallback-поведения."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.llm import ollama_provider as ollama_provider_module
from app.llm.base import LLMMessage, LLMRequest
from app.llm.mock import MockLLMProvider
from app.llm.ollama_provider import OllamaProvider


class _FakeResponse:
    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = "{}"

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import httpx

            request = httpx.Request("POST", "http://localhost/api/chat")
            response = httpx.Response(self.status_code, request=request, text="schema not supported")
            raise httpx.HTTPStatusError("bad", request=request, response=response)

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeClient:
    def __init__(self, captured: dict[str, Any], *, status_code: int = 200) -> None:
        self._captured = captured
        self._status_code = status_code

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        self._captured.setdefault("calls", []).append({"url": url, "json": json})
        self._captured["last"] = json
        return _FakeResponse(
            {
                "message": {"role": "assistant", "content": '{"ok": true}'},
                "prompt_eval_count": 1,
                "eval_count": 1,
                "model": "qwen3.5:4b",
                "done_reason": "stop",
            },
            status_code=self._status_code,
        )


def _patch_fake_client(monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any], *, status_code: int = 200) -> None:
    class _Client:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self._inner = _FakeClient(captured, status_code=status_code)

        async def __aenter__(self) -> _FakeClient:
            return await self._inner.__aenter__()

        async def __aexit__(self, *args: object) -> None:
            await self._inner.__aexit__(*args)

    fake_httpx = type(
        "_Httpx",
        (),
        {
            "AsyncClient": _Client,
            "TimeoutException": httpx.TimeoutException,
            "HTTPStatusError": httpx.HTTPStatusError,
            "HTTPError": httpx.HTTPError,
        },
    )
    monkeypatch.setattr(ollama_provider_module, "httpx", fake_httpx)


class TestOllamaJsonSchema:
    async def test_schema_passed_to_ollama_format(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _patch_fake_client(monkeypatch, captured)
        provider = OllamaProvider(base_url="http://localhost:11434", model="qwen3.5:4b")
        schema = {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
        }

        await provider.generate(
            LLMRequest(
                messages=[LLMMessage(role="user", content="Верни JSON")],
                json_schema=schema,
            )
        )

        assert captured["last"]["format"] == schema

    async def test_json_mode_uses_json_format(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _patch_fake_client(monkeypatch, captured)
        provider = OllamaProvider(base_url="http://localhost:11434", model="qwen3.5:4b")

        await provider.generate(
            LLMRequest(
                messages=[LLMMessage(role="user", content="Верни JSON")],
                json_mode=True,
            )
        )

        assert captured["last"]["format"] == "json"

    async def test_schema_takes_precedence_over_json_mode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _patch_fake_client(monkeypatch, captured)
        provider = OllamaProvider(base_url="http://localhost:11434", model="qwen3.5:4b")
        schema = {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]}

        await provider.generate(
            LLMRequest(
                messages=[LLMMessage(role="user", content="Верни JSON")],
                json_mode=True,
                json_schema=schema,
            )
        )

        assert captured["last"]["format"] == schema

    async def test_invalid_schema_type_falls_back_to_json_mode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _patch_fake_client(monkeypatch, captured)
        provider = OllamaProvider(base_url="http://localhost:11434", model="qwen3.5:4b")

        # model_construct обходит валидацию Pydantic, имитируя "битый" тип схемы на входе.
        request = LLMRequest.model_construct(
            messages=[LLMMessage(role="user", content="Верни JSON")],
            role="reasoning",
            temperature=None,
            max_tokens=None,
            json_mode=False,
            json_schema="not-a-dict",
            reasoning=None,
            stop=None,
            metadata={},
        )

        response = await provider.generate(request)

        assert captured["last"]["format"] == "json"
        assert response.text == '{"ok": true}'

    async def test_schema_runtime_fallback_on_provider_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Если runtime не поддержал schema-format, должен быть fallback на json_mode."""
        captured: dict[str, Any] = {"calls": []}

        class _Client:
            def __init__(self, *args: object, **kwargs: object) -> None:
                return None

            async def __aenter__(self) -> _Client:
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
                captured["calls"].append(json)
                # Первый запрос со schema -> 400, второй с json -> 200.
                if isinstance(json.get("format"), dict):
                    return _FakeResponse({}, status_code=400)
                return _FakeResponse(
                    {
                        "message": {"role": "assistant", "content": '{"ok": true}'},
                        "prompt_eval_count": 1,
                        "eval_count": 1,
                        "model": "qwen3.5:4b",
                        "done_reason": "stop",
                    },
                    status_code=200,
                )

        fake_httpx = type(
            "_Httpx",
            (),
            {
                "AsyncClient": _Client,
                "TimeoutException": httpx.TimeoutException,
                "HTTPStatusError": httpx.HTTPStatusError,
                "HTTPError": httpx.HTTPError,
            },
        )
        monkeypatch.setattr(ollama_provider_module, "httpx", fake_httpx)
        provider = OllamaProvider(base_url="http://localhost:11434", model="qwen3.5:4b")
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}

        response = await provider.generate(
            LLMRequest(messages=[LLMMessage(role="user", content="Верни JSON")], json_schema=schema)
        )

        assert len(captured["calls"]) == 2
        assert isinstance(captured["calls"][0]["format"], dict)
        assert captured["calls"][1]["format"] == "json"
        assert response.text == '{"ok": true}'

    async def test_generate_json_preserves_schema(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _patch_fake_client(monkeypatch, captured)
        provider = OllamaProvider(base_url="http://localhost:11434", model="qwen3.5:4b")
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}

        result = await provider.generate_json(
            LLMRequest(messages=[LLMMessage(role="user", content="Верни JSON")], json_schema=schema)
        )

        assert captured["last"]["format"] == schema
        assert result == {"ok": True}


class TestMockJsonSchema:
    async def test_mock_generate_returns_valid_json_when_schema_set(self) -> None:
        provider = MockLLMProvider()
        schema = {
            "type": "object",
            "properties": {
                "answer": {"type": "string"},
                "items": {"type": "array"},
            },
            "required": ["answer", "items"],
        }

        response = await provider.generate(
            LLMRequest(
                messages=[LLMMessage(role="user", content="Сформируй ответ")],
                json_schema=schema,
            )
        )

        parsed = __import__("json").loads(response.text)
        assert isinstance(parsed, dict)
        assert parsed["_mock"] is True
        assert "answer" in parsed
        assert "items" in parsed

    async def test_mock_generate_json_returns_valid_stub_for_schema(self) -> None:
        provider = MockLLMProvider()
        schema = {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "count": {"type": "integer"},
                "flags": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
            },
            "required": ["status", "count", "flags"],
        }

        result = await provider.generate_json(
            LLMRequest(
                messages=[LLMMessage(role="user", content="Верни JSON")],
                json_schema=schema,
            )
        )

        assert result["status"] == ""
        assert result["count"] == 0
        assert result["flags"] == {"ok": False}
        assert result["_mock"] is True

    async def test_mock_invalid_schema_type_does_not_crash(self) -> None:
        provider = MockLLMProvider()
        request = LLMRequest.model_construct(
            messages=[LLMMessage(role="user", content="Верни JSON")],
            role="reasoning",
            temperature=None,
            max_tokens=None,
            json_mode=False,
            json_schema="not-a-dict",
            reasoning=None,
            stop=None,
            metadata={},
        )

        response = await provider.generate(request)
        parsed = __import__("json").loads(response.text)

        assert isinstance(parsed, dict)
        assert parsed["_mock"] is True

    async def test_mock_json_mode_still_returns_valid_json(self) -> None:
        provider = MockLLMProvider()

        result = await provider.generate_json(
            LLMRequest(
                messages=[LLMMessage(role="user", content="Вернуть ответ")],
                json_mode=True,
            )
        )

        assert isinstance(result, dict)
        # Совместимость проверяем для prompt-based генерации.
        assert "facts" in result or "status" in result
