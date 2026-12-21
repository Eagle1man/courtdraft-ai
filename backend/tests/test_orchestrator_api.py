"""M4 шаг 4: эндпоинты запуска и чтения трассы."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.routes import agents as agents_routes
from app.config import EmbeddingProviderName, LLMProviderName, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db

RUN_ID = "agents-api-test"


@pytest_asyncio.fixture
async def client(tmp_path: Any) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'agents.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        demo_dir=tmp_path / "demo",
        runs_dir=tmp_path / "runs",
        orchestrator_enabled=True,
        license_required=False,
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
    )
    assert await db.connect(settings), "тесту нужна рабочая БД"
    await ensure_schema()
    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            yield http_client
    finally:
        await db.disconnect()


def _fake_run(settings: Settings) -> Any:
    async def run(
        case_id: uuid.UUID, *, actor: str, settings: Settings | None = None,
        document_kind: str | None = None,
    ) -> dict[str, Any]:
        cfg = settings or Settings(_env_file=None)
        destination = cfg.runs_dir / f"{RUN_ID}.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(
            {
                "run_id": RUN_ID,
                "case_id": str(case_id),
                "status": "completed",
                "actor": actor,
            }
        )
        await asyncio.to_thread(destination.write_text, content, "utf-8")
        return {"run_id": RUN_ID, "status": "completed"}

    return run


class TestAgentRoutes:
    async def test_run_and_trace(
        self, client: AsyncClient, monkeypatch: Any, tmp_path: Any
    ) -> None:
        settings = Settings(_env_file=None, runs_dir=tmp_path / "runs")
        monkeypatch.setattr(agents_routes, "run_orchestrator", _fake_run(settings))

        created = await client.post(
            "/api/cases",
            json={
                "case_number": "2-1/2026",
                "court_name": "Суд",
                "case_type": "civil",
                "is_synthetic": True,
            },
        )
        assert created.status_code == 201
        case_id = created.json()["id"]

        run = await client.post(
            "/api/agents/run", json={"case_id": case_id, "actor": "судья"}
        )
        assert run.status_code == 201
        assert run.json()["run_id"] == RUN_ID

        trace = await client.get(f"/api/runs/{RUN_ID}")
        assert trace.status_code == 200
        assert trace.json()["case_id"] == case_id
        assert trace.json()["status"] == "completed"

    async def test_unknown_trace_is_404(self, client: AsyncClient) -> None:
        assert (await client.get("/api/runs/agents-none")).status_code == 404

    async def test_bad_run_id_is_422(self, client: AsyncClient) -> None:
        assert (await client.get("/api/runs/bad!id")).status_code == 422

    async def test_bad_case_id_is_422(self, client: AsyncClient) -> None:
        response = await client.post("/api/agents/run", json={"case_id": "мусор"})
        assert response.status_code == 422

    async def test_unknown_case_is_404(self, client: AsyncClient) -> None:
        unknown = str(uuid.uuid4())
        response = await client.post("/api/agents/run", json={"case_id": unknown})
        assert response.status_code == 404

    async def test_router_absent_when_disabled(self) -> None:
        settings = Settings(
            _env_file=None,
            orchestrator_enabled=False,
            license_required=False,
            llm_provider=LLMProviderName.MOCK,
            embedding_provider=EmbeddingProviderName.MOCK,
        )
        app = create_app(settings)
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            response = await http_client.post(
                "/api/agents/run", json={"case_id": str(uuid.uuid4())}
            )
        assert response.status_code == 404
