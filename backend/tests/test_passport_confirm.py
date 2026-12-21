from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import AppEnv, Settings
from app.db.bootstrap import ensure_schema
from app.main import create_app
from app.services.case_service import db

FULL_CLAIM = '''
\u0412 \u0410\u0440\u0431\u0438\u0442\u0440\u0430\u0436\u043d\u044b\u0439 \u0441\u0443\u0434 \u0433\u043e\u0440\u043e\u0434\u0430 \u041c\u043e\u0441\u043a\u0432\u044b

\u0418\u0441\u0442\u0435\u0446: \u041e\u041e\u041e "\u0410\u043b\u044c\u0444\u0430", \u0430\u0434\u0440\u0435\u0441: \u0433. \u041c\u043e\u0441\u043a\u0432\u0430, \u0443\u043b. \u041b\u0435\u043d\u0438\u043d\u0430, \u0434. 1
\u041e\u0442\u0432\u0435\u0442\u0447\u0438\u043a: \u041e\u041e\u041e "\u0411\u0435\u0442\u0430", \u0430\u0434\u0440\u0435\u0441: \u0433. \u041c\u043e\u0441\u043a\u0432\u0430, \u0443\u043b. \u041f\u0443\u0448\u043a\u0438\u043d\u0430, \u0434. 2

\u0418\u0421\u041a\u041e\u0412\u041e\u0415 \u0417\u0410\u042f\u0412\u041b\u0415\u041d\u0418\u0415
\u043e \u0432\u0437\u044b\u0441\u043a\u0430\u043d\u0438\u0438 \u0437\u0430\u0434\u043e\u043b\u0436\u0435\u043d\u043d\u043e\u0441\u0442\u0438 \u043f\u043e \u0434\u043e\u0433\u043e\u0432\u043e\u0440\u0443

\u041f\u043e \u0434\u043e\u0433\u043e\u0432\u043e\u0440\u0443 \u2116 15 \u043e\u0442 10.01.2025 \u043e\u0442\u0432\u0435\u0442\u0447\u0438\u043a \u043e\u0431\u044f\u0437\u0430\u043b\u0441\u044f \u043e\u043f\u043b\u0430\u0442\u0438\u0442\u044c \u0442\u043e\u0432\u0430\u0440.
\u041e\u043f\u043b\u0430\u0442\u0430 \u043d\u0435 \u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0430.

\u0426\u0435\u043d\u0430 \u0438\u0441\u043a\u0430: 150 000,50 \u0440\u0443\u0431.

\u041f\u0420\u041e\u0428\u0423:
1. \u0412\u0437\u044b\u0441\u043a\u0430\u0442\u044c \u0437\u0430\u0434\u043e\u043b\u0436\u0435\u043d\u043d\u043e\u0441\u0442\u044c \u043f\u043e \u0434\u043e\u0433\u043e\u0432\u043e\u0440\u0443 \u2116 15 \u043e\u0442 10.01.2025 \u0432 \u0440\u0430\u0437\u043c\u0435\u0440\u0435 120000 \u0440\u0443\u0431.
2. \u0412\u0437\u044b\u0441\u043a\u0430\u0442\u044c \u043f\u0440\u043e\u0446\u0435\u043d\u0442\u044b \u0437\u0430 \u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u043d\u0438\u0435 \u0447\u0443\u0436\u0438\u043c\u0438 \u0434\u0435\u043d\u0435\u0436\u043d\u044b\u043c\u0438 \u0441\u0440\u0435\u0434\u0441\u0442\u0432\u0430\u043c\u0438 \u0432 \u0440\u0430\u0437\u043c\u0435\u0440\u0435 30 000,50 \u0440\u0443\u0431.

\u041f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u044f:
- \u0414\u043e\u0433\u043e\u0432\u043e\u0440 \u043f\u043e\u0441\u0442\u0430\u0432\u043a\u0438
- \u0410\u043a\u0442 \u0441\u0432\u0435\u0440\u043a\u0438

\u0414\u0430\u0442\u0430 \u043f\u043e\u0434\u0430\u0447\u0438: 05.02.2026
'''

EMPTY_CLAIM = """
\u0418\u0421\u041a\u041e\u0412\u041e\u0415 \u0417\u0410\u042f\u0412\u041b\u0415\u041d\u0418\u0415
\u041f\u0440\u043e\u0448\u0443 \u0432\u0437\u044b\u0441\u043a\u0430\u0442\u044c.
"""


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "passport_confirm.db"
    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        license_required=False,
        llm_provider="mock",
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
            "case_number": "A-1/2026",
            "court_name": "\u0410\u0440\u0431\u0438\u0442\u0440\u0430\u0436\u043d\u044b\u0439 \u0441\u0443\u0434 \u0433\u043e\u0440\u043e\u0434\u0430 \u041c\u043e\u0441\u043a\u0432\u044b",
            "case_type": "arbitration",
            "category": "\u0432\u0437\u044b\u0441\u043a\u0430\u043d\u0438\u0435",
            "is_synthetic": True,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _add_claim(client: AsyncClient, case_id: str, text: str, name: str = "isk.txt") -> None:
    response = await client.post(
        f"/api/cases/{case_id}/documents",
        json={"filename": name, "document_type": "claim", "text": text},
    )
    assert response.status_code == 201, response.text


class TestPassportFromClaimEndpoint:
    async def test_confirm_false_returns_400(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": False, "actor": "judge"},
        )
        assert response.status_code == 400
        assert "confirm=true" in response.json()["detail"]

    async def test_confirm_missing_returns_400(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"actor": "judge"},
        )
        assert response.status_code == 400

    async def test_confirm_creates_passport(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["passport"]["case_id"] == case_id
        assert data["passport"]["source"] == "claim_confirmed"
        assert data["completeness"]["source"] == "claim_auto"
        assert data["completeness"]["document_id"] == "isk.txt"
        assert isinstance(data["gaps"], list)
        assert isinstance(data["sources"], list)

    async def test_confirm_returns_sources_and_gaps(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        data = response.json()
        field_names = {item["field"] for item in data["sources"]}
        assert "plaintiff" in field_names
        assert "defendant" in field_names
        assert "price" in field_names
        assert data["completeness"]["needs_review"] is True

    async def test_repeat_without_overwrite_returns_409(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        body = {"confirm": True, "actor": "judge"}
        first = await client.post(f"/api/cases/{case_id}/passport/from-claim", json=body)
        assert first.status_code == 200
        second = await client.post(f"/api/cases/{case_id}/passport/from-claim", json=body)
        assert second.status_code == 409
        assert "overwrite" in second.json()["detail"]

    async def test_repeat_with_overwrite_succeeds(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        first = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert first.status_code == 200
        second = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge", "overwrite": True},
        )
        assert second.status_code == 200, second.text
        assert second.json()["passport"]["source"] == "claim_confirmed"

    async def test_no_claim_returns_404(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, "\u041f\u0440\u043e\u0441\u0442\u043e \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0435", name="prilozhenie.txt")
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert response.status_code == 404

    async def test_case_not_found_returns_404(self, client: AsyncClient) -> None:
        response = await client.post(
            "/api/cases/00000000-0000-0000-0000-000000000001/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert response.status_code == 404

    async def test_empty_claim_saves_passport_with_gaps(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, EMPTY_CLAIM, name="isk.txt")
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["gaps"]
        payload = data["passport"]["payload"]
        assert payload["parties"]["plaintiff"]["full"] == ""
        assert payload["parties"]["defendant"]["full"] == ""
        assert payload["money_kopecks"]["price"] == 0
        assert payload["suit_date"] == ""

    async def test_saved_passport_readable_via_get(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        confirm = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert confirm.status_code == 200
        got = await client.get(f"/api/cases/{case_id}/passport")
        assert got.status_code == 200
        body = got.json()
        assert body["case_id"] == case_id
        assert body["source"] == "claim_confirmed"
        assert body["payload"]["schema"] == "case-passport/3.1"
        assert body["payload"]["parties"]["plaintiff"]["full"] == '\u041e\u041e\u041e "\u0410\u043b\u044c\u0444\u0430"'

    async def test_no_invented_fields(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        claim = '''
        \u0418\u0421\u041a\u041e\u0412\u041e\u0415 \u0417\u0410\u042f\u0412\u041b\u0415\u041d\u0418\u0415
        \u0418\u0441\u0442\u0435\u0446: \u0418\u0432\u0430\u043d\u043e\u0432 \u0418\u0432\u0430\u043d \u0418\u0432\u0430\u043d\u043e\u0432\u0438\u0447
        \u041e\u0442\u0432\u0435\u0442\u0447\u0438\u043a: \u041f\u0435\u0442\u0440\u043e\u0432 \u041f\u0435\u0442\u0440 \u041f\u0435\u0442\u0440\u043e\u0432\u0438\u0447
        \u041f\u0440\u043e\u0448\u0443 \u0432\u0437\u044b\u0441\u043a\u0430\u0442\u044c \u0437\u0430\u0434\u043e\u043b\u0436\u0435\u043d\u043d\u043e\u0441\u0442\u044c.
        '''
        await _add_claim(client, case_id, claim, name="isk.txt")
        response = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert response.status_code == 200, response.text
        payload = response.json()["passport"]["payload"]
        assert payload["parties"]["plaintiff"]["address"] == ""
        assert payload["parties"]["defendant"]["address"] == ""
        assert payload["suit_date"] == ""
        assert payload["contract"]["number"] == ""
        assert payload["contract"]["date"] == ""
        assert payload["money_kopecks"]["price"] == 0
        assert payload["parties"]["plaintiff"]["full"] == "\u0418\u0432\u0430\u043d\u043e\u0432 \u0418\u0432\u0430\u043d \u0418\u0432\u0430\u043d\u043e\u0432\u0438\u0447"
        assert payload["parties"]["defendant"]["full"] == "\u041f\u0435\u0442\u0440\u043e\u0432 \u041f\u0435\u0442\u0440 \u041f\u0435\u0442\u0440\u043e\u0432\u0438\u0447"

    async def test_verification_not_blocked_by_x13_after_confirm(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)

        from uuid import UUID

        from app.agents.evidence_pack import build_evidence_pack
        from app.db.repositories import CasePassportRepository, CaseRepository, DocumentRepository
        from app.drafting.claim_draft import generate_claim_draft, verify_claim_draft
        from app.ingestion.passport import CasePassport
        from app.services.case_service import session_scope

        async with session_scope(db.factory) as session:
            case = await CaseRepository(session).get(UUID(case_id))
            assert case is not None
            docs = await DocumentRepository(session).list_for_case(case.id)
            pack = build_evidence_pack(case.case_number, case.court_name, case.category, docs)
            draft = await generate_claim_draft(pack, {}, claim_data=None)
            report = verify_claim_draft(draft, pack, claim_data=None, passport=None)
        assert report.status.value == "BLOCKED"
        assert any("X13" in i.reason for i in report.issues)

        confirm = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert confirm.status_code == 200

        async with session_scope(db.factory) as session:
            case = await CaseRepository(session).get(UUID(case_id))
            assert case is not None
            docs = await DocumentRepository(session).list_for_case(case.id)
            pack = build_evidence_pack(case.case_number, case.court_name, case.category, docs)
            record = await CasePassportRepository(session).get_for_case(case.id)
            assert record is not None
            passport = CasePassport.model_validate(record.payload)
            draft2 = await generate_claim_draft(pack, {}, claim_data=None, passport=passport.as_dict())
            report2 = verify_claim_draft(draft2, pack, claim_data=None, passport=passport)
        assert not any("X13" in i.reason for i in report2.issues)

    async def test_verification_still_blocked_when_data_insufficient(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, EMPTY_CLAIM, name="isk.txt")
        confirm = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert confirm.status_code == 200

        from uuid import UUID

        from app.agents.evidence_pack import build_evidence_pack
        from app.db.repositories import CasePassportRepository, CaseRepository, DocumentRepository
        from app.drafting.claim_draft import generate_claim_draft, verify_claim_draft
        from app.ingestion.passport import CasePassport
        from app.services.case_service import session_scope

        async with session_scope(db.factory) as session:
            case = await CaseRepository(session).get(UUID(case_id))
            assert case is not None
            docs = await DocumentRepository(session).list_for_case(case.id)
            pack = build_evidence_pack(case.case_number, case.court_name, case.category, docs)
            record = await CasePassportRepository(session).get_for_case(case.id)
            assert record is not None
            passport = CasePassport.model_validate(record.payload)
            draft = await generate_claim_draft(pack, {}, claim_data=None, passport=passport.as_dict())
            report = verify_claim_draft(draft, pack, claim_data=None, passport=passport)

        assert not any("X13" in i.reason for i in report.issues)
        assert report.status.value != "PASS"
        assert report.issues

    async def test_auto_passport_metadata_present_on_claim_draft(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        response = await client.post(
            f"/api/cases/{case_id}/draft",
            json={"document_kind": "claim", "actor": "judge"},
            params={"wait": "true"},
        )
        assert response.status_code in (200, 202), response.text
        data = response.json()
        assert data.get("metadata") is not None
        auto = data["metadata"]["auto_passport"]
        assert auto["source"] == "claim_auto"
        assert auto["document_id"] == "isk.txt"
        assert "gaps" in auto
        assert "fields" in auto

    async def test_no_auto_passport_metadata_when_passport_confirmed(self, client: AsyncClient) -> None:
        case_id = await _create_case(client)
        await _add_claim(client, case_id, FULL_CLAIM)
        confirm = await client.post(
            f"/api/cases/{case_id}/passport/from-claim",
            json={"confirm": True, "actor": "judge"},
        )
        assert confirm.status_code == 200
        response = await client.post(
            f"/api/cases/{case_id}/draft",
            json={"document_kind": "claim", "actor": "judge"},
            params={"wait": "true"},
        )
        assert response.status_code in (200, 202), response.text
        data = response.json()
        assert data.get("metadata") is None
