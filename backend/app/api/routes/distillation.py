"""Эндпоинты платформы дистилляции CDTP.

Роутер отдаёт состояние реестров и позволяет создавать задачи и переводить
модели по жизненному циклу. Обучение и сетевые вызовы здесь не выполняются.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings, get_settings
from app.distillation.config import DEFAULT_SETTINGS, DistillationSettings
from app.distillation.datasets.registry import DatasetRegistry
from app.distillation.registry.models import ModelRegistry, ModelStatus
from app.distillation.schema import Difficulty, SourceMode, TaskType
from app.distillation.tasks import default_registry

router = APIRouter(prefix="/api/distillation", tags=["distillation"])

HTTP_422 = status.HTTP_422_UNPROCESSABLE_CONTENT


def settings_of(request: Request) -> Settings:
    """Настройки приложения, взятые из состояния приложения."""
    return getattr(request.app.state, "settings", None) or get_settings()


def distillation_settings_of(request: Request) -> DistillationSettings:
    """Настройки дистилляции, взятые из состояния приложения."""
    return (
        getattr(request.app.state, "distillation_settings", None)
        or DEFAULT_SETTINGS
    )


def _distillation_root(cfg: Settings) -> Path:
    return Path(cfg.storage_dir) / "distillation"


def _dataset_registry(cfg: Settings) -> DatasetRegistry:
    return DatasetRegistry(_distillation_root(cfg) / "datasets")


def _model_registry(cfg: Settings) -> ModelRegistry:
    return ModelRegistry(_distillation_root(cfg) / "models")


def _require_enabled(ds: DistillationSettings) -> None:
    if not ds.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Дистилляция отключена в настройках приложения.",
        )


class TaskCreateIn(BaseModel):
    """Тело запроса на создание задачи дистилляции."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=1, max_length=128)
    task_type: TaskType
    difficulty: Difficulty = Difficulty.MEDIUM
    source_mode: SourceMode = SourceMode.SYNTHETIC
    input: dict[str, object]


class ModelTransitionIn(BaseModel):
    """Тело запроса на переход статуса модели."""

    model_config = ConfigDict(extra="forbid")

    to_status: ModelStatus
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)


@router.get("/health")
async def health(
    ds: DistillationSettings = Depends(distillation_settings_of),
) -> dict[str, object]:
    """Состояние подсистемы дистилляции."""
    registry = default_registry()
    return {"enabled": ds.enabled, "tasks": len(registry.all_types())}


@router.get("/tasks")
async def list_tasks(
    ds: DistillationSettings = Depends(distillation_settings_of),
) -> list[dict[str, object]]:
    """Список типов задач с описанием и обязательными полями."""
    _require_enabled(ds)
    registry = default_registry()
    items: list[dict[str, object]] = []
    for task_type in registry.all_types():
        spec = registry.get(task_type)
        items.append(
            {
                "task_type": spec.task_type.value,
                "description": spec.description,
                "required_input_fields": list(spec.required_input_fields),
                "contract_version": spec.contract_version,
            }
        )
    return items


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreateIn,
    ds: DistillationSettings = Depends(distillation_settings_of),
) -> dict[str, object]:
    """Создать задачу дистилляции по контракту реестра."""
    _require_enabled(ds)
    registry = default_registry()
    try:
        task = registry.build_task(
            payload.task_type,
            task_id=payload.task_id,
            created_at=datetime.now(UTC),
            input=dict(payload.input),
            difficulty=payload.difficulty,
            source_mode=payload.source_mode,
        )
    except KeyError as exc:
        raise HTTPException(status_code=HTTP_422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=HTTP_422, detail=str(exc)) from exc
    return task.model_dump(mode="json")


@router.get("/datasets")
async def get_dataset(
    dataset_id: Annotated[str, Query(min_length=1)],
    version: Annotated[str, Query(min_length=1)],
    cfg: Settings = Depends(settings_of),
    ds: DistillationSettings = Depends(distillation_settings_of),
) -> dict[str, object]:
    """Вернуть манифест версии датасета."""
    _require_enabled(ds)
    registry = _dataset_registry(cfg)
    try:
        manifest = registry.load_manifest(dataset_id, version)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Датасет {dataset_id!r} версии {version!r} не найден.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return manifest.model_dump(mode="json")


@router.get("/models")
async def list_models(
    cfg: Settings = Depends(settings_of),
    ds: DistillationSettings = Depends(distillation_settings_of),
    status_filter: Annotated[ModelStatus | None, Query(alias="status")] = None,
) -> list[dict[str, object]]:
    """Список моделей из реестра, при необходимости отфильтрованный по статусу."""
    _require_enabled(ds)
    registry = _model_registry(cfg)
    if status_filter is None:
        records = []
        for model_status in ModelStatus:
            records.extend(registry.list_by_status(model_status))
    else:
        records = registry.list_by_status(status_filter)
    records.sort(key=lambda item: (item.created_at, item.model_id))
    return [record.model_dump(mode="json") for record in records]


@router.post("/models/{model_id}/transition")
async def transition_model(
    model_id: str,
    payload: ModelTransitionIn,
    cfg: Settings = Depends(settings_of),
    ds: DistillationSettings = Depends(distillation_settings_of),
) -> dict[str, object]:
    """Выполнить допустимый переход статуса модели."""
    _require_enabled(ds)
    registry = _model_registry(cfg)
    try:
        event = registry.transition(
            model_id,
            to_status=payload.to_status,
            actor=payload.actor,
            reason=payload.reason,
            now=datetime.now(UTC),
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Модель {model_id!r} не найдена.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return event.model_dump(mode="json")
