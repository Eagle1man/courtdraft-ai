"""Сверка ссылок на судебную практику с локальным корпусом.

Проверка не утверждает, что практика неверна: она только показывает, что
упомянутого акта нет в локальном корпусе. Пустой корпус не даёт замечаний,
но отчёт обязан сказать, что практика не проверялась.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import AppEnv, Settings
from app.verification.engine import IssueType, Severity, verify_draft

ROOT = Path(__file__).resolve().parent.parent

PLENUM_2016 = (
    "В силу п. 48 постановления Пленума Верховного Суда РФ от 24.03.2016 "
    "№ 7 проценты по ст. 395 ГК РФ не являются неустойкой."
)
PLENUM_2023 = (
    "Согласно постановлению Пленума Верховного Суда РФ от 1 июня 2023 г. "
    "№ 14 обязательство считается исполненным надлежащим образом."
)


def _settings(corpus_path: Path) -> Settings:
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        laws_dir=ROOT / "data" / "laws",
        # Корпус норм не нужен: тесты проверяют только практику, а полный
        # laws.jsonl на 10 МБ замедляет каждый вызов verify_draft.
        laws_corpus_path=corpus_path.parent / "missing-laws.jsonl",
        practice_corpus_path=corpus_path,
        practice_check_enabled=True,
    )


def _corpus(tmp_path: Path, rows: list[dict[str, Any]], *, empty: bool = False) -> Path:
    path = tmp_path / "practice.jsonl"
    if empty:
        path.write_text("", encoding="utf-8")
        return path
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def _pack(case_number: str = "DEMO-001") -> EvidencePack:
    pack = EvidencePack(
        case_number=case_number,
        court_name="Демо суд",
        category="договорные споры",
        participants=["Образцов П. П. (истец)", "Фирма «Вымышленная» (ответчик)"],
        amounts=["150000"],
    )
    pack.items = [
        EvidenceItem(
            category="claims",
            text="Исковое заявление о взыскании задолженности 150000 руб.",
            source_document="01_claim.txt",
            source_type="CLAIM",
            amounts=["150000"],
        )
    ]
    return pack


def _draft(text: str, *, case_number: str = "DEMO-001") -> DraftResult:
    return DraftResult(
        case_number=case_number,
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


def _practice_issues(report: Any) -> list[Any]:
    return [issue for issue in report.issues if issue.type is IssueType.PRACTICE_NOT_FOUND]


def test_missing_practice_reference_is_medium(tmp_path: Path) -> None:
    corpus = _corpus(
        tmp_path,
        [
            {
                "case_ref": "2-2822/2025",
                "court": "Демо суд",
                "decision_date": "2025-09-01",
                "text": "Решение по делу № 2-2822/2025.",
            }
        ],
    )

    report = verify_draft(_draft(PLENUM_2016), _pack(), settings=_settings(corpus))
    issues = _practice_issues(report)

    assert len(issues) == 1
    assert issues[0].severity is Severity.MEDIUM
    assert issues[0].reason.startswith(
        "ссылка на практику не найдена в локальном корпусе:"
    )
    assert "24.03.2016" in issues[0].reason
    assert report.practice_checked is True


def test_practice_present_in_corpus_is_not_flagged(tmp_path: Path) -> None:
    corpus = _corpus(
        tmp_path,
        [
            {
                "case_ref": "",
                "court": "Верховный Суд РФ",
                "decision_date": "2023-06-01",
                "source": {
                    "file": (
                        "Постановление Пленума Верховного Суда РФ от 1 июня 2023 г. "
                        "N 14 об исполнении обязательств.odt"
                    )
                },
                "text": "Постановление Пленума Верховного Суда РФ от 1 июня 2023 г. N 14.",
            }
        ],
    )

    report = verify_draft(_draft(PLENUM_2023), _pack(), settings=_settings(corpus))

    assert _practice_issues(report) == []
    assert report.practice_checked is True
    assert report.practice_references_checked >= 1


def test_empty_corpus_skips_check_and_marks_report(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path, [], empty=True)

    report = verify_draft(_draft(PLENUM_2016), _pack(), settings=_settings(corpus))

    assert _practice_issues(report) == []
    assert report.practice_checked is False
    assert "пуст" in report.practice_skip_reason
    assert "не проверялись" in report.human_summary()


def test_draft_without_practice_references_has_no_issue(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path, [{"case_ref": "2-2822/2025", "text": "решение"}])

    report = verify_draft(
        _draft("Взыскать 150 000 руб. задолженности по договору займа."),
        _pack(),
        settings=_settings(corpus),
    )

    assert _practice_issues(report) == []
    assert report.practice_checked is True
    assert report.practice_references_checked == 0


def test_own_case_number_is_not_treated_as_practice(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path, [{"case_ref": "9-999/2020", "text": "решение"}])

    report = verify_draft(
        _draft("Гражданское дело № 2-456/2025 по иску о взыскании займа."),
        _pack(case_number="2-456/2025"),
        settings=_settings(corpus),
    )

    assert _practice_issues(report) == []
