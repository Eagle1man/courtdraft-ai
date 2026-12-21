"""Тесты shadow-анализа Event Registry в DraftService (Phase 3 runtime, best-effort)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.agents.draft_agent import DraftResult, SectionDraft
from app.config import get_settings
from app.db.session import create_all, create_engine_and_session, drop_all
from app.models.entities import Case
from app.services.draft_service import DraftService


@pytest.fixture(autouse=True)
def _isolate_generation_flags(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("MULTI_AGENT_ENABLED", "false")
    monkeypatch.setenv("GRAPHRAG_ENABLED", "false")
    monkeypatch.delenv("EVENT_REGISTRY_ENABLED", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    from app.config import Settings

    db_file = tmp_path / "drafts_test.db"
    url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    manager = create_engine_and_session(Settings(database_url=url))
    eng, _factory = await manager.__aenter__()
    await create_all(eng)
    try:
        yield eng
    finally:
        await drop_all(eng)
        await manager.__aexit__(None, None, None)


@pytest_asyncio.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as sess:
        yield sess
        await sess.rollback()


@pytest_asyncio.fixture
async def case_factory(session: AsyncSession):  # noqa: ANN201
    from app.db.repositories import CaseRepository

    async def _make(number: str) -> Case:
        created = await CaseRepository(session).create(
            case_number=number,
            court_name="Тестовый суд",
            case_type="civil",
            category="Гражданское дело",
            is_synthetic=True,
        )
        await session.flush()
        return created

    return _make


def _fake_generate(case_id: uuid.UUID):  # noqa: ANN202
    async def _generate(pack, template, *, provider=None, settings=None, **kwargs):  # noqa: ANN001, ANN202
        return DraftResult(
            case_number=pack.case_number or str(case_id),
            provider="test",
            model="test-model",
            total_latency_ms=42,
            sections=[
                SectionDraft(
                    key="introductory",
                    name="Вводная",
                    text="Дело SVC-001 рассмотрено.",
                    is_mock=False,
                    built_by="rules",
                    citations=["01_claim.txt"],
                    latency_ms=10,
                )
            ],
        )

    return _generate


def _document(case_id: uuid.UUID, filename: str, doc_type: str, text: str):  # noqa: ANN202
    import hashlib

    from app.models.entities import CaseDocument

    return CaseDocument(
        case_id=case_id,
        filename=filename,
        document_type=doc_type,
        mime_type="text/plain",
        page_count=1,
        text=text,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


@pytest_asyncio.fixture
async def prepared_case(session: AsyncSession, case_factory) -> uuid.UUID:  # noqa: ANN001
    from app.db.repositories import DocumentRepository

    case = await case_factory("SVC-001")
    repo = DocumentRepository(session)
    await repo.add(_document(case.id, "01_claim.txt", "CLAIM", "???? ? ????????? 1000 ???."))
    await session.flush()
    return case.id


def _settings_with_flag(*, enabled: bool) -> Any:
    real = get_settings()
    class _S:
        def __getattr__(self, name: str) -> Any:
            if name == "event_registry_enabled":
                return enabled
            return getattr(real, name)
    return _S()


@pytest.mark.asyncio
async def test_event_shadow_not_called_when_flag_off(
    session: AsyncSession, prepared_case: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.draft_service as module

    monkeypatch.setattr(module, "generate_draft", _fake_generate(prepared_case))
    monkeypatch.setattr(module, "get_settings", lambda: _settings_with_flag(enabled=False))

    called = {"count": 0}

    def _spy(self, **kwargs):  # noqa: ANN001, ANN003
        called["count"] += 1

    monkeypatch.setattr(DraftService, "_record_event_shadow", _spy)

    service = DraftService(session)
    draft, version, report, pack = await service.generate(prepared_case)

    assert called["count"] == 0
    assert draft.id is not None
    assert version.version == 1
    assert report is not None
    assert pack.case_number == "SVC-001"


@pytest.mark.asyncio
async def test_event_shadow_called_when_flag_on(
    session: AsyncSession, prepared_case: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.draft_service as module

    monkeypatch.setattr(module, "generate_draft", _fake_generate(prepared_case))
    monkeypatch.setattr(module, "get_settings", lambda: _settings_with_flag(enabled=True))

    seen: dict[str, Any] = {}

    def _spy(self, **kwargs):  # noqa: ANN001, ANN003
        seen["called"] = True
        seen["kwargs"] = kwargs

    monkeypatch.setattr(DraftService, "_record_event_shadow", _spy)

    service = DraftService(session)
    await service.generate(prepared_case)

    assert seen.get("called") is True
    assert seen["kwargs"]["case_id"] == prepared_case
    assert "trace_context" in seen["kwargs"]
    assert seen["kwargs"]["pack"] is not None
    assert seen["kwargs"]["draft_result"] is not None


@pytest.mark.asyncio
async def test_event_shadow_error_does_not_break_generation(
    session: AsyncSession, prepared_case: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.draft_service as module

    monkeypatch.setattr(module, "generate_draft", _fake_generate(prepared_case))
    monkeypatch.setattr(module, "get_settings", lambda: _settings_with_flag(enabled=True))

    def _boom(self, **kwargs):  # noqa: ANN001, ANN003
        raise RuntimeError("shadow boom")

    monkeypatch.setattr(DraftService, "_record_event_shadow", _boom)

    service = DraftService(session)
    draft, version, report, pack = await service.generate(prepared_case)

    assert draft.id is not None
    assert version.version == 1
    assert report is not None
    assert getattr(report.status, "value", str(report.status))
    assert pack.case_number == "SVC-001"


@pytest.mark.asyncio
async def test_event_shadow_result_unchanged_when_enabled(
    session: AsyncSession, prepared_case: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.draft_service as module

    monkeypatch.setattr(module, "generate_draft", _fake_generate(prepared_case))

    monkeypatch.setattr(module, "get_settings", lambda: _settings_with_flag(enabled=False))
    service_off = DraftService(session)
    draft_off, version_off, report_off, pack_off = await service_off.generate(prepared_case)

    # Re-run in a separate case to avoid version bump confusion.
    from app.db.repositories import CaseRepository, DocumentRepository

    case2 = await CaseRepository(session).create(
        case_number="SVC-002",
        court_name="Тестовый суд",
        case_type="civil",
        category="Гражданское дело",
        is_synthetic=True,
    )
    await session.flush()
    await DocumentRepository(session).add(_document(case2.id, "01_claim.txt", "CLAIM", "??? ? ????????? 1000 ???."))
    await session.flush()

    monkeypatch.setattr(module, "generate_draft", _fake_generate(case2.id))
    monkeypatch.setattr(module, "get_settings", lambda: _settings_with_flag(enabled=True))

    real_shadow = DraftService._record_event_shadow
    shadow_called = {"count": 0}

    def _wrapped(self, **kwargs):  # noqa: ANN001, ANN003
        shadow_called["count"] += 1
        return real_shadow(self, **kwargs)

    monkeypatch.setattr(DraftService, "_record_event_shadow", _wrapped)

    service_on = DraftService(session)
    draft_on, version_on, report_on, pack_on = await service_on.generate(case2.id)

    assert shadow_called["count"] == 1
    assert draft_off.status == draft_on.status
    assert version_off.version == version_on.version == 1
    assert report_off.status == report_on.status
    assert report_off.claims_checked == report_on.claims_checked
    assert report_off.unsupported_claims == report_on.unsupported_claims
    assert [s.key for s in pack_off.items] == [s.key for s in pack_on.items]
    assert draft_on.id != draft_off.id
