"""HTTP-контракт карточек дела: коды, блокеры и окрестность графа."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import AppEnv, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db


def _settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "cards_api.db"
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
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    settings = _settings(tmp_path)
    assert await db.connect(settings)
    await ensure_schema()
    app = create_app(settings)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(
            transport=transport, base_url="http://test"
        ) as test_client:
            yield test_client
    finally:
        await db.disconnect()


async def _create(
    client: AsyncClient,
    *,
    card_id: str,
    case_id: str = "case_api",
    type: str = "evidence",
    domain: str = "civil",
    source_refs: list[dict[str, Any]] | None = None,
    needs_check: list[str] | None = None,
    links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    response = await client.post(
        "/api/cards",
        json={
            "id": card_id,
            "case_id": case_id,
            "type": type,
            "domain": domain,
            "title": "Карточка API",
            "source_refs": source_refs or [],
            "needs_check": needs_check or [],
            "links": links or [],
        },
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def test_create_returns_201_and_draft(client: AsyncClient) -> None:
    card = await _create(client, card_id="card_api_1")
    assert card["status"] == "draft"
    assert card["version"] == 1
    assert card["history"][0]["what"] == "создана"


async def test_confirm_without_sources_returns_409(client: AsyncClient) -> None:
    card = await _create(client, card_id="card_api_nosrc")
    response = await client.post(
        f"/api/cards/{card['id']}/action", json={"action": "confirm"}
    )
    assert response.status_code == 409
    assert "источник" in response.json()["detail"]


async def test_argument_with_unconfirmed_source_returns_409(
    client: AsyncClient,
) -> None:
    evidence = await _create(client, card_id="card_api_ev")
    argument = await _create(
        client,
        card_id="card_api_arg",
        type="argument",
        source_refs=[{"doc": "том 1, л.д. 5"}],
        links=[{"to": evidence["id"], "rel": "supports"}],
    )
    response = await client.post(
        f"/api/cards/{argument['id']}/action", json={"action": "confirm"}
    )
    assert response.status_code == 409
    assert "не подтверждены" in response.json()["detail"]


async def test_reject_without_reason_returns_422(client: AsyncClient) -> None:
    card = await _create(client, card_id="card_api_reject")
    response = await client.post(
        f"/api/cards/{card['id']}/action", json={"action": "reject", "payload": {}}
    )
    assert response.status_code == 422
    assert "причины" in response.json()["detail"]


async def test_list_get_and_graph_return_200(client: AsyncClient) -> None:
    first = await _create(client, card_id="card_api_a", case_id="case_graph")
    second = await _create(client, card_id="card_api_b", case_id="case_graph")
    linked = await client.post(
        f"/api/cards/{first['id']}/action",
        json={"action": "link", "payload": {"to": second["id"], "rel": "based_on"}},
    )
    assert linked.status_code == 200

    listing = await client.get("/api/cards", params={"case_id": "case_graph"})
    assert listing.status_code == 200
    assert {item["id"] for item in listing.json()} == {first["id"], second["id"]}

    single = await client.get(f"/api/cards/{first['id']}")
    assert single.status_code == 200
    assert single.json()["status"] == "linked"

    graph = await client.get(f"/api/cards/{second['id']}/graph")
    assert graph.status_code == 200
    body = graph.json()
    assert body["card"]["id"] == second["id"]
    assert [item["id"] for item in body["incoming"]] == [first["id"]]
    assert body["edges"][0]["rel"] == "based_on"


async def test_get_unknown_card_returns_404(client: AsyncClient) -> None:
    response = await client.get("/api/cards/card_missing")
    assert response.status_code == 404
