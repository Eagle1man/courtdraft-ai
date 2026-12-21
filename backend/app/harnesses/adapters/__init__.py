"""Model adapter implementations live here; base.py defines the contract."""

from app.harnesses.adapters.base import (
    ModelAdapter,
    ModelAdapterError,
    ModelAdapterErrorKind,
    ModelResponse,
    UnavailableModelAdapter,
)
from app.harnesses.adapters.ollama import (
    OllamaModelAdapter,
    create_ollama_adapter,
    measure_profile_budget_sync,
    probe_ollama_model,
    probe_ollama_model_sync,
)

__all__ = [
    "ModelAdapter",
    "ModelAdapterError",
    "ModelAdapterErrorKind",
    "ModelResponse",
    "OllamaModelAdapter",
    "UnavailableModelAdapter",
    "create_ollama_adapter",
    "measure_profile_budget_sync",
    "probe_ollama_model",
    "probe_ollama_model_sync",
]
