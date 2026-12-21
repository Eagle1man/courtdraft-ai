"""API-контракт чтения проекта по draft_id.

Покрывает новые маршруты:
- GET /api/drafts/{draft_id}
- GET /api/drafts/{draft_id}/verification

Маршруты читают уже сохранённые данные и не запускают генерацию/проверку.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import AppEnv, EmbeddingProviderName, LLMProviderName, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db

_REAL_LAWS_DIR = Path(__file__).resolve().parent.parent / "data" / "laws"


@pytest_asyncio.fixture
async def api_client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    """Локальный FastAPI-клиент с изолированной SQLite-БД."""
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

    assert await db.connect(settings), "Не удалось подключить БД"
    await ensure_schema()

    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        await db.disconnect()


async def _make_case(client: AsyncClient) -> str:
    case = (
        await client.post(
            "/api/cases",
            json={
                "case_number": f"DRAFT-GET-{uuid.uuid4().hex[:6]}",
                "court_name": "Тестовый районный суд",
                "case_type": "civil",
                "category": "Защита прав потребителей",
                "is_synthetic": True,
            },
        )
    ).json()
    return str(case["id"])


async def _create_draft(client: AsyncClient) -> tuple[str, str]:
    """Создаёт дело с документами и генерирует проект. Возвращает (case_id, draft_id)."""
    case_id = await _make_case(client)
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
        created = await client.post(
            f"/api/cases/{case_id}/documents",
            json={"filename": filename, "document_type": doc_type, "text": text},
        )
        assert created.status_code == 201, created.text

    generated = await client.post(
        f"/api/cases/{case_id}/draft?wait=true",
        json={"actor": "judge"},
    )
    assert generated.status_code == 202, generated.text
    body = generated.json()
    return case_id, str(body["id"])


class TestGetDraftById:
    async def test_returns_draft_with_sections_and_version(
        self, api_client: AsyncClient
    ) -> None:
        case_id, draft_id = await _create_draft(api_client)

        response = await api_client.get(f"/api/drafts/{draft_id}")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == draft_id
        assert body["case_id"] == case_id
        assert body["status"]
        assert body["current_version"] >= 1
        assert isinstance(body["sections"], list)
        assert len(body["sections"]) >= 1
        # У секций есть ключ/имя/текст и citations (провенанс хранится как есть).
        first = body["sections"][0]
        assert "key" in first
        assert "name" in first
        assert "text" in first
        assert isinstance(first["citations"], list)
        assert body["is_draft"] is True
        assert body["disclaimer"]
        assert body["created_at"]
        assert body["updated_at"]

    async def test_matches_case_draft_payload(self, api_client: AsyncClient) -> None:
        case_id, draft_id = await _create_draft(api_client)

        by_id = (await api_client.get(f"/api/drafts/{draft_id}")).json()
        by_case = (await api_client.get(f"/api/cases/{case_id}/draft")).json()

        # Тот же проект и та же текущая версия/текст.
        assert by_id["id"] == by_case["id"] == draft_id
        assert by_id["case_id"] == by_case["case_id"] == case_id
        assert by_id["current_version"] == by_case["current_version"]
        assert by_id["text"] == by_case["text"]
        assert by_id["status"] == by_case["status"]

    async def test_unknown_draft_returns_404(self, api_client: AsyncClient) -> None:
        missing = uuid.uuid4()
        response = await api_client.get(f"/api/drafts/{missing}")

        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Проект не найден"


class TestGetDraftVerification:
    async def test_unknown_draft_returns_404(self, api_client: AsyncClient) -> None:
        missing = uuid.uuid4()
        response = await api_client.get(f"/api/drafts/{missing}/verification")

        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Проект не найден"

    async def test_returns_404_when_verification_not_run(
        self, api_client: AsyncClient
    ) -> None:
        # Черновик создаётся напрямую в БД без записи Verification.
        from app.db.repositories import DraftRepository
        from app.services.case_service import session_scope

        case_id = await _make_case(api_client)
        async with session_scope(db.factory) as session:
            repo = DraftRepository(session)
            draft = await repo.create(
                uuid.UUID(case_id),
                template_name="civil_judgment",
                document_kind="judgment",
                status="DRAFT",
            )
            await repo.add_version(
                draft.id,
                text="Текст проекта без проверки.",
                author="system",
                citations=[],
            )
            fresh_draft_id = draft.id

        response = await api_client.get(f"/api/drafts/{fresh_draft_id}/verification")

        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Проверка для этого проекта ещё не выполнялась"

    async def test_returns_verification_after_reverify(
        self, api_client: AsyncClient
    ) -> None:
        _case_id, draft_id = await _create_draft(api_client)

        reverified = await api_client.post(f"/api/drafts/{draft_id}/reverify")
        assert reverified.status_code == 200, reverified.text
        reverified_body = reverified.json()

        response = await api_client.get(f"/api/drafts/{draft_id}/verification")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == reverified_body["status"]
        assert body["claims_checked"] == reverified_body["claims_checked"]
        assert body["unsupported_claims"] == reverified_body["unsupported_claims"]
        assert body["sections_checked"] == reverified_body["sections_checked"]
        assert isinstance(body["issues"], list)
        assert isinstance(body["blocking"], list)
        assert "is_stale" in body
        assert "document_status" in body
        assert "p0_count" in body
