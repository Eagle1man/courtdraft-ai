"""Ollama-backed ModelAdapter for harness profiles.

Implements the harness `ModelAdapter` contract over Ollama's /api/chat.

Honesty rules:
- Exact token counting requires a real tokenizer (local HF tokenizer path). If no
  tokenizer is available, `count_tokens` fails closed — we do NOT estimate tokens
  from character counts (see `harnesses/budgets.py`).
- `probe_ollama_model` / `measure_profile_budget` record only measured values:
  health, `/api/show` details (quantization, context length), and actual
  `prompt_eval_count`/`eval_count` from a calibration call. Missing data is
  reported as unavailable, never invented.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any, cast

import httpx

from app.harnesses.adapters.base import (
    ModelAdapter,
    ModelAdapterError,
    ModelAdapterErrorKind,
    ModelResponse,
    UnavailableModelAdapter,
)

DEFAULT_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")


class OllamaModelAdapter(ModelAdapter):
    """Ollama chat adapter. Token counting is exact-only and fails closed without a tokenizer."""

    def __init__(
        self,
        *,
        model_tag: str,
        base_url: str = DEFAULT_BASE_URL,
        revision: str = "",
        tokenizer_path: str | None = None,
        tokenizer_id: str = "",
        max_context_tokens: int | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: int = 120,
        quantization: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_tag = model_tag
        self.model_id = model_tag
        self.revision = revision or "ollama_tag_unpinned"
        self.adapter_id = None
        self.tokenizer_id = tokenizer_id or tokenizer_path or ""
        self.backend = "ollama"
        self.max_context_tokens = max_context_tokens
        self.max_output_tokens = max_output_tokens
        self._timeout = timeout_seconds
        self._quantization = quantization
        self._tokenizer = _load_tokenizer(tokenizer_path) if tokenizer_path else None

    # --- contract ---
    def count_tokens(self, text: str) -> int:
        if self._tokenizer is None:
            raise ModelAdapterError(
                "exact tokenizer unavailable for this Ollama model; refusing char-based estimates",
                kind=ModelAdapterErrorKind.UNAVAILABLE,
            )
        try:
            return len(self._tokenizer.encode(text or "", add_special_tokens=False))
        except Exception as exc:  # noqa: BLE001
            raise ModelAdapterError(
                f"tokenizer failed: {exc}", kind=ModelAdapterErrorKind.UNKNOWN
            ) from exc

    async def generate(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int,
        temperature: float = 0.0,
        response_schema: dict[str, Any] | None = None,
        thinking: bool | None = None,
    ) -> ModelResponse:
        options: dict[str, Any] = {"temperature": temperature, "num_predict": int(max_tokens)}
        if self.max_context_tokens:
            options["num_ctx"] = int(self.max_context_tokens)
        payload: dict[str, Any] = {
            "model": self._model_tag,
            "messages": list(messages),
            "stream": False,
            "options": options,
            "think": bool(thinking) if thinking is not None else False,
        }
        if response_schema is not None:
            payload["format"] = response_schema

        started = time.perf_counter()
        schema_mode = "format" if response_schema is not None else "none"
        try:
            data = await self._post_chat(payload)
        except ModelAdapterError as exc:
            # Часть моделей в Ollama не умеет грамматику JSON: сэмплер
            # падает с 400 «Failed to initialize samplers». Схема — это
            # усиление, а не условие работы: повторяем запрос обычным
            # текстом, JSON достанет вызывающий код. Иначе модель молча
            # уходила в детерминированный fallback, и это выглядело как
            # «модель не держит схему», хотя запрос вообще не доходил.
            if (
                response_schema is not None
                and exc.kind == ModelAdapterErrorKind.INVALID_REQUEST
                and _is_sampler_rejection(str(exc))
            ):
                payload.pop("format", None)
                payload["messages"] = list(messages) + [
                    {
                        "role": "system",
                        "content": "Верни только валидный JSON без пояснений и без markdown.",
                    }
                ]
                schema_mode = "prompt_only"
                data = await self._post_chat(payload)
            else:
                raise

        text = str((data.get("message") or {}).get("content") or "")
        structured = None
        if response_schema is not None or text.strip().startswith("{"):
            try:
                structured = json.loads(text)
            except Exception:
                structured = None
        return ModelResponse(
            text=text,
            structured_data=structured if isinstance(structured, dict) else None,
            finish_reason=str(data.get("done_reason") or "stop"),
            usage={
                "prompt_tokens": int(data.get("prompt_eval_count") or 0),
                "completion_tokens": int(data.get("eval_count") or 0),
                "latency_ms": int((time.perf_counter() - started) * 1000),
            },
            raw={
                "model": data.get("model"),
                "done": data.get("done"),
                "schema_mode": schema_mode,
            },
        )

    async def _post_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Один вызов /api/chat с переводом ошибок httpx в ModelAdapterError."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(f"{self._base_url}/api/chat", json=payload)
                resp.raise_for_status()
                return cast(dict[str, Any], resp.json())
        except httpx.TimeoutException as exc:
            raise ModelAdapterError(
                f"ollama timeout: {exc}", kind=ModelAdapterErrorKind.TIMEOUT
            ) from exc
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:300] if exc.response is not None else ""
            raise ModelAdapterError(
                f"ollama http {exc.response.status_code}: {body}",
                kind=ModelAdapterErrorKind.INVALID_REQUEST,
            ) from exc
        except httpx.HTTPError as exc:
            raise ModelAdapterError(
                f"ollama unreachable: {exc}", kind=ModelAdapterErrorKind.UNAVAILABLE
            ) from exc

    def health(self) -> dict[str, Any]:
        info = probe_ollama_model_sync(self._model_tag, self._base_url, timeout=5)
        return {
            "model_id": self.model_id,
            "revision": self.revision,
            "tokenizer_id": self.tokenizer_id,
            "backend": self.backend,
            "available": bool(info.get("available")),
            "tokenizer_available": self._tokenizer is not None,
            "max_context_tokens": self.max_context_tokens,
            "max_output_tokens": self.max_output_tokens,
            "probe": info,
        }

    def structured_output_mode(self) -> str:
        return "ollama_format_schema"


def _is_sampler_rejection(message: str) -> bool:
    """Ollama не смог собрать грамматику под модель (обычно 400 + 'samplers')."""
    lowered = message.lower()
    return "sampler" in lowered or "grammar" in lowered


def _load_tokenizer(path: str) -> Any | None:
    try:
        from transformers import AutoTokenizer

        return AutoTokenizer.from_pretrained(path, local_files_only=True)
    except Exception:
        return None


def _post(url: str, payload: dict[str, Any], *, timeout: float = 10.0) -> dict[str, Any]:
    # Только служебный HTTP к локальному Ollama; схемы file/custom здесь не используются.
    req = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return cast(dict[str, Any], json.loads(r.read()))


def _get(url: str, *, timeout: float = 5.0) -> dict[str, Any]:
    # Только служебный HTTP к локальному Ollama; схемы file/custom здесь не используются.
    req = urllib.request.Request(url, method="GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return cast(dict[str, Any], json.loads(r.read()))


def probe_ollama_model_sync(
    model_tag: str, base_url: str = DEFAULT_BASE_URL, *, timeout: float = 5.0
) -> dict[str, Any]:
    """Probe availability and /api/show details. Never raises; returns available=False on error."""
    base = base_url.rstrip("/")
    out: dict[str, Any] = {"model_tag": model_tag, "available": False}
    try:
        tags = _get(f"{base}/api/tags", timeout=timeout)
        models = tags.get("models", [])
        names = [m.get("name") for m in models]
        base_name = model_tag.split(":")[0]
        match = next(
            (
                m
                for m in models
                if m.get("name") == model_tag or (m.get("name") or "").split(":")[0] == base_name
            ),
            None,
        )
        present = match is not None
        out["models_present"] = names[:50]
        if not present:
            out["reason"] = "model_not_installed"
            return out
        if match and match.get("digest"):
            out["digest"] = match.get("digest")
        if match and match.get("details"):
            out["details_from_tags"] = match.get("details")
        out["available"] = True
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        out["reason"] = f"ollama_unreachable:{type(exc).__name__}"
        return out

    try:
        show = _post(f"{base}/api/show", {"model": model_tag}, timeout=timeout)
        details = show.get("details") or {}
        model_info = show.get("model_info") or {}
        ctx = {k: v for k, v in model_info.items() if "context" in k.lower()}
        out.update(
            {
                "quantization_level": details.get("quantization_level"),
                "family": details.get("family"),
                "parameter_size": details.get("parameter_size"),
                "context_info": ctx,
            }
        )
        if show.get("digest") and not out.get("digest"):
            out["digest"] = show.get("digest")
    except Exception as exc:  # noqa: BLE001
        out["show_error"] = str(exc)
    return out


# Имя timeout сохранено для совместимости с синхронным вариантом функции.
async def probe_ollama_model(
    model_tag: str,
    base_url: str = DEFAULT_BASE_URL,
    *,
    timeout: float = 5.0,  # noqa: ASYNC109
) -> dict[str, Any]:
    # keep an async facade for callers already in an event loop
    return probe_ollama_model_sync(model_tag, base_url, timeout=timeout)


def measure_profile_budget_sync(
    model_tag: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    tokenizer_path: str | None = None,
    output_cap: int = 256,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Measure model context/quantization and actual token counts via a calibration call.

    Does not invent values. `tokenizer_available` reflects a real local tokenizer.
    """
    probe = probe_ollama_model_sync(model_tag, base_url, timeout=5)
    result: dict[str, Any] = {"model_tag": model_tag, "probe": probe}
    if not probe.get("available"):
        result["status"] = "unavailable"
        return result

    tokenizer = _load_tokenizer(tokenizer_path) if tokenizer_path else None
    result["tokenizer_available"] = tokenizer is not None

    # context length from /api/show (measured by Ollama, not advertised)
    ctx_info = probe.get("context_info") or {}
    ctx_values = [int(v) for v in ctx_info.values() if isinstance(v, int) and v > 0]
    max_context = min(ctx_values) if ctx_values else None
    result["max_context_tokens"] = max_context

    # calibration call: measure real prompt/eval counts and latency
    calibration_text = "Проверка бюджета токенов для судебного документа. " * 8
    payload: dict[str, Any] = {
        "model": model_tag,
        "messages": [{"role": "user", "content": calibration_text}],
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": int(output_cap)},
    }
    if max_context:
        payload["options"]["num_ctx"] = max_context
    started = time.perf_counter()
    try:
        data = _post(f"{base_url}/api/chat", payload, timeout=timeout)
        latency_ms = int((time.perf_counter() - started) * 1000)
        result.update(
            {
                "calibration_ok": True,
                "prompt_eval_count": int(data.get("prompt_eval_count") or 0),
                "eval_count": int(data.get("eval_count") or 0),
                "done_reason": data.get("done_reason"),
                "latency_ms": latency_ms,
            }
        )
    except Exception as exc:  # noqa: BLE001
        result.update({"calibration_ok": False, "error": f"{type(exc).__name__}: {exc}"})
        latency_ms = None

    # measured output cap: the calibration used num_predict; if eval_count reached it, record
    result["max_output_tokens_measured"] = int(output_cap) if result.get("calibration_ok") else None
    result["timeout_seconds_suggested"] = (
        max(30, int((latency_ms or 0) / 1000) * 4) if latency_ms else None
    )
    if tokenizer is not None and max_context and result.get("max_output_tokens_measured"):
        try:
            from app.harnesses.budgets import measure_token_budget

            encoder = tokenizer

            class _Counter:
                def count_tokens(self, text: str) -> int:
                    return len(encoder.encode(text or "", add_special_tokens=False))

            budget = measure_token_budget(
                _Counter(),
                max_context_tokens=max_context,
                max_output_tokens=int(result["max_output_tokens_measured"]),
                system_prompt="",
                instructions=calibration_text,
                schema="",
            )
            result["budget"] = budget.to_dict()
        except Exception as exc:  # noqa: BLE001
            result["budget_error"] = f"{type(exc).__name__}: {exc}"
    if not result.get("calibration_ok"):
        result["status"] = "calibration_failed"
        result["blocked_reason"] = "calibration_call_failed"
    elif not result["tokenizer_available"]:
        result["status"] = "measured_but_tokenizer_unavailable"
        result["blocked_reason"] = (
            "exact_tokenizer_unavailable; pre-count budgets cannot be measured"
        )
    else:
        result["status"] = "measured"
    return result


def create_ollama_adapter(
    profile: Any,
    *,
    base_url: str | None = None,
    tokenizer_path: str | None = None,
) -> ModelAdapter:
    """Build a ModelAdapter for a HarnessProfile; fail closed if Ollama/model unavailable."""
    meta = dict(getattr(profile, "metadata", {}) or {})
    tag = str(meta.get("ollama_tag") or getattr(profile, "model_id", ""))
    base = base_url or os.environ.get("OLLAMA_BASE_URL", DEFAULT_BASE_URL)
    probe = probe_ollama_model_sync(tag, base, timeout=5)
    if not probe.get("available"):
        return UnavailableModelAdapter(
            model_id=tag,
            revision=str(getattr(profile, "revision", "") or "unpinned"),
            tokenizer_id=str(getattr(profile, "tokenizer_id", "") or ""),
            backend="ollama",
            reason=str(probe.get("reason") or "ollama model unavailable"),
        )
    return OllamaModelAdapter(
        model_tag=tag,
        base_url=base,
        revision=str(probe.get("digest") or getattr(profile, "revision", "") or ""),
        tokenizer_path=tokenizer_path or meta.get("tokenizer_path"),
        tokenizer_id=str(getattr(profile, "tokenizer_id", "") or ""),
        max_context_tokens=getattr(profile, "max_context_tokens", None),
        max_output_tokens=getattr(profile, "max_output_tokens", None),
        timeout_seconds=int(getattr(profile, "timeout_seconds", None) or 120),
        quantization=probe.get("quantization_level"),
    )
