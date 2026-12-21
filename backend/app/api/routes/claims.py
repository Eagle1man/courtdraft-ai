"""Конструктор искового заявления (фаза 0, без генерации)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.routes.cases import SessionDep
from app.drafting.claim_builder import ClaimBuildInput, build_claim
from app.drafting.claim_suggest import suggest_claim_data
from app.schemas.claim import ClaimBuildIn, ClaimBuildOut, ClaimSuggestOut
from app.services.case_service import CaseService

router = APIRouter(prefix="/api/cases", tags=["claims"])


@router.post("/{case_id}/claim", response_model=ClaimBuildOut)
async def build_claim_constructor(
    case_id: uuid.UUID,
    payload: ClaimBuildIn,
    session: SessionDep,
) -> ClaimBuildOut:
    """Построить скелет иска по ст. 131/132 ГПК РФ и выполнить проверки.

    Синхронно, без вызова модели: использует только переданные данные
    и карточку дела. Отсутствующие сведения возвращаются как пробелы.
    """
    service = CaseService(session)
    case = await service.get_case(case_id)
    if case is None or getattr(case, "is_archived", False):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Дело не найдено")

    data = payload.model_dump()
    # Подстановка реквизитов суда из карточки дела, если не переданы явно.
    if not str(data.get("court_name") or "").strip() and case.court_name:
        data["court_name"] = case.court_name
    if not str(data.get("category") or "").strip() and case.category:
        data["category"] = case.category

    claim_input = ClaimBuildInput.from_dict(data)
    result = build_claim(claim_input)
    return ClaimBuildOut(**result)


@router.post("/{case_id}/claim/suggest", response_model=ClaimSuggestOut)
async def suggest_claim(
    case_id: uuid.UUID,
    session: SessionDep,
) -> ClaimSuggestOut:
    """Автозаполнить форму иска из материалов дела.

    Детерминированно, без модели: извлекает суд, стороны, требования,
    обстоятельства и приложения из загруженных документов. Ничего не
    придумывает: чего нет в материалах — помечается как «дозаполните».
    """
    service = CaseService(session)
    case = await service.get_case(case_id)
    if case is None or getattr(case, "is_archived", False):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Дело не найдено")

    documents = await service.documents.list_for_case(case_id)
    suggestion = suggest_claim_data(case, documents)
    return ClaimSuggestOut(**suggestion)
