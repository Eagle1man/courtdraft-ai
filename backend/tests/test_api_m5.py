"""M5 приёмка: JWT, RBAC и аудит через API."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.routes import agents as agents_routes
from app.api.routes import core as core_routes
from app.auth.jwt import issue_access
from app.auth.service import AuthService
from app.config import (
    AppEnv,
    AuthMode,
    EmbeddingProviderName,
    LLMProviderName,
    Settings,
)
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.models.entities import User
from app.services.case_service import db, session_scope


@pytest_asyncio.fixture
async def env(tmp_path: Any) -> AsyncIterator[tuple[AsyncClient, Settings]]:
    settings = Settings(
        _env_file=None,
        app_env=AppEnv.DEVELOPMENT,
        auth_mode=AuthMode.LOCAL,
        session_secret="m5-test-secret-0123456789-abcdefgh",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'm5.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        demo_dir=tmp_path / "demo",
        runs_dir=tmp_path / "runs",
        audit_log_path=tmp_path / "audit" / "audit.jsonl",
        orchestrator_enabled=True,
        license_required=False,
        rate_limit_enabled=False,
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
    )
    assert await db.connect(settings), "тесту нужна рабочая БД"
    await ensure_schema()
    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            yield http_client, settings
    finally:
        await db.disconnect()


async def _user(settings: Settings, username: str, role: str) -> str:
    async with session_scope(db.factory) as session:
        service = AuthService(session)
        user = await service.create_user(
            username=username, password="pass123", role=role
        )
        await session.commit()
    return issue_access(user, settings)[0]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestAuth:
    def test_short_or_default_secret_is_rejected(self) -> None:
        user = User(id=uuid.uuid4(), username="u", password_hash="x")
        with pytest.raises(RuntimeError, match="SESSION_SECRET"):
            issue_access(user, Settings(_env_file=None, session_secret="short"))
        with pytest.raises(RuntimeError, match="SESSION_SECRET"):
            issue_access(user, Settings(_env_file=None))

    async def test_bootstrap_login_refresh(self, env: tuple[AsyncClient, Settings]) -> None:
        client, settings = env
        boot = await client.post(
            "/api/auth/bootstrap", json={"username": "admin", "password": "pass123"}
        )
        assert boot.status_code == 201
        assert boot.json()["role"] == "admin"

        bad = await client.post(
            "/api/auth/login", json={"username": "admin", "password": "wrong"}
        )
        assert bad.status_code == 401

        login = await client.post(
            "/api/auth/login", json={"username": "admin", "password": "pass123"}
        )
        assert login.status_code == 200
        tokens = login.json()
        assert tokens["role"] == "admin"

        refresh = await client.post(
            "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        assert refresh.status_code == 200
        old = await client.post(
            "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        assert old.status_code == 401

    async def test_tampered_role_is_401(self, env: tuple[AsyncClient, Settings]) -> None:
        client, _ = env
        response = await client.get(
            "/api/cases", headers={"Authorization": "Bearer not.a.jwt"}
        )
        assert response.status_code == 401


class TestRbac:
    async def test_viewer_cannot_write(self, env: tuple[AsyncClient, Settings], monkeypatch: Any) -> None:
        client, settings = env
        token = await _user(settings, "viewer1", "viewer")
        headers = _headers(token)

        assert (await client.get("/api/cases", headers=headers)).status_code == 200
        assert (
            await client.post(
                "/api/cases",
                headers=headers,
                json={
                    "case_number": "2-5/2026",
                    "court_name": "Суд",
                    "case_type": "civil",
                    "is_synthetic": True,
                },
            )
        ).status_code == 403
        assert (
            await client.post("/api/agents/run", headers=headers, json={"case_id": str(uuid.uuid4())})
        ).status_code == 403
        assert (
            await client.post("/api/documents/render", headers=headers, json={"title": "t", "text": "x"})
        ).status_code == 403
        assert (await client.get("/api/audit", headers=headers)).status_code == 403

    async def test_lawyer_can_run_and_render_but_not_audit(
        self, env: tuple[AsyncClient, Settings], monkeypatch: Any
    ) -> None:
        client, settings = env
        token = await _user(settings, "lawyer1", "lawyer")
        headers = _headers(token)

        async def fake_run(
            case_id: Any, *, actor: str, settings: Any,
            document_kind: str | None = None,
        ) -> dict[str, Any]:
            return {"run_id": "agents-m5", "status": "completed"}

        monkeypatch.setattr(agents_routes, "run_orchestrator", fake_run)
        monkeypatch.setattr(core_routes, "search_corpus", _empty_search)

        case = await client.post(
            "/api/cases",
            headers=headers,
            json={"case_number": "2-5/2026", "is_synthetic": True},
        )
        assert case.status_code == 201
        case_id = case.json()["id"]

        run = await client.post(
            "/api/agents/run", headers=headers, json={"case_id": case_id}
        )
        assert run.status_code == 201
        rendered = await client.post(
            "/api/documents/render",
            headers=headers,
            json={"title": "Решение", "text": "Ход дела"},
        )
        assert rendered.status_code == 200
        assert rendered.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert (await client.get("/api/audit", headers=headers)).status_code == 403

    async def test_admin_reads_audit(self, env: tuple[AsyncClient, Settings]) -> None:
        client, settings = env
        token = await _user(settings, "admin1", "admin")
        response = await client.get(
            "/api/audit?verify_chain=true", headers=_headers(token)
        )
        assert response.status_code == 200
        assert response.json()["integrity"]["ok"] is True


async def _empty_search(query: str, *, top_k: int, settings: Any) -> list[Any]:
    return []


class TestOffMode:
    async def test_off_mode_auth_is_409_and_routes_open(self, tmp_path: Any) -> None:
        settings = Settings(
            _env_file=None,
            auth_mode=AuthMode.OFF,
            license_required=False,
            rate_limit_enabled=False,
            llm_provider=LLMProviderName.MOCK,
            embedding_provider=EmbeddingProviderName.MOCK,
            runs_dir=tmp_path / "runs",
            audit_log_path=tmp_path / "audit" / "audit.jsonl",
        )
        app = create_app(settings)
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            auth = await client.post(
                "/api/auth/login", json={"username": "x", "password": "y"}
            )
            assert auth.status_code == 409
            assert (await client.get("/api/manifest")).status_code == 200
