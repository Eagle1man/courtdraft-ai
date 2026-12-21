from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.extraction.schemas import CaseFact, CaseRegistry, FactStatus, SourceRef
from app.services.fact_service import save_registry


def _registry() -> CaseRegistry:
    return CaseRegistry(
        facts=[
            CaseFact(
                fact_id="F1",
                fact_type="contract",
                value="Договор заключен 01.01.2024",
                party="plaintiff",
                status=FactStatus.SOURCE_MATCHED,
                confidence=0.9,
                source=SourceRef(
                    document_id="doc-1",
                    page=2,
                    paragraph=3,
                    quote="Договор заключен 01.01.2024",
                ),
            )
        ]
    )


def _saved_record() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4())


@pytest.mark.asyncio
async def test_save_registry_trace_linking_flag_off_does_not_call_helper() -> None:
    session = AsyncMock()
    case_id = uuid.uuid4()
    registry = _registry()
    settings = SimpleNamespace(case_fact_evidence_linking_enabled=False)

    with (
        patch("app.services.fact_service.FactRegistryRepository") as repo_cls,
        patch(
            "app.services.case_evidence_trace.dual_write_fact_registry",
            new=AsyncMock(return_value={"enabled": 0}),
        ) as dual_write,
        patch(
            "app.services.fact_service._maybe_link_facts_to_evidence",
            new=AsyncMock(),
        ) as link_helper,
    ):
        repo = repo_cls.return_value
        repo.add = AsyncMock(return_value=_saved_record())

        saved = await save_registry(
            session,
            case_id=case_id,
            registry=registry,
            quotes={"exact": 1, "normalized": 0, "absent": 0},
            model="mock",
            documents=1,
            duration_sec=0.1,
            settings=settings,
        )

    assert saved is not None
    repo.add.assert_awaited_once()
    dual_write.assert_awaited_once()
    link_helper.assert_not_awaited()


@pytest.mark.asyncio
async def test_save_registry_trace_linking_flag_on_calls_helper_with_context() -> None:
    session = AsyncMock()
    case_id = uuid.uuid4()
    registry = _registry()
    settings = SimpleNamespace(case_fact_evidence_linking_enabled=True)

    with (
        patch("app.services.fact_service.FactRegistryRepository") as repo_cls,
        patch(
            "app.services.case_evidence_trace.dual_write_fact_registry",
            new=AsyncMock(return_value={"enabled": 1}),
        ) as dual_write,
        patch(
            "app.services.fact_service._maybe_link_facts_to_evidence",
            new=AsyncMock(return_value={"linked": 1}),
        ) as link_helper,
    ):
        repo = repo_cls.return_value
        repo.add = AsyncMock(return_value=_saved_record())

        await save_registry(
            session,
            case_id=case_id,
            registry=registry,
            quotes={"exact": 1, "normalized": 0, "absent": 0},
            model="mock",
            documents=2,
            duration_sec=0.2,
            settings=settings,
        )

    dual_write.assert_awaited_once()
    link_helper.assert_awaited_once()
    kwargs = link_helper.await_args.kwargs
    assert kwargs["case_id"] == case_id
    assert kwargs["registry"] is registry
    assert kwargs["settings"] is settings
    context = kwargs["linking_context"]
    assert context["case_id"] == str(case_id)
    assert context["source"] == "fact_registry"
    assert context["metadata"]["documents"] == 2
    assert context["facts"][0]["quote"] == "Договор заключен 01.01.2024"
    assert context["facts"][0]["source"]["document_id"] == "doc-1"
    assert context["facts"][0]["metadata"]["fact_type"] == "contract"


@pytest.mark.asyncio
async def test_save_registry_trace_linking_error_does_not_break_save() -> None:
    session = AsyncMock()
    case_id = uuid.uuid4()
    registry = _registry()
    settings = SimpleNamespace(case_fact_evidence_linking_enabled=True)
    saved_record = _saved_record()

    with (
        patch("app.services.fact_service.FactRegistryRepository") as repo_cls,
        patch(
            "app.services.case_evidence_trace.dual_write_fact_registry",
            new=AsyncMock(return_value={"enabled": 1}),
        ),
        patch(
            "app.services.fact_service._maybe_link_facts_to_evidence",
            new=AsyncMock(side_effect=RuntimeError("link failed")),
        ) as link_helper,
    ):
        repo = repo_cls.return_value
        repo.add = AsyncMock(return_value=saved_record)

        result = await save_registry(
            session,
            case_id=case_id,
            registry=registry,
            quotes={"exact": 1, "normalized": 0, "absent": 0},
            model="mock",
            documents=1,
            duration_sec=0.1,
            settings=settings,
        )

    assert result is saved_record
    link_helper.assert_awaited_once()
