"""Сквозной E2E-тест (MOCK): загрузка -> генерация -> верификация -> экспорт.

Проверяет гейт экспорта DOCX на реальном pipeline без сети/модели:
- draft-экспорт разрешён всегда;
- final-экспорт блокируется с code=final_export_blocked и непустыми reasons,
  когда вердикт REVIEW_REQUIRED / есть неподтверждённые утверждения /
  есть блокирующие пробелы / проект не принят человеком;
- после ACCEPTED и чистой проверки (PASS, без блокеров) final разрешён.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import AppEnv, EmbeddingProviderName, LLMProviderName, Settings, get_settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.models.entities import Draft, DraftGapAnswer, DraftStatus, Verification
from app.services.case_service import db

# Минимальный набор документов, достаточный для build_pack/generate в MOCK.
_DOCUMENTS: list[tuple[str, str, str]] = [
    (
        "01-claim.txt",
        "CLAIM",
        "Истец просит взыскать с ответчика задолженность 150000 руб. "
        "по договору займа от 15.01.2024. Дата подачи иска: 01.03.2024.",
    ),
    (
        "02-contract.txt",
        "CONTRACT",
        "Договор займа N 1 от 15.01.2024. Заёмщик обязался вернуть "
        "150000 руб. до 15.02.2024. Денежные средства переданы по расписке.",
    ),
    (
        "03-receipt.txt",
        "RECEIPT",
        "Расписка от 15.01.2024 о получении 150000 руб. от займодавца.",
    ),
]


@pytest_asyncio.fixture
async def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    """Локальный HTTP-клиент с изолированной SQLite и mock-провайдерами."""
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "mock")
    monkeypatch.setenv("OLLAMA_ENABLED", "false")
    monkeypatch.setenv("ALLOW_HTTP_HOSTS", "localhost,127.0.0.1,::1,testserver")
    monkeypatch.setenv("ALLOW_LOCALHOST_LLM", "true")
    monkeypatch.setenv("ALLOW_PRIVATE_CA_ROOT", "true")
    monkeypatch.setenv("LICENSE_REQUIRED", "false")
    monkeypatch.setenv("MULTI_AGENT_ENABLED", "false")
    monkeypatch.setenv("GRAPHRAG_ENABLED", "false")
    get_settings.cache_clear()

    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'e2e_export.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        demo_dir=tmp_path / "demo",
        debug=False,
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
        ollama_enabled=False,
    )

    assert await db.connect(settings), "Тестовая БД должна подключиться"
    await ensure_schema()

    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client
    finally:
        await db.disconnect()
        get_settings.cache_clear()


async def _make_case_with_documents(client: AsyncClient) -> str:
    case_resp = await client.post(
        "/api/cases",
        json={
            "case_number": "E2E-EXPORT-001",
            "court_name": "Арбитражный суд г. Москвы",
            "case_type": "civil",
            "category": "взыскание задолженности",
            "is_synthetic": True,
        },
    )
    assert case_resp.status_code == 201, case_resp.text
    case_id = str(case_resp.json()["id"])

    for filename, doc_type, text in _DOCUMENTS:
        upload = await client.post(
            f"/api/cases/{case_id}/documents",
            json={"filename": filename, "document_type": doc_type, "text": text},
        )
        assert upload.status_code == 201, upload.text
    return case_id


async def _generate_sync(client: AsyncClient, case_id: str) -> dict[str, Any]:
    response = await client.post(
        f"/api/cases/{case_id}/draft?wait=true",
        json={"actor": "judge"},
    )
    assert response.status_code == 202, response.text
    data: dict[str, Any] = response.json()
    return data


def _issue(
    issue_type: str,
    severity: str,
    reason: str,
    section: str = "operative",
) -> dict[str, object]:
    return {
        "type": issue_type,
        "severity": severity,
        "section": section,
        "reason": reason,
        "text": "",
    }


class TestE2EPipelineExportGate:
    async def test_full_pipeline_draft_allowed_final_gated_then_allowed(
        self,
        api_client: AsyncClient,
    ) -> None:
        # 1) Загрузка дела (case + documents).
        case_id = await _make_case_with_documents(api_client)

        # 2) Генерация черновика (MOCK) + верификация выполняется в pipeline.
        draft = await _generate_sync(api_client, case_id)
        draft_id = str(draft["id"])
        assert draft["status"] == DraftStatus.DRAFT.value
        assert draft["current_version"] >= 1
        assert draft["sections"], "черновик должен содержать секции"
        assert draft["verification"] is not None, "генерация должна сохранять вердикт"

        reread = (await api_client.get(f"/api/cases/{case_id}/draft")).json()
        assert reread["id"] == draft_id
        assert reread["verification"] is not None

        # 3) Экспорт draft разрешён (даже если есть замечания).
        draft_export = await api_client.post(
            f"/api/drafts/{draft_id}/export-docx",
            params={"mode": "draft"},
        )
        assert draft_export.status_code == 200, draft_export.text
        assert draft_export.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert draft_export.content[:2] == b"PK"

        # 4) Делаем состояние явно блокируемым для final:
        #    REVIEW_REQUIRED + HIGH issue + неподтверждённые утверждения +
        #    блокирующий gap без ответа + проект не принят человеком.
        async with db.factory() as session:
            draft_row = (
                await session.execute(select(Draft).where(Draft.id == uuid.UUID(draft_id)))
            ).scalar_one()
            verification = (
                await session.execute(
                    select(Verification)
                    .where(Verification.draft_id == draft_row.id)
                    .order_by(Verification.id.desc())
                )
            ).scalars().first()
            assert verification is not None, "у черновика должна быть запись verification"
            verification.status = "REVIEW_REQUIRED"
            verification.unsupported_claims = 2
            verification.issues = [
                _issue(
                    "LAW_NOT_FOUND",
                    "HIGH",
                    "Норма права не подтверждена источником в базе.",
                    section="motivating",
                ),
                _issue(
                    "FILING_DATE_MISSING",
                    "MEDIUM",
                    "Не указана дата подачи иска.",
                    section="introductory",
                ),
            ]
            draft_row.status = DraftStatus.VERIFIED.value
            # Убираем ответы на gaps, чтобы блокирующий gap точно остался открытым.
            existing_answers = (
                await session.execute(
                    select(DraftGapAnswer).where(DraftGapAnswer.draft_id == draft_row.id)
                )
            ).scalars().all()
            for answer in existing_answers:
                await session.delete(answer)
            await session.commit()

        blocked = await api_client.post(
            f"/api/drafts/{draft_id}/export-docx",
            params={"mode": "final"},
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.headers["content-type"].startswith("application/json")
        detail = blocked.json()["detail"]
        assert detail["code"] == "final_export_blocked"
        reasons = detail["reasons"]
        assert isinstance(reasons, list)
        assert reasons, "причины блокировки не должны быть пустыми"
        assert 1 <= len(reasons) <= 5

        joined = "\n".join(str(reason) for reason in reasons)
        assert "REVIEW_REQUIRED" in joined
        assert "HIGH" in joined
        assert "без подтверждения источником" in joined
        assert "блокирующие пробелы" in joined.lower() or "пробел" in joined.lower()
        assert "не принят человеком" in joined.lower()

        # Контроль: draft-экспорт по-прежнему разрешён при тех же проблемах.
        draft_export_still_ok = await api_client.post(
            f"/api/drafts/{draft_id}/export-docx",
            params={"mode": "draft"},
        )
        assert draft_export_still_ok.status_code == 200, draft_export_still_ok.text

        # 5) Имитация принятия человеком + чистая проверка -> final разрешён.
        accepted = await api_client.patch(
            f"/api/drafts/{draft_id}/status",
            json={"status": DraftStatus.ACCEPTED.value},
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["status"] == DraftStatus.ACCEPTED.value

        async with db.factory() as session:
            draft_row = (
                await session.execute(select(Draft).where(Draft.id == uuid.UUID(draft_id)))
            ).scalar_one()
            verification = (
                await session.execute(
                    select(Verification)
                    .where(Verification.draft_id == draft_row.id)
                    .order_by(Verification.id.desc())
                )
            ).scalars().first()
            assert verification is not None, "у черновика должна быть запись verification"
            verification.status = "PASS"
            verification.unsupported_claims = 0
            verification.issues = []
            # На всякий случай: блокирующие gaps не должны остаться после очистки issues.
            stale_answers = (
                await session.execute(
                    select(DraftGapAnswer).where(DraftGapAnswer.draft_id == draft_row.id)
                )
            ).scalars().all()
            for answer in stale_answers:
                await session.delete(answer)
            await session.commit()

        final_export = await api_client.post(
            f"/api/drafts/{draft_id}/export-docx",
            params={"mode": "final"},
        )
        assert final_export.status_code == 200, final_export.text
        assert final_export.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert final_export.content[:2] == b"PK"
        assert len(final_export.content) > 1000
