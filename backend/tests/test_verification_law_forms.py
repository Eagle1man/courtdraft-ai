"""Регрессии распознавания падежных форм ссылок на статьи."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import AppEnv, Settings
from app.verification.engine import IssueType, _laws_in, verify_draft
from app.verification.legal_audit import parse_citations

ROOT = Path(__file__).resolve().parent.parent


def _settings() -> Settings:
    return Settings(app_env=AppEnv.DEVELOPMENT, laws_dir=ROOT / "data" / "laws")


def _pack() -> EvidencePack:
    pack = EvidencePack(
        case_number="DEMO-001",
        court_name="Демо суд",
        category="договорные споры",
        participants=["Образцов П. П. (истец)", "Фирма «Вымышленная» (ответчик)"],
        amounts=["150000", "120000"],
        dates=["15 мая 2026"],
    )
    pack.items = [
        EvidenceItem(
            category="legal_position",
            text="В силу статьи 310 ГК РФ обязательства должны быть исполнены надлежащим образом",
            source_document="01_claim.txt",
            source_type="CLAIM",
            amounts=["150000"],
        ),
        EvidenceItem(
            category="case_metadata",
            text="Исковое заявление о взыскании задолженности 150000 руб.",
            source_document="01_claim.txt",
            source_type="CLAIM",
        ),
    ]
    return pack


@pytest.mark.parametrize("phrase", ["статья 309 ГК РФ", "статей 309 ГК РФ"])
def test_nominative_and_genitive_forms_are_recognised(phrase: str) -> None:
    assert ("309", "ГК") in _laws_in(phrase)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Согласно смыслу статей 309 ГК РФ", {("ГК", "309")}),
        ("Согласно смыслу статей 309, 310 ГК РФ", {("ГК", "309"), ("ГК", "310")}),
    ],
)
def test_parse_citations_recognises_genitive_plural(
    text: str, expected: set[tuple[str, str]]
) -> None:
    citations = parse_citations(text)

    assert {(citation.code, citation.article) for citation in citations} == expected
    assert all(citation.raw.lower().startswith("статей") for citation in citations)


@pytest.mark.parametrize(
    "text",
    [
        "Статья 99999 ГК РФ подтверждает требование.",
        "Статей 99999 ГК РФ недостаточно для вывода.",
    ],
)
def test_nominative_and_genitive_invented_law_flagged(text: str) -> None:
    """Нераспознанная форма ссылки не должна обходить LAW_NOT_FOUND."""
    draft = DraftResult(
        case_number="DEMO-001",
        sections=[
            SectionDraft(
                key="motivating",
                name="Мотивировочная часть",
                text=text,
                is_mock=False,
                citations=["01_claim.txt"],
            )
        ],
    )

    report = verify_draft(draft, _pack(), settings=_settings())

    assert any(
        issue.type is IssueType.LAW_NOT_FOUND and "99999" in issue.reason
        for issue in report.issues
    )
