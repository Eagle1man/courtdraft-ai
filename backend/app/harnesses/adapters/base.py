"""Model adapter contract.

An adapter owns the exact model identity, tokenizer, chat template and failure
behaviour. Harness profiles are not allowed to assume that a template from one
model works for another.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ModelAdapterErrorKind(StrEnum):
    TIMEOUT = "timeout"
    OOM = "out_of_memory"
    TRUNCATED = "truncated"
    MALFORMED_JSON = "malformed_json"
    EMPTY_RESPONSE = "empty_response"
    UNAVAILABLE = "unavailable"
    INVALID_REQUEST = "invalid_request"
    UNKNOWN = "unknown"


class ModelAdapterError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        kind: ModelAdapterErrorKind = ModelAdapterErrorKind.UNKNOWN,
        retryable: bool | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.details = details or {}
        if retryable is None:
            retryable = kind in {
                ModelAdapterErrorKind.TIMEOUT,
                ModelAdapterErrorKind.MALFORMED_JSON,
                ModelAdapterErrorKind.EMPTY_RESPONSE,
                ModelAdapterErrorKind.UNAVAILABLE,
            }
        self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": str(self.kind),
            "message": str(self),
            "retryable": self.retryable,
            "details": self.details,
        }


@dataclass(slots=True)
class ModelResponse:
    text: str = ""
    structured_data: dict[str, Any] | None = None
    finish_reason: str = "stop"
    usage: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    def require_text(self) -> str:
        if not self.text.strip():
            raise ModelAdapterError(
                "model returned empty response",
                kind=ModelAdapterErrorKind.EMPTY_RESPONSE,
            )
        return self.text


class ModelAdapter(ABC):
    """Identity + generation + tokenizer in one object."""

    model_id: str
    revision: str
    adapter_id: str | None
    tokenizer_id: str
    backend: str
    max_context_tokens: int | None
    max_output_tokens: int | None

    @abstractmethod
    def count_tokens(self, text: str) -> int:
        """Count tokens with the exact tokenizer used for generation."""

    @abstractmethod
    async def generate(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int,
        temperature: float = 0.0,
        response_schema: dict[str, Any] | None = None,
        thinking: bool | None = None,
    ) -> ModelResponse:
        """Generate one completion. No network policy lives here."""

    def chat_template(self) -> str | None:
        """Return the actual template string when the backend exposes it."""

        return None

    def structured_output_mode(self) -> str:
        return "unknown"

    def health(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "revision": self.revision,
            "adapter_id": self.adapter_id,
            "tokenizer_id": self.tokenizer_id,
            "backend": self.backend,
            "max_context_tokens": self.max_context_tokens,
            "max_output_tokens": self.max_output_tokens,
        }

    def identity(self) -> tuple[str, str, str | None]:
        return (self.model_id, self.revision, self.adapter_id)


class UnavailableModelAdapter(ModelAdapter):
    """Explicit placeholder for a profile whose weights are not installed.

    It fails closed instead of pretending to produce a model answer.
    """

    def __init__(self, *, model_id: str, revision: str, adapter_id: str | None = None,
                 tokenizer_id: str = "", backend: str = "unavailable",
                 reason: str = "model is not available") -> None:
        self.model_id = model_id
        self.revision = revision
        self.adapter_id = adapter_id
        self.tokenizer_id = tokenizer_id or model_id
        self.backend = backend
        self.max_context_tokens = None
        self.max_output_tokens = None
        self.reason = reason

    def count_tokens(self, text: str) -> int:
        raise ModelAdapterError(
            f"tokenizer unavailable: {self.reason}",
            kind=ModelAdapterErrorKind.UNAVAILABLE,
        )

    async def generate(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int,
        temperature: float = 0.0,
        response_schema: dict[str, Any] | None = None,
        thinking: bool | None = None,
    ) -> ModelResponse:
        raise ModelAdapterError(
            f"model unavailable: {self.reason}",
            kind=ModelAdapterErrorKind.UNAVAILABLE,
        )
