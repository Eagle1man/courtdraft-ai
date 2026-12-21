from __future__ import annotations

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.verification.engine import IssueType, Severity, VerificationStatus, verify_draft


def _pack(*, documents: dict[str, str] | None = None) -> EvidencePack:
    pack = EvidencePack(
        case_number="A-1",
        court_name="Суд",
        category="civil",
        participants=["Иванов (истец)", "Петров (ответчик)"],
        amounts=["100000"],
        dates=["01 января 2026"],
    )
    pack.items = [
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать 100 000 руб.",
            source_document="claim.pdf",
            source_type="CLAIM",
            amounts=["100000"],
        )
    ]
    if documents is not None:
        pack.documents = documents
    else:
        pack.documents = {"claim.pdf": "Исковое заявление. Просит взыскать 100 000 руб."}
    return pack


def _draft(*sections: SectionDraft) -> DraftResult:
    return DraftResult(case_number="A-1", sections=list(sections), provider="mock")


def _section(
    *,
    key: str = "motivating",
    name: str = "Мотивировочная часть",
    citations: list[str] | None = None,
    text: str = "Суд установил обстоятельства дела.",
) -> SectionDraft:
    return SectionDraft(
        key=key,
        name=name,
        text=text,
        is_mock=False,
        citations=citations or [],
    )


def _missing_doc_issues(report):  # noqa: ANN001
    return [
        issue
        for issue in report.issues
        if issue.type is IssueType.MISSING_SOURCE
        and "не найден в материалах дела" in issue.reason
    ]


def test_all_citations_exist_no_new_issue_and_status_not_worse() -> None:
    pack = _pack(documents={"claim.pdf": "Текст иска", "contract.pdf": "Текст договора"})
    draft = _draft(
        _section(citations=["claim.pdf", "contract.pdf"]),
    )

    baseline = verify_draft(_draft(_section(citations=[])), pack)
    report = verify_draft(draft, pack)

    assert _missing_doc_issues(report) == []
    # Статус не должен ухудшиться из-за валидных цитат.
    assert report.status == baseline.status


def test_missing_document_adds_high_issue() -> None:
    pack = _pack(documents={"claim.pdf": "Текст иска"})
    draft = _draft(_section(citations=["missing.pdf"]))

    report = verify_draft(draft, pack)
    issues = _missing_doc_issues(report)

    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity is Severity.HIGH
    assert issue.type is IssueType.MISSING_SOURCE
    assert "missing.pdf" in issue.reason
    assert "не найден в материалах дела" in issue.reason
    assert issue.section == "Мотивировочная часть"


def test_empty_citations_no_issue() -> None:
    pack = _pack(documents={"claim.pdf": "Текст иска"})
    draft = _draft(_section(citations=[]))

    report = verify_draft(draft, pack)

    assert _missing_doc_issues(report) == []


def test_basename_and_case_insensitive_match() -> None:
    pack = _pack(documents={r"C:\case\Claim.PDF": "Текст иска"})
    draft = _draft(_section(citations=["claim.pdf", "C:/other/CLAIM.pdf"]))

    report = verify_draft(draft, pack)

    assert _missing_doc_issues(report) == []


def test_duplicate_citation_does_not_duplicate_issue() -> None:
    pack = _pack(documents={"claim.pdf": "Текст иска"})
    draft = _draft(_section(citations=["absent.pdf", "absent.pdf", "ABSENT.PDF"]))

    report = verify_draft(draft, pack)
    issues = _missing_doc_issues(report)

    assert len(issues) == 1
    assert issues[0].text.lower() == "absent.pdf"


def test_multiple_sections_report_missing_per_section() -> None:
    pack = _pack(documents={"claim.pdf": "Текст иска"})
    draft = _draft(
        _section(key="intro", name="Вводная", citations=["claim.pdf"]),
        _section(key="mot", name="Мотивировочная", citations=["nope1.pdf"]),
        _section(key="res", name="Резолютивная", citations=["nope2.pdf"]),
    )

    report = verify_draft(draft, pack)
    issues = _missing_doc_issues(report)

    assert {(issue.section, issue.text) for issue in issues} == {
        ("Мотивировочная", "nope1.pdf"),
        ("Резолютивная", "nope2.pdf"),
    }


def test_missing_pack_documents_does_not_crash() -> None:
    pack = _pack()
    pack.documents = {}
    draft = _draft(_section(citations=["claim.pdf"]))

    report = verify_draft(draft, pack)

    # Нет падения; отсутствие документов не должно ломать проверку.
    assert isinstance(report.status, VerificationStatus)


def test_quote_string_found_in_source_is_not_flagged_as_missing_doc() -> None:
    pack = _pack(documents={"claim.pdf": "Истец просит взыскать 100 000 руб. за товар."})
    draft = _draft(_section(citations=["просит взыскать 100 000 руб."]))

    report = verify_draft(draft, pack)

    assert _missing_doc_issues(report) == []
    assert not any(issue.type is IssueType.INCORRECT_QUOTE for issue in report.issues)
