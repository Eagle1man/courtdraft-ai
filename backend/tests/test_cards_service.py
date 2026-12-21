"""Сервис карточек: жизненный цикл, железные блокеры, очередь и граф."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.cards import CardBlockedError, CardCreate, CardService, CardValidationError
from app.config import AppEnv, Settings
from app.db.bootstrap import ensure_schema
from app.models.entities import CaseCard
from app.services.case_service import db, session_scope


def _settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "cards_service.db"
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        llm_provider="mock",
    )


@pytest_asyncio.fixture
async def session(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    assert await db.connect(_settings(tmp_path))
    await ensure_schema()
    try:
        async with session_scope(db.factory) as current:
            yield current
    finally:
        await db.disconnect()


def _create_payload(
    *,
    card_id: str | None = None,
    type: str = "evidence",
    domain: str = "criminal",
    case_id: str = "case_test",
    priority: str = "normal",
    source_refs: list[dict[str, str]] | None = None,
    needs_check: list[str] | None = None,
    links: list[dict[str, str]] | None = None,
) -> CardCreate:
    return CardCreate(
        id=card_id,
        case_id=case_id,
        type=type,
        domain=domain,
        title="Тестовая карточка",
        priority=priority,
        source_refs=source_refs or [],
        needs_check=needs_check or [],
        links=links or [],
    )


async def _create(session: AsyncSession, **kwargs: Any) -> CaseCard:
    return await CardService(session).create(_create_payload(**kwargs))


async def test_create_defaults_draft_version_one_and_history(session: AsyncSession) -> None:
    card = await _create(session, card_id="card_0001")
    assert card.status == "draft"
    assert card.version == 1
    assert card.history[0]["what"] == "создана"
    assert card.created is not None
    assert card.updated is not None


async def test_confirm_without_source_refs_is_blocked(session: AsyncSession) -> None:
    card = await _create(session, card_id="card_nosrc")
    with pytest.raises(CardBlockedError, match="нет ссылок на источники"):
        await CardService(session).act(card.id, "confirm")


async def test_confirm_with_needs_check_is_blocked(session: AsyncSession) -> None:
    card = await _create(
        session,
        card_id="card_pending",
        source_refs=[{"doc": "том 1, л.д. 2"}],
        needs_check=["сверить дату"],
    )
    with pytest.raises(CardBlockedError, match="непроверенные пункты"):
        await CardService(session).act(card.id, "confirm")


async def test_confirm_with_sources_and_empty_needs_check_succeeds(
    session: AsyncSession,
) -> None:
    card = await _create(
        session,
        card_id="card_ok",
        source_refs=[{"doc": "том 1, л.д. 2", "quote": "цитата"}],
    )
    updated = await CardService(session).act(card.id, "confirm")
    assert updated.status == "confirmed"
    assert updated.version == 2
    assert updated.history[-1]["what"] == "подтверждена адвокатом"


async def test_argument_confirm_is_blocked_when_source_not_confirmed(
    session: AsyncSession,
) -> None:
    evidence = await _create(session, card_id="card_ev_draft")
    argument = await _create(
        session,
        card_id="card_arg_bad",
        type="argument",
        source_refs=[{"doc": "том 2, л.д. 87"}],
        links=[{"to": evidence.id, "rel": "supports"}],
    )
    with pytest.raises(CardBlockedError, match="источники не подтверждены"):
        await CardService(session).act(argument.id, "confirm")


async def test_argument_confirm_succeeds_when_all_sources_confirmed(
    session: AsyncSession,
) -> None:
    evidence = await _create(
        session,
        card_id="card_ev_ok",
        source_refs=[{"doc": "том 2, л.д. 87"}],
    )
    service = CardService(session)
    await service.act(evidence.id, "confirm")
    argument = await _create(
        session,
        card_id="card_arg_ok",
        type="argument",
        source_refs=[{"doc": "том 2, л.д. 87"}],
        links=[{"to": evidence.id, "rel": "based_on"}],
    )
    updated = await service.act(argument.id, "confirm")
    assert updated.status == "confirmed"


async def test_edit_bumps_version_and_writes_history(session: AsyncSession) -> None:
    card = await _create(session, card_id="card_edit")
    updated = await CardService(session).act(
        card.id,
        "edit",
        payload={"title": "Новое название", "data": {"kind": "протокол"}},
    )
    assert updated.version == 2
    assert updated.title == "Новое название"
    assert updated.data == {"kind": "протокол"}
    assert "изменена" in updated.history[-1]["what"]


async def test_reject_requires_reason(session: AsyncSession) -> None:
    card = await _create(session, card_id="card_reject")
    service = CardService(session)
    with pytest.raises(CardValidationError, match="требует причины"):
        await service.act(card.id, "reject", payload={})

    updated = await service.act(card.id, "reject", payload={"reason": "дубликат"})
    assert updated.status == "rejected"
    assert "дубликат" in updated.history[-1]["what"]


async def test_flag_adds_needs_check_and_moves_to_review(session: AsyncSession) -> None:
    card = await _create(session, card_id="card_flag")
    updated = await CardService(session).act(
        card.id, "flag", payload={"reason": "сверить дату вручения"}
    )
    assert updated.status == "review"
    assert updated.needs_check == ["сверить дату вручения"]
    assert updated.version == 2


async def test_link_sets_status_linked_and_graph_returns_neighbours(
    session: AsyncSession,
) -> None:
    first = await _create(session, card_id="card_a")
    second = await _create(session, card_id="card_b", type="evidence")
    service = CardService(session)

    linked = await service.act(first.id, "link", payload={"to": second.id, "rel": "based_on"})
    assert linked.status == "linked"
    assert {"to": second.id, "rel": "based_on"} in linked.links

    graph = await service.graph(second.id)
    assert graph.card.id == second.id
    assert [card.id for card in graph.incoming] == [first.id]
    assert {"from": first.id, "to": second.id, "rel": "based_on"} in graph.edges


async def test_list_orders_needs_check_then_blocker_then_created(
    session: AsyncSession,
) -> None:
    service = CardService(session)
    await _create(session, card_id="card_low", priority="low", case_id="case_queue")
    await _create(session, card_id="card_blocker", priority="blocker", case_id="case_queue")
    await _create(
        session,
        card_id="card_check",
        priority="low",
        case_id="case_queue",
        needs_check=["проверить"],
    )

    ordered = await service.list(case_id="case_queue")
    assert [card.id for card in ordered][:2] == ["card_check", "card_blocker"]


async def test_list_filters_by_type_and_status(session: AsyncSession) -> None:
    await _create(session, card_id="card_ev", type="evidence", case_id="case_filter")
    await _create(session, card_id="card_norm", type="norm", case_id="case_filter")
    cards = await CardService(session).list(
        case_id="case_filter", type="norm", status="draft"
    )
    assert [card.id for card in cards] == ["card_norm"]
