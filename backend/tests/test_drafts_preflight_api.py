"""HTTP-контракт ошибки DRAFT_PREFLIGHT для endpoint генерации проекта.

Фокус: блокировка preflight должна доходить до клиента как 422 с причиной,
а не маскироваться под 500. Продовый код не меняется.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.agents.evidence_pack import DraftTemplateUnsupportedError
from app.answer_contract.draft_preflight import (
    DraftDecision,
    DraftGenerationBlocked,
    DraftPreflightReport,
)
from app.config import AppEnv, EmbeddingProviderName, LLMProviderName, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db
from app.services.draft_service import DraftService

_REAL_LAWS_DIR = Path(__file__).resolve().parent.parent / "data" / "laws"


@pytest_asyncio.fixture
async def api_client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    """Изолированный FastAPI-клиент (как в test_drafts.py)."""
    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'api.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=_REAL_LAWS_DIR,
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
    )

    assert await db.connect(settings), "БД должна подниматься"
    await ensure_schema()

    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        await db.disconnect()


def _blocked_report(case_id: str) -> DraftPreflightReport:
    return DraftPreflightReport(
        case_id=case_id,
        decision=DraftDecision.BLOCKED,
        hard_blockers=["Нет подтверждённой суммы иска"],
        section_blockers=["operative"],
        blocked_sections=["operative"],
        requirements=["Указать сумму иска в документах"],
        warnings=["Проверить реквизиты сторон"],
    )


async def _make_case(client: AsyncClient, *, case_type: str = "civil") -> str:
    case = (
        await client.post(
            "/api/cases",
            json={
                "case_number": f"PREFLIGHT-{uuid.uuid4().hex[:6]}",
                "court_name": "Тестовый районный суд",
                "case_type": case_type,
                "category": "Защита прав потребителей",
                "is_synthetic": True,
            },
        )
    ).json()
    return str(case["id"])


def _assert_preflight_detail(detail: Any) -> None:
    assert isinstance(detail, dict)
    assert detail["message"]
    assert "DRAFT_PREFLIGHT BLOCKED" in detail["message"]
    assert detail["hard_blockers"] == ["Нет подтверждённой суммы иска"]
    assert detail["blocked_sections"] == ["operative"]
    assert detail["requirements"] == ["Указать сумму иска в документах"]


class TestDraftPreflightApi:
    async def test_sync_generation_blocked_returns_422_with_reason(
        self, api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _make_case(api_client)

        async def _blocked(self: DraftService, *_args: Any, **_kwargs: Any) -> Any:
            raise DraftGenerationBlocked(_blocked_report(case_id))

        monkeypatch.setattr(DraftService, "generate", _blocked)

        response = await api_client.post(
            f"/api/cases/{case_id}/draft?wait=true",
            json={"actor": "judge"},
        )

        assert response.status_code == 422, response.text
        _assert_preflight_detail(response.json()["detail"])

    async def test_blocked_is_not_masked_as_500(
        self, api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _make_case(api_client)

        async def _blocked(self: DraftService, *_args: Any, **_kwargs: Any) -> Any:
            raise DraftGenerationBlocked(_blocked_report(case_id))

        monkeypatch.setattr(DraftService, "generate", _blocked)

        response = await api_client.post(
            f"/api/cases/{case_id}/draft?wait=true",
            json={"actor": "judge"},
        )

        assert response.status_code != 500
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["hard_blockers"]
        assert "Нет подтверждённой суммы иска" in detail["hard_blockers"][0]

    async def test_template_unsupported_keeps_422_string_detail(
        self, api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _make_case(api_client)

        async def _unsupported(self: DraftService, *_args: Any, **_kwargs: Any) -> Any:
            raise DraftTemplateUnsupportedError(
                "Шаблон не поддерживается для данного дела"
            )

        monkeypatch.setattr(DraftService, "generate", _unsupported)

        response = await api_client.post(
            f"/api/cases/{case_id}/draft?wait=true",
            json={"actor": "judge"},
        )

        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        # Прежняя структура: строка, а не объект preflight.
        assert isinstance(detail, str)
        assert "Шаблон не поддерживается" in detail

    async def test_successful_sync_generation_returns_202(
        self, api_client: AsyncClient
    ) -> None:
        # Реальный успешный путь с mock-провайдерами (настроены в api_client).
        case_id = await _make_case(api_client)
        docs = [
            (
                "01_claim.txt",
                "CLAIM",
                "Исковое заявление о взыскании задолженности 150000 руб. "
                "По договору поставки ответчик обязан оплатить товар.",
            ),
            (
                "04_receipt.txt",
                "RECEIPT",
                "Платёжное поручение. Сумма платежа: 120 000,00 руб.",
            ),
        ]
        for filename, doc_type, text in docs:
            created = await api_client.post(
                f"/api/cases/{case_id}/documents",
                json={"filename": filename, "document_type": doc_type, "text": text},
            )
            assert created.status_code == 201, created.text

        response = await api_client.post(
            f"/api/cases/{case_id}/draft?wait=true",
            json={"actor": "judge"},
        )

        # Фактический контракт маршрута: status_code=202 даже при wait=true.
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["case_id"] == case_id
        assert body["status"] == "DRAFT"
        assert body["is_draft"] is True

    async def test_repeated_blocked_request_is_stable(
        self, api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = await _make_case(api_client)

        async def _blocked(self: DraftService, *_args: Any, **_kwargs: Any) -> Any:
            raise DraftGenerationBlocked(_blocked_report(case_id))

        monkeypatch.setattr(DraftService, "generate", _blocked)

        first = await api_client.post(
            f"/api/cases/{case_id}/draft?wait=true",
            json={"actor": "judge"},
        )
        second = await api_client.post(
            f"/api/cases/{case_id}/draft?wait=true",
            json={"actor": "judge"},
        )

        assert first.status_code == 422, first.text
        assert second.status_code == 422, second.text
        _assert_preflight_detail(first.json()["detail"])
        _assert_preflight_detail(second.json()["detail"])
