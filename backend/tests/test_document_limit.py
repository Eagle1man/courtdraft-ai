"""Предел числа документов в деле (`CASE_INGEST_MAX_DOCUMENTS`).

Проверяется на обоих путях приёма: трассируемый (`CaseEvidenceIngestionService`)
и обычный `ingest_document` из маршрута загрузки. 501-й документ не должен
ни читаться, ни индексироваться, а клиент обязан увидеть 4xx с числами.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import AppEnv, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.models.entities import CaseDocument
from app.services.case_evidence_ingestion import CaseEvidenceIngestionService
from app.services.case_service import db
from app.services.document_limit import DocumentLimitExceededError, ensure_document_limit

LIMIT = 500


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    """Клиент с временной БД и пределом `LIMIT` документов."""
    db_file = tmp_path / "limit_test.db"

    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        case_ingest_max_documents=LIMIT,
    )

    assert await db.connect(settings), "тесту нужна рабочая БД"
    await ensure_schema()

    app = create_app(settings)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            yield test_client
    finally:
        await db.disconnect()


async def _create_case(client: AsyncClient, number: str) -> uuid.UUID:
    response = await client.post(
        "/api/cases",
        json={
            "case_number": number,
            "court_name": "Тестовый суд",
            "case_type": "civil",
            "is_synthetic": True,
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


async def _seed_documents(case_id: uuid.UUID, count: int) -> None:
    """Разложить документы в БД напрямую: 500 загрузок через API — минуты."""
    async with db.factory() as session:
        session.add_all(
            [
                CaseDocument(
                    case_id=case_id,
                    filename=f"seed-{index:04d}.txt",
                    document_type="OTHER",
                    mime_type="text/plain",
                    page_count=0,
                    text="",
                    sha256=hashlib.sha256(f"{case_id}:{index}".encode()).hexdigest(),
                )
                for index in range(count)
            ]
        )
        await session.commit()


def test_boundary_is_about_the_next_document() -> None:
    ensure_document_limit(LIMIT - 1, LIMIT)  # 500-й документ проходит
    with pytest.raises(DocumentLimitExceededError, match="501"):
        ensure_document_limit(LIMIT, LIMIT)  # 501-й отклонён


def test_zero_limit_disables_the_cap() -> None:
    ensure_document_limit(10_000, 0)


async def test_upload_filling_the_case_is_accepted(client: AsyncClient) -> None:
    case_id = await _create_case(client, "LIMIT-OK")
    await _seed_documents(case_id, LIMIT - 1)

    response = await client.post(
        f"/api/cases/{case_id}/documents/upload",
        files={"file": ("ok.txt", "Текст материала.".encode(), "text/plain")},
    )

    assert response.status_code == 201, response.text


async def test_upload_over_the_limit_is_refused(client: AsyncClient) -> None:
    case_id = await _create_case(client, "LIMIT-FULL")
    await _seed_documents(case_id, LIMIT)

    response = await client.post(
        f"/api/cases/{case_id}/documents/upload",
        files={"file": ("extra.txt", "Лишний материал.".encode(), "text/plain")},
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "500" in detail and "501" in detail
    # Молчаливого усечения нет: в деле ровно прежние 500 документов.
    documents = await client.get(f"/api/cases/{case_id}/documents")
    assert len(documents.json()) == LIMIT


async def test_evidence_ingestion_stops_at_limit(client: AsyncClient) -> None:
    case_id = await _create_case(client, "LIMIT-TRACED")
    settings = Settings(case_ingest_max_documents=2)

    async with db.factory() as session:
        service = CaseEvidenceIngestionService(session, settings)
        await service.register_upload(case_id=case_id, filename="a.txt", data=b"a")
        await service.register_upload(case_id=case_id, filename="b.txt", data=b"b")
        with pytest.raises(DocumentLimitExceededError, match="3-й"):
            await service.register_upload(case_id=case_id, filename="c.txt", data=b"c")
