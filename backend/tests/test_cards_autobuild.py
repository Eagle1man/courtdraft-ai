from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.cards.autobuild import card_from_evidence_item, cards_from_evidence_pack
from app.cards.service import CardService
from app.config import AppEnv, Settings
from app.db.bootstrap import ensure_schema

# create_app импортируется лениво в API-тестах, чтобы этот файл оставался
# чистым юнит-тестом для модуля autobuild без поднятия unrelated-роутеров.
from app.models.entities import Case, CaseDocument
from app.services.case_service import db, session_scope


def _settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "cards_autobuild.db"
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        storage_dir=tmp_path / "cases",
        documents_dir=tmp_path / "cases" / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=tmp_path / "laws",
        templates_dir=tmp_path / "templates",
        llm_provider="mock",
    )


@pytest_asyncio.fixture
async def session(tmp_path: Path):
    assert await db.connect(_settings(tmp_path))
    await ensure_schema()
    try:
        async with session_scope(db.factory) as current:
            yield current
    finally:
        await db.disconnect()


@pytest_asyncio.fixture
async def client(tmp_path: Path):
    from app.main import create_app

    settings = _settings(tmp_path)
    assert await db.connect(settings)
    await ensure_schema()
    app = create_app(settings)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            yield test_client
    finally:
        await db.disconnect()


def _pack() -> EvidencePack:
    return EvidencePack(
        case_number="2-123/2026",
        court_name="Районный суд",
        category="civil",
        jurisdiction="civil",
        items=[
            EvidenceItem(
                category="claims",
                text="Истец просит взыскать задолженность по договору займа в размере 100 000 руб.",
                source_document="isk.docx",
                source_type="statement_of_claim",
                page=1,
                chunk_anchor="isk-p1-c1",
                amounts=["100 000 руб."],
            ),
            EvidenceItem(
                category="evidence",
                text="Договор займа от 01.02.2025 подтверждает передачу денежных средств.",
                source_document="dogovor.pdf",
                source_type="contract",
                page=2,
                chunk_anchor="dogovor-p2-c1",
            ),
            EvidenceItem(
                category="protocol_findings",
                text="В заседании истец поддержал исковые требования в полном объёме.",
                source_document="protokol.pdf",
                source_type="court_protocol",
                page=3,
                chunk_anchor="proto-p3-c1",
            ),
        ],
    )


def test_cards_from_pack_builds_claim_evidence_fact_from_isk_contract_protocol() -> None:
    cards = cards_from_evidence_pack(_pack(), case_id="case-1")

    assert [card.type for card in cards] == ["claim", "evidence", "fact"]
    assert cards[0].data["category"] == "claims"
    assert cards[1].data["category"] == "evidence"
    assert cards[2].data["category"] == "protocol_findings"


def test_cards_from_pack_have_source_refs_with_document_id_and_page() -> None:
    cards = cards_from_evidence_pack(
        _pack(),
        case_id="case-1",
        document_ids={"isk.docx": "doc-isk", "dogovor.pdf": "doc-dog", "protokol.pdf": "doc-proto"},
    )

    assert cards[0].source_refs[0]["document_id"] == "doc-isk"
    assert cards[0].source_refs[0]["page"] == 1
    assert cards[1].source_refs[0]["document_id"] == "doc-dog"
    assert cards[1].source_refs[0]["page"] == 2
    assert cards[2].source_refs[0]["document_id"] == "doc-proto"
    assert cards[2].source_refs[0]["page"] == 3
    assert all(card.source_refs for card in cards)


def test_card_without_source_document_is_not_built() -> None:
    item = EvidenceItem(
        category="claims",
        text="Текст претензии есть.",
        source_document="",
        source_type="statement_of_claim",
    )

    assert card_from_evidence_item(item, case_id="case-1") is None


def test_card_without_text_is_not_built() -> None:
    item = EvidenceItem(
        category="evidence",
        text="   ",
        source_document="doc.pdf",
        source_type="contract",
    )

    assert card_from_evidence_item(item, case_id="case-1") is None


def test_cards_from_pack_deduplicates_same_item() -> None:
    item = EvidenceItem(
        category="evidence",
        text="Платёж подтверждён квитанцией.",
        source_document="dogovor.pdf",
        source_type="contract",
        page=1,
        chunk_anchor="c1",
    )
    pack = EvidencePack(items=[item, item])

    cards = cards_from_evidence_pack(pack, case_id="case-1")

    assert len(cards) == 1


def test_cards_from_empty_pack_returns_empty_list() -> None:
    assert cards_from_evidence_pack(EvidencePack(items=[]), case_id="case-1") == []


def test_unknown_category_is_skipped() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="internal_note",
                text="Внутренняя заметка.",
                source_document="note.txt",
                source_type="other",
            )
        ]
    )

    assert cards_from_evidence_pack(pack, case_id="case-1") == []


def test_domain_is_taken_from_pack_jurisdiction() -> None:
    pack = EvidencePack(
        jurisdiction="criminal",
        items=[
            EvidenceItem(
                category="established_facts",
                text="Обвиняемый находился по месту регистрации.",
                source_document="protokol.pdf",
                source_type="court_protocol",
                page=5,
            )
        ],
    )

    cards = cards_from_evidence_pack(pack, case_id="case-1")

    assert len(cards) == 1
    assert cards[0].domain == "criminal"
    assert cards[0].type == "fact"


@pytest.mark.asyncio
async def test_autobuild_service_persists_cards_and_is_idempotent(session: AsyncSession) -> None:
    service = CardService(session)

    created_first = await service.autobuild_from_pack(case_id="case-db", pack=_pack(), document_ids={"isk.docx": "d1"})
    created_second = await service.autobuild_from_pack(case_id="case-db", pack=_pack(), document_ids={"isk.docx": "d1"})

    assert len(created_first) == 3
    assert created_second == []

    stored = await service.list(case_id="case-db")
    assert len(stored) == 3
    assert {card.type for card in stored} == {"claim", "evidence", "fact"}
    assert all(card.source_refs for card in stored)
    assert all(card.source_refs[0].get("document") for card in stored)


@pytest.mark.asyncio
async def test_autobuild_service_cards_fill_ladder_types(session: AsyncSession) -> None:
    service = CardService(session)
    await service.autobuild_from_pack(case_id="case-stages", pack=_pack())

    cards = await service.list(case_id="case-stages")
    types = {card.type for card in cards}

    # Базовая лестница, которая должна собираться по типичному кейсу:
    # facts (fact) + evidence (evidence) + draft/input-side claim.
    assert "fact" in types
    assert "evidence" in types
    assert "claim" in types


@pytest.mark.asyncio
async def test_graph_contains_nodes_and_edges_after_linking_autobuilt_cards(
    session: AsyncSession,
) -> None:
    service = CardService(session)
    created = await service.autobuild_from_pack(case_id="case-graph", pack=_pack())
    claim = next(card for card in created if card.type == "claim")
    evidence = next(card for card in created if card.type == "evidence")

    await service.act(claim.id, "link", payload={"to": evidence.id, "rel": "based_on"})
    graph = await service.graph(evidence.id)

    node_ids = {graph.card.id, *[c.id for c in graph.incoming], *[c.id for c in graph.outgoing]}
    assert claim.id in node_ids
    assert evidence.id in node_ids
    assert any(edge["from"] == claim.id and edge["to"] == evidence.id for edge in graph.edges)


@pytest.mark.asyncio
async def test_autobuild_api_creates_cards_from_real_case_documents(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = uuid.uuid4()
    async with session_scope(db.factory) as session:
        case = Case(
            id=case_id,
            case_number="2-555/2026",
            court_name="Районный суд",
            category="civil",
            case_type="civil",
        )
        session.add(case)
        await session.flush()
        session.add_all(
            [
                CaseDocument(
                    case_id=case_id,
                    filename="isk.docx",
                    document_type="statement_of_claim",
                    mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    text="Исковое заявление\nИстец просит взыскать задолженность по договору займа 100 000 руб.",
                    sha256="a" * 64,
                ),
                CaseDocument(
                    case_id=case_id,
                    filename="dogovor.pdf",
                    document_type="contract",
                    mime_type="application/pdf",
                    text="Договор займа\nПодтверждается передача денежных средств истцом в сумме 100 000 руб.",
                    sha256="b" * 64,
                ),
                CaseDocument(
                    case_id=case_id,
                    filename="protokol.pdf",
                    document_type="court_protocol",
                    mime_type="application/pdf",
                    text="Протокол судебного заседания\nСуд установил: представитель истца поддержал иск.",
                    sha256="c" * 64,
                ),
            ]
        )

    def fake_build_evidence_pack(*_args: object, **_kwargs: object) -> EvidencePack:
        return _pack()

    monkeypatch.setattr("app.api.routes.cards.build_evidence_pack", fake_build_evidence_pack)

    response = await client.post("/api/cards/autobuild", json={"case_id": str(case_id)})
    assert response.status_code == 200, response.text
    created = response.json()
    assert len(created) >= 2
    assert all(item["source_refs"] for item in created)
    assert all(item["case_id"] == str(case_id) for item in created)
    assert {item["type"] for item in created} & {"claim", "evidence", "fact"}

    # Повторный запуск не плодит дубли.
    response2 = await client.post("/api/cards/autobuild", json={"case_id": str(case_id)})
    assert response2.status_code == 200
    assert response2.json() == []

    listed = await client.get("/api/cards", params={"case_id": str(case_id)})
    assert listed.status_code == 200
    assert len(listed.json()) == len(created)


@pytest.mark.asyncio
async def test_autobuild_api_returns_404_for_unknown_case(client: AsyncClient) -> None:
    response = await client.post("/api/cards/autobuild", json={"case_id": str(uuid.uuid4())})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_autobuild_api_returns_empty_for_case_without_documents(client: AsyncClient) -> None:
    case_id = uuid.uuid4()
    async with session_scope(db.factory) as session:
        session.add(
            Case(
                id=case_id,
                case_number="2-000/2026",
                court_name="Суд",
                category="civil",
                case_type="civil",
            )
        )

    response = await client.post("/api/cards/autobuild", json={"case_id": str(case_id)})
    assert response.status_code == 200
    assert response.json() == []
