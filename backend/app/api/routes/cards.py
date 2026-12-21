"""Эндпоинты модуля «Карточки дела» (оба домена: criminal и civil).

Роутер — тонкий переводчик HTTP в вызовы `CardService`. Юридические
блокеры живут в сервисе; здесь только коды ответов:

* 404 — карточка не найдена;
* 409 — действие нарушает железный блокер (нет source_refs, needs_check
  не пуст, источник аргумента не подтверждён);
* 422 — некорректные данные действия (например, отклонение без причины).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.evidence_pack import build_evidence_pack
from app.auth.rbac import require_roles
from app.cards.schemas import (
    CardActionIn,
    CardAutobuildIn,
    CardCreate,
    CardGraphOut,
    CardOut,
)
from app.cards.service import (
    CardBlockedError,
    CardNotFoundError,
    CardService,
    CardValidationError,
)
from app.db.repositories import CaseRepository, DocumentRepository
from app.services.case_service import db, session_scope

router = APIRouter(prefix="/api/cards", tags=["cards"])

#: Запись в граф (создание, действия) — admin/lawyer; в AUTH_MODE=off
#: зависимость возвращает None и никого не ограничивает.
Writer = Depends(require_roles("admin", "lawyer"))


async def get_session() -> AsyncIterator[AsyncSession]:
    if not db.available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="База данных недоступна. Проверьте подключение в .env (DATABASE_URL).",
        )
    async with session_scope(db.factory) as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.post(
    "/autobuild",
    response_model=list[CardOut],
    dependencies=[Writer],
)
async def autobuild_cards(payload: CardAutobuildIn, session: SessionDep) -> list[CardOut]:
    """POST /api/cards/autobuild — автоматически создать карточки из фактов доказательств.

    Строит карточки фактов из уже извлечённого бандла EvidencePack (без LLM,
    без повторного OCR/ASR). У каждой карточки есть source_refs с документ-страница.
    Повторный вызов безопасен: дубликаты не создаются.
    """
    import uuid as _uuid

    try:
        case_uuid = _uuid.UUID(payload.case_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="case_id должен быть UUID строкой",
        ) from exc

    case = await CaseRepository(session).get(case_uuid)
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Дело не найдено"
        )

    documents = await DocumentRepository(session).list_for_case(case.id)
    if not documents:
        return []

    pack = build_evidence_pack(
        case.case_number,
        case.court_name,
        case.category,
        documents,
        case_type=case.case_type,
        filing_date=getattr(case, "filing_date", None),
    )
    document_ids = {doc.filename: str(doc.id) for doc in documents}
    created = await CardService(session).autobuild_from_pack(
        case_id=str(case.id),
        pack=pack,
        document_ids=document_ids,
    )
    return [CardOut.model_validate(card) for card in created]  # type: ignore[attr-defined]


@router.get("", response_model=list[CardOut])
async def list_cards(
    session: SessionDep,
    case_id: Annotated[str | None, Query(max_length=200)] = None,
    type: Annotated[str | None, Query(max_length=40)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
) -> list[CardOut]:
    """GET /api/cards — очередь проверки с фильтрами.

    Порядок: карточки с `needs_check`, затем `priority=blocker`, затем
    по дате создания.
    """
    cards = await CardService(session).list(case_id=case_id, type=type, status=status)
    return [CardOut.model_validate(card) for card in cards]


@router.post(
    "",
    response_model=CardOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Writer],
)
async def create_card(payload: CardCreate, session: SessionDep) -> CardOut:
    """POST /api/cards — создать карточку (статус draft, версия 1)."""
    try:
        card = await CardService(session).create(payload)
    except CardValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return CardOut.model_validate(card)


@router.get("/{card_id}", response_model=CardOut)
async def get_card(card_id: str, session: SessionDep) -> CardOut:
    """GET /api/cards/{card_id} — карточка по идентификатору."""
    card = await CardService(session).get(card_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Карточка не найдена"
        )
    return CardOut.model_validate(card)


@router.post(
    "/{card_id}/action",
    response_model=CardOut,
    dependencies=[Writer],
)
async def act_on_card(
    card_id: str, payload: CardActionIn, session: SessionDep
) -> CardOut:
    """POST /api/cards/{card_id}/action — confirm|edit|reject|link|flag."""
    try:
        card = await CardService(session).act(
            card_id, payload.action, payload=payload.payload
        )
    except CardNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except CardBlockedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except CardValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return CardOut.model_validate(card)


@router.get("/{card_id}/graph", response_model=CardGraphOut)
async def card_graph(card_id: str, session: SessionDep) -> CardGraphOut:
    """GET /api/cards/{card_id}/graph — карточка и соседи по связям."""
    try:
        return await CardService(session).graph(card_id)
    except CardNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
