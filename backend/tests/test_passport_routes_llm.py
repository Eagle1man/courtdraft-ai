"""Маршрутные тесты passport-ai: LLM нужен только там, где заявлено."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import AppEnv, LLMProviderName, Settings, get_settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "passport_routes_llm.db"
    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        license_required=False,
        llm_provider=LLMProviderName.MOCK,
        ollama_enabled=False,
    )

    assert await db.connect(settings), "db connect failed"
    await ensure_schema()

    app = create_app(settings)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            yield test_client
    finally:
        await db.disconnect()


async def _create_case(client: AsyncClient) -> str:
    response = await client.post(
        "/api/cases",
        json={
            "case_number": "A-LLM/2026",
            "court_name": "Арбитражный суд",
            "case_type": "arbitration",
            "category": "взыскание",
            "is_synthetic": True,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _add_text_document(
    client: AsyncClient,
    case_id: str,
    *,
    name: str = "claim.txt",
    text: str = (
        "Истец: Иванов И.И.\n"
        "Ответчик: Петров П.П.\n"
        "Договор № 1\n"
        "Сумма договора: 1000 руб.\n"
        "Оплачено: 300 руб.\n"
        "Остаток задолженности: 700 руб.\n"
    ),
) -> str:
    response = await client.post(
        f"/api/cases/{case_id}/documents",
        json={"filename": name, "document_type": "claim", "text": text},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("PASSPORT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("ALLOW_CLOUD_LLM", "false")


class TestPassportAiRoutesNoLlmRequired:
    async def test_status_returns_default_without_llm(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")

        response = await client.get(f"/api/cases/{case_id}/passport-ai/status")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["stage"] == "new"
        assert body["fields_total"] == 0
        assert body["can_confirm"] is False
        get_settings.cache_clear()

    async def test_analysis_returns_empty_without_llm(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "host")

        response = await client.get(f"/api/cases/{case_id}/passport-ai/analysis")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["documents"] == []
        assert body["facts"] == []
        assert body["conflicts"] == []
        assert body["fields"] == []
        assert body["validation"] == []
        get_settings.cache_clear()

    async def test_confirm_without_analysis_returns_business_conflict_not_503(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")

        response = await client.post(f"/api/cases/{case_id}/passport-ai/confirm")

        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert "LLM" not in str(detail)
        get_settings.cache_clear()

    async def test_update_field_without_analysis_returns_422_not_503(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")

        response = await client.patch(
            f"/api/cases/{case_id}/passport-ai/fields/debt_amount",
            json={"value": "100", "action": "edited"},
        )

        assert response.status_code == 422, response.text
        assert "неизвестная роль" in response.json()["detail"].lower()
        get_settings.cache_clear()


class TestPassportAiRoutesLlmUnavailable:
    async def test_analyze_auto_without_provider_returns_503(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        await _add_text_document(client, case_id)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")

        response = await client.post(f"/api/cases/{case_id}/passport-ai/analyze")

        assert response.status_code == 503, response.text
        detail = str(response.json()["detail"])
        assert "LLM" in detail
        assert "PASSPORT_LLM_MODE=mock" in detail
        get_settings.cache_clear()

    async def test_analyze_host_without_provider_returns_503(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        await _add_text_document(client, case_id)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "host")

        response = await client.post(f"/api/cases/{case_id}/passport-ai/analyze")

        assert response.status_code == 503, response.text
        detail = str(response.json()["detail"])
        assert "LLM" in detail
        assert "PASSPORT_LLM_MODE=mock" in detail
        get_settings.cache_clear()

    async def test_reprocess_auto_without_provider_returns_503(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        document_id = await _add_text_document(client, case_id)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")

        response = await client.post(
            f"/api/cases/{case_id}/passport-ai/documents/{document_id}/reprocess"
        )

        assert response.status_code == 503, response.text
        detail = str(response.json()["detail"])
        assert "LLM" in detail
        assert "PASSPORT_LLM_MODE=mock" in detail
        get_settings.cache_clear()

    async def test_reprocess_host_without_provider_returns_503(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        document_id = await _add_text_document(client, case_id)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "host")

        response = await client.post(
            f"/api/cases/{case_id}/passport-ai/documents/{document_id}/reprocess"
        )

        assert response.status_code == 503, response.text
        detail = str(response.json()["detail"])
        assert "LLM" in detail
        assert "PASSPORT_LLM_MODE=mock" in detail
        get_settings.cache_clear()

    async def test_analyze_does_not_return_fake_success_when_llm_unavailable(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        await _add_text_document(client, case_id)
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")

        response = await client.post(f"/api/cases/{case_id}/passport-ai/analyze")

        assert response.status_code != 202
        assert response.status_code == 503
        assert response.json().get("ok") is not True
        get_settings.cache_clear()


class TestPassportAiRoutesMockMode:
    async def test_analyze_mock_mode_returns_accepted(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        await _add_text_document(client, case_id)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "mock")

        response = await client.post(f"/api/cases/{case_id}/passport-ai/analyze")

        assert response.status_code == 202, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["case_id"] == case_id
        assert body["documents"] == 1

    async def test_reprocess_mock_mode_returns_accepted(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _create_case(client)
        document_id = await _add_text_document(client, case_id)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "mock")

        response = await client.post(
            f"/api/cases/{case_id}/passport-ai/documents/{document_id}/reprocess"
        )

        assert response.status_code == 202, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["document_id"] == document_id

    async def test_analyze_mock_mode_produces_analysis(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Mock-режим должен реально отрабатывать пайплайн, а не выдавать 503."""
        case_id = await _create_case(client)
        await _add_text_document(client, case_id)
        monkeypatch.setenv("PASSPORT_LLM_MODE", "mock")

        response = await client.post(f"/api/cases/{case_id}/passport-ai/analyze")
        assert response.status_code == 202, response.text

        status = await client.get(f"/api/cases/{case_id}/passport-ai/status")
        assert status.status_code == 200, status.text
        status_body = status.json()
        # Пайплайн отработал (фоновой задачей) и дошёл до validated.
        assert status_body["stage"] in {"validated", "confirmed"}
        assert status_body["fields_total"] > 0

        analysis = await client.get(f"/api/cases/{case_id}/passport-ai/analysis")
        assert analysis.status_code == 200, analysis.text
        analysis_body = analysis.json()
        assert len(analysis_body["documents"]) == 1
        assert isinstance(analysis_body["fields"], list)
        assert len(analysis_body["fields"]) > 0


def test_no_fakellm_symbol_in_passport_ai_sources() -> None:
    """Регрессия: тихой FakeLLM-подмены в passport-ai быть не должно."""
    root = Path(__file__).resolve().parents[1] / "app"
    targets = [
        root / "passport_ai" / "llmclient.py",
        root / "api" / "routes" / "passport.py",
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        assert "FakeLLM" not in text, f"FakeLLM найден в {path}"

    # Проверяем и весь пакет passport_ai, чтобы символ не всплыл в другом модуле.
    passport_ai_dir = root / "passport_ai"
    for path in passport_ai_dir.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "FakeLLM" not in text, f"FakeLLM найден в {path}"
