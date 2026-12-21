"""Эндпоинт аналитики практики по суду/судье.

Слой тонкий: валидация, сбор параметров, ответ. Внутри не считает и не решает.
Логика — в `app.rag.judge_stats`.

Ответ отдаёт 200, даже когда данных нет: пустота полезна для оператора — это
видно из ответа, а не из ошибок сети, и частный показатель не выглядит как
вывод.

Важно: ФИО судьи — персональные данные. Предпочтительный канал — POST с
JSON-телом (не попадает в URL/query-логи). GET оставлен для совместимости.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.config import Settings, get_settings
from app.rag.judge_stats import judge_practice_stats
from app.schemas.practice import JudgePracticeRequest, JudgePracticeResponse

router = APIRouter(prefix="/api/practice", tags=["practice"])


def settings_of(request: Request) -> Settings:
    """Настройки: из состояния приложения, если есть, иначе из .env."""
    return getattr(request.app.state, "settings", None) or get_settings()


def _validate_year_range(year_from: int | None, year_to: int | None) -> None:
    if year_from is not None and year_to is not None and year_from > year_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="year_from не может быть больше year_to",
        )


async def _judge_practice_response(
    request: Request,
    *,
    court: str,
    judge: str,
    article: str,
    year_from: int | None,
    year_to: int | None,
) -> JudgePracticeResponse:
    _validate_year_range(year_from, year_to)
    # ФИО судьи (judge) намеренно не логируется: это ПДн.
    stats = await judge_practice_stats(
        court=court,
        judge=judge,
        article=article,
        year_from=year_from,
        year_to=year_to,
        settings=settings_of(request),
    )
    return JudgePracticeResponse.model_validate(stats.as_dict())


@router.post("/judge", response_model=JudgePracticeResponse)
async def judge_practice_post(
    request: Request,
    payload: JudgePracticeRequest,
) -> JudgePracticeResponse:
    """POST /api/practice/judge — показатели по суду/судье и статье.

    Предпочтительный вариант: параметры передаются в JSON-теле, поэтому ФИО
    судьи не попадает в URL и query-логи прокси/сервера.

    `judge` не обязателен. Если он не найден в размеченных данных, ответ будет
    содержать `judge_matched=false`, а показатели считаются по суду — это видно в
    `notes`. Показатели остаются наблюдением, а не выводом системы.
    """
    return await _judge_practice_response(
        request,
        court=payload.court,
        judge=payload.judge,
        article=payload.article,
        year_from=payload.year_from,
        year_to=payload.year_to,
    )


@router.get("/judge", response_model=JudgePracticeResponse)
async def judge_practice(
    request: Request,
    court: Annotated[str, Query(min_length=1, max_length=300)],
    judge: Annotated[str, Query(max_length=300)] = "",
    article: Annotated[str, Query(max_length=100)] = "",
    year_from: Annotated[int | None, Query(ge=1900, le=2100)] = None,
    year_to: Annotated[int | None, Query(ge=1900, le=2100)] = None,
) -> JudgePracticeResponse:
    """GET /api/practice/judge — показатели по суду/судье и статье.

    Вариант для совместимости. Предпочтителен POST с JSON-телом: GET передаёт
    параметры (включая ФИО судьи) в query-строке, которая может попасть в
    access-логи.

    `judge` не обязателен. Если он не найден в размеченных данных, ответ будет
    содержать `judge_matched=false`, а показатели считаются по суду — это видно в
    `notes`. Показатели остаются наблюдением, а не выводом системы.
    """
    return await _judge_practice_response(
        request,
        court=court,
        judge=judge,
        article=article,
        year_from=year_from,
        year_to=year_to,
    )
