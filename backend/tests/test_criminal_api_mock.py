"""Сквозной MOCK-тест уголовного контура через API.

Проверяет создание уголовного дела, анализ /api/criminal, отказы и отсутствие
утечки ПДн в ответах/логах. Реальные модели/сеть/ВМ не используются.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.config import AppEnv, EmbeddingProviderName, LLMProviderName, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db

# Явный PII-маркер: его не должно быть ни в ответах API, ни в логах.
PII_NAME = "Сидоров Пантелеймон Иннокентьевич"
PII_ADDRESS = "г. Томск, ул. Лесная, д. 15"
PII_PHONE = "+7 (999) 123-45-67"

CRIMINAL_TEXT = f"""
ПРОТОКОЛ задержания
Дата: 10.01.2026 14:30
Задержан: {PII_NAME}, проживающий по адресу: {PII_ADDRESS}, тел. {PII_PHONE}.
Основание: подозрение в совершении преступления, предусмотренного ст. 158 УК РФ.
Задержание произведено 10.01.2026 в 14:30. Уведомление защитника направлено.
Права разъяснены. Понятые присутствовали.
""".strip()

RAPORT_TEXT = """
РАПОРТ об обнаружении признаков преступления
Дата: 10.01.2026 12:00
Сообщается, что 10.01.2026 в 11:45 обнаружены признаки преступления.
Обстоятельства подлежат проверке в порядке ст. 144 УПК РФ.
""".strip()


def _settings(tmp_path: Path, *, criminal_enabled: bool) -> Settings:
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'criminal_api.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "storage" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
        ollama_enabled=False,
        criminal_enabled=criminal_enabled,
        criminal_vault_secret=SecretStr("test-vault-secret-32-chars-minimum!!"),
        hitl_enabled=True,
    )


async def _make_client(tmp_path: Path, *, criminal_enabled: bool) -> tuple[Any, AsyncClient]:
    settings = _settings(tmp_path, criminal_enabled=criminal_enabled)
    settings.ensure_dirs()
    connected = await db.connect(settings)
    assert connected
    await ensure_schema()
    app = create_app(settings)
    transport = ASGITransport(app=app)
    cm = app.router.lifespan_context(app)
    await cm.__aenter__()
    client = AsyncClient(transport=transport, base_url="http://testserver")
    return cm, client


async def _teardown(cm: Any, client: AsyncClient) -> None:
    await client.aclose()
    await cm.__aexit__(None, None, None)
    await db.disconnect()


@pytest_asyncio.fixture
async def client_disabled(tmp_path: Path) -> Any:
    cm, client = await _make_client(tmp_path, criminal_enabled=False)
    try:
        yield client
    finally:
        await _teardown(cm, client)


@pytest_asyncio.fixture
async def client_enabled(tmp_path: Path) -> Any:
    cm, client = await _make_client(tmp_path, criminal_enabled=True)
    try:
        yield client
    finally:
        await _teardown(cm, client)


async def _create_case(client: AsyncClient, *, case_type: str, number: str = "CR-001") -> str:
    resp = await client.post(
        "/api/cases",
        json={
            "case_number": number,
            "court_name": "Районный суд",
            "case_type": case_type,
            "category": "уголовное",
            "student_code": "S01",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return str(body["id"])


async def _register_doc(client: AsyncClient, case_id: str, filename: str, text: str) -> str:
    resp = await client.post(
        f"/api/cases/{case_id}/documents",
        json={
            "filename": filename,
            "document_type": "other",
            "mime_type": "text/plain",
            "page_count": 1,
            "text": text,
        },
    )
    assert resp.status_code in {200, 201}, resp.text
    return str(resp.json()["id"])


async def test_create_criminal_case(client_disabled: AsyncClient) -> None:
    case_id = await _create_case(client_disabled, case_type="criminal")
    resp = await client_disabled.get(f"/api/cases/{case_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_type"] == "criminal"
    assert body["case_number"] == "CR-001"


async def test_analyze_disabled_returns_404_not_500(client_disabled: AsyncClient) -> None:
    case_id = await _create_case(client_disabled, case_type="criminal")
    resp = await client_disabled.post(f"/api/criminal/cases/{case_id}/analyze")
    assert resp.status_code == 404
    detail = resp.json().get("detail", "")
    assert "выключ" in detail.lower()
    assert resp.status_code < 500


async def test_analyze_disabled_unknown_case_still_404(client_disabled: AsyncClient) -> None:
    resp = await client_disabled.post(
        "/api/criminal/cases/00000000-0000-0000-0000-000000000001/analyze"
    )
    assert resp.status_code == 404
    assert resp.status_code < 500


async def test_analyze_non_criminal_case_returns_409(client_enabled: AsyncClient) -> None:
    case_id = await _create_case(client_enabled, case_type="civil", number="CV-001")
    await _register_doc(client_enabled, case_id, "isk.txt", "Исковое заявление. Дата: 01.02.2026")
    resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp.status_code == 409
    detail = resp.json().get("detail", "")
    assert "criminal" in detail.lower() or "уголов" in detail.lower()


async def test_analyze_empty_texts_returns_409(client_enabled: AsyncClient) -> None:
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-EMPTY")
    # Документ есть, но текста нет.
    await _register_doc(client_enabled, case_id, "empty.txt", "   ")
    resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    # По фактическому коду: 409 "В деле нет извлечённых текстов".
    assert resp.status_code == 409
    detail = resp.json().get("detail", "")
    assert "текст" in detail.lower() or "извлеч" in detail.lower()


async def test_analyze_no_documents_returns_409(client_enabled: AsyncClient) -> None:
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-NODOC")
    resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp.status_code == 409


async def test_analyze_enabled_valid_texts_returns_200(client_enabled: AsyncClient) -> None:
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-OK")
    await _register_doc(client_enabled, case_id, "protocol.txt", CRIMINAL_TEXT)
    await _register_doc(client_enabled, case_id, "raport.txt", RAPORT_TEXT)

    resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["case_id"] == case_id
    assert isinstance(body["blocked"], bool)
    assert isinstance(body["steps"], list)
    assert isinstance(body["findings"], list)
    assert isinstance(body["gaps"], list)
    assert isinstance(body["timeline"], list)
    assert isinstance(body["cloud_claims"], list)
    assert body["cloud_used"] is False
    assert "disclaimer" in body
    assert "не" in body["disclaimer"].lower()


def _collect_strings(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        for v in value.values():
            out.extend(_collect_strings(v))
    elif isinstance(value, list):
        for item in value:
            out.extend(_collect_strings(item))
    elif isinstance(value, str):
        out.append(value)
    return out


async def test_analyze_does_not_declare_guilt(client_enabled: AsyncClient) -> None:
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-GUILT")
    await _register_doc(client_enabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # Проверяем формулировки вывода (не исходный текст документов, его в ответе нет).
    # Запрещаем утверждения о виновности как вывод системы.
    forbidden = ["виновен", "виновна", "признать виновным", "доказана виновность"]
    haystack = " ".join(_collect_strings(body)).lower()
    for marker in forbidden:
        assert marker not in haystack, marker


async def test_analyze_contains_review_markers(client_enabled: AsyncClient) -> None:
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-MARK")
    await _register_doc(client_enabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # В фактическом коде findings содержат verification (QUOTE_MATCHED/REQUIRES_REVIEW/...).
    assert body["findings"], "ожидались findings от эвристик"
    verifications = [f.get("verification") for f in body["findings"]]
    assert any(v for v in verifications)
    # Должен быть хотя бы один маркер проверки/ограничения.
    allowed = {"QUOTE_MATCHED", "REQUIRES_REVIEW", "MASKING_GUARD"}
    assert any(v in allowed or "REVIEW" in str(v).upper() or "MATCH" in str(v).upper() for v in verifications)


async def test_analyze_repeatable_no_500(client_enabled: AsyncClient) -> None:
    """Повторный анализ не падает и возвращает согласованный результат.

    Фактическое поведение: анализ выполняется заново (не версионируется как draft),
    поэтому фиксируем отсутствие 500 и одинаковую структуру/набор шагов.
    """
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-REPEAT")
    await _register_doc(client_enabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    resp1 = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    resp2 = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp1.status_code == 200, resp1.text
    assert resp2.status_code == 200, resp2.text

    b1 = resp1.json()
    b2 = resp2.json()
    assert b1["case_id"] == b2["case_id"] == case_id
    assert b1["steps"] == b2["steps"]
    assert b1["blocked"] == b2["blocked"]
    assert len(b1["findings"]) == len(b2["findings"])


async def test_analyze_response_has_no_raw_pii(
    client_enabled: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-PII")
    await _register_doc(client_enabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    with caplog.at_level(logging.INFO):
        resp = await client_enabled.post(f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"})
    assert resp.status_code == 200, resp.text

    raw = resp.text
    assert PII_NAME not in raw
    # Фамилия отдельно тоже не должна утекать.
    assert "Сидоров" not in raw
    assert PII_ADDRESS not in raw
    assert PII_PHONE not in raw

    # В логах не должно быть сырого ФИО.
    for record in caplog.records:
        message = record.getMessage()
        assert PII_NAME not in message
        assert "Сидоров" not in message
        assert PII_PHONE not in message


async def test_analyze_not_found_case_returns_404(client_enabled: AsyncClient) -> None:
    resp = await client_enabled.post(
        "/api/criminal/cases/00000000-0000-0000-0000-000000000099/analyze"
    )
    assert resp.status_code == 404


async def test_criminal_draft_direct_endpoint_refused_not_500(
    client_disabled: AsyncClient,
) -> None:
    """Прямая генерация драфта по уголовному делу отклоняется (нет шаблона приговора)."""
    case_id = await _create_case(client_disabled, case_type="criminal", number="CR-DRAFT")
    await _register_doc(client_disabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    resp = await client_disabled.post(f"/api/cases/{case_id}/draft", json={})
    # Фактический контракт: 422 DraftTemplateUnsupportedError.
    assert resp.status_code == 422, resp.text
    detail = resp.json().get("detail", "")
    assert detail
    assert resp.status_code < 500


async def test_criminal_draft_via_hitl_contour_off_documented_refusal_not_500(
    client_disabled: AsyncClient,
) -> None:
    """Уголовный draft через HITL при выключенном контуре: отказ без 500.

    Фактическое поведение: HITL стартует (пауза перед генерацией), но на approve
    DraftService.generate поднимает DraftTemplateUnsupportedError (уголовному делу
    нет шаблона акта). Граф HITL ловит исключение и возвращает stage=failed с
    документированным кодом ошибки, без утечки текста исключения и без 500.
    """
    case_id = await _create_case(client_disabled, case_type="criminal", number="CR-HITL")
    await _register_doc(client_disabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    start = await client_disabled.post(
        "/api/hitl/runs",
        json={"case_id": case_id, "actor": "судья"},
    )
    assert start.status_code == 201, start.text
    run = start.json()
    run_id = run["run_id"]
    assert run["stage"] == "awaiting_approval"

    approve = await client_disabled.post(
        f"/api/hitl/runs/{run_id}/approve",
        json={"actor": "судья"},
    )
    # Не 500 — отказ зафиксирован в состоянии прогона.
    assert approve.status_code == 200, approve.text
    body = approve.json()
    assert body["stage"] == "failed"
    assert body["result"] is None
    # Документированный отказ: тип ошибки назван, текст дела не утёк.
    assert body["error"] == "generation_failed:DraftTemplateUnsupportedError"
    assert PII_NAME not in approve.text
    assert "Сидоров" not in approve.text


async def test_criminal_draft_via_hitl_enabled_also_refused_not_500(
    client_enabled: AsyncClient,
) -> None:
    """Даже при включённом criminal-контуре генерация судебного акта по уголовному
    делу не поддерживается (контур /api/criminal — аналитика, не приговор)."""
    case_id = await _create_case(client_enabled, case_type="criminal", number="CR-HITL2")
    await _register_doc(client_enabled, case_id, "protocol.txt", CRIMINAL_TEXT)

    start = await client_enabled.post(
        "/api/hitl/runs",
        json={"case_id": case_id, "actor": "судья"},
    )
    assert start.status_code == 201, start.text
    run_id = start.json()["run_id"]

    approve = await client_enabled.post(
        f"/api/hitl/runs/{run_id}/approve",
        json={"actor": "судья"},
    )
    assert approve.status_code == 200, approve.text
    body = approve.json()
    assert body["stage"] == "failed"
    assert body["error"] == "generation_failed:DraftTemplateUnsupportedError"
