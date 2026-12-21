"""Тесты API платформы дистилляции CDTP."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.routes.distillation import router as distillation_router
from app.config import AppEnv, EmbeddingProviderName, LLMProviderName, Settings
from app.distillation.config import DistillationSettings
from app.distillation.registry.models import ModelRecord, ModelRegistry, ModelStatus
from app.main import create_app


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env=AppEnv.DEVELOPMENT,
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
        ollama_enabled=False,
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "storage" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        runs_dir=tmp_path / "runs",
    )


def _make_app(tmp_path: Path, *, enabled: bool) -> tuple[object, Settings]:
    settings = _settings(tmp_path)
    app = create_app(settings)
    app.include_router(distillation_router)
    app.state.distillation_settings = DistillationSettings(enabled=enabled)
    return app, settings


@pytest.fixture
async def disabled_client(tmp_path: Path) -> AsyncClient:
    app, _ = _make_app(tmp_path, enabled=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def enabled_client(tmp_path: Path) -> AsyncClient:
    app, _ = _make_app(tmp_path, enabled=True)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _distillation_root(settings: Settings) -> Path:
    return Path(settings.storage_dir) / "distillation"


def _model_record(model_id: str = "model-1") -> ModelRecord:
    return ModelRecord.model_validate(
        {
            "model_id": model_id,
            "base_model": "qwen3.5:4b",
            "adapter_path": "/models/adapter-1",
            "dataset_id": "ds-1",
            "dataset_version": "v1",
            "training_config_hash": "hash-1",
            "evaluation_id": "eval-1",
            "status": ModelStatus.STAGING,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "note": "",
        }
    )


async def test_health_when_disabled_returns_200(disabled_client: AsyncClient) -> None:
    response = await disabled_client.get("/api/distillation/health")

    assert response.status_code == 200
    assert response.json() == {"enabled": False, "tasks": 10}


async def test_tasks_when_disabled_returns_409(disabled_client: AsyncClient) -> None:
    response = await disabled_client.get("/api/distillation/tasks")

    assert response.status_code == 409
    assert "отключ" in response.json()["detail"].lower()


async def test_tasks_when_enabled_returns_10_types(enabled_client: AsyncClient) -> None:
    response = await enabled_client.get("/api/distillation/tasks")

    assert response.status_code == 200
    data = response.json()
    assert len(data) == 10
    first = data[0]
    assert "task_type" in first
    assert "description" in first
    assert "required_input_fields" in first


async def test_create_task_with_valid_body_returns_task(enabled_client: AsyncClient) -> None:
    response = await enabled_client.post(
        "/api/distillation/tasks",
        json={
            "task_id": "task-1",
            "task_type": "FACT_EXTRACTION",
            "difficulty": "MEDIUM",
            "source_mode": "SYNTHETIC",
            "input": {"text": "Истец просит взыскать 1000 рублей."},
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["task_id"] == "task-1"
    assert data["task_type"] == "FACT_EXTRACTION"
    assert data["status"] == "CREATED"


async def test_create_task_with_missing_required_input_returns_422(
    enabled_client: AsyncClient,
) -> None:
    response = await enabled_client.post(
        "/api/distillation/tasks",
        json={
            "task_id": "task-2",
            "task_type": "FACT_EXTRACTION",
            "difficulty": "MEDIUM",
            "source_mode": "SYNTHETIC",
            "input": {},
        },
    )

    assert response.status_code == 422


async def test_get_dataset_unknown_version_returns_404(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path, enabled=True)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/distillation/datasets",
            params={"dataset_id": "ds-missing", "version": "v1"},
        )

    assert response.status_code == 404


async def test_list_models_empty_registry_returns_empty_list(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path, enabled=True)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/distillation/models")

    assert response.status_code == 200
    assert response.json() == []


async def test_transition_forbidden_returns_409(tmp_path: Path) -> None:
    app, settings = _make_app(tmp_path, enabled=True)
    registry = ModelRegistry(_distillation_root(settings) / "models")
    registry.register(_model_record("model-1"))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/distillation/models/model-1/transition",
            json={
                "to_status": "ROLLED_BACK",
                "actor": "reviewer",
                "reason": "not allowed from staging",
            },
        )

    assert response.status_code == 409
    assert "переход" in response.json()["detail"].lower()


async def test_transition_staging_to_accepted_returns_200_and_records_event(
    tmp_path: Path,
) -> None:
    app, settings = _make_app(tmp_path, enabled=True)
    registry = ModelRegistry(_distillation_root(settings) / "models")
    registry.register(_model_record("model-2"))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/distillation/models/model-2/transition",
            json={
                "to_status": "ACCEPTED",
                "actor": "reviewer",
                "reason": "metrics ok",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["model_id"] == "model-2"
    assert data["from_status"] == "STAGING"
    assert data["to_status"] == "ACCEPTED"

    stored_registry = ModelRegistry(_distillation_root(settings) / "models")
    events = stored_registry.events("model-2")
    assert len(events) == 1
    assert events[0].to_status == ModelStatus.ACCEPTED
    assert stored_registry.get("model-2").status == ModelStatus.ACCEPTED
