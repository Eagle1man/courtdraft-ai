"""Тесты кросс-секционной проверки проекта документа."""

from __future__ import annotations

import json

from app.draft_orchestrator.cross_section import (
    ConsistencyCode,
    CrossSectionReport,
    SectionText,
    validate_document,
)


def _sections() -> list[SectionText]:
    """Базовый согласованный набор разделов."""
    return [
        SectionText(
            key="intro",
            title="Вводная часть",
            text="Суд рассмотрел дело 10.02.2024 по иску о взыскании долга.",
        ),
        SectionText(
            key="description",
            title="Описание",
            text="Истец просил взыскать 10 000 руб. Ответчик возражал.",
        ),
        SectionText(
            key="facts",
            title="Факты",
            text="10.02.2024 между сторонами заключён договор. Сумма долга 10 000 руб.",
        ),
        SectionText(
            key="evidence",
            title="Доказательства",
            text="В материалах дела имеется договор и акт.",
        ),
        SectionText(
            key="legal",
            title="Правовое обоснование",
            text="Суд руководствуется нормами права и оценивает доказательства.",
        ),
        SectionText(
            key="operative",
            title="Резолютивная часть",
            text=(
                "Взыскать с ответчика в пользу истца 10 000 руб. "
                "Решение от 10.02.2024 может быть обжаловано."
            ),
        ),
    ]


def _codes(report: CrossSectionReport) -> set[ConsistencyCode]:
    return {issue.code for issue in report.issues}


def test_valid_document_is_complete() -> None:
    report = validate_document(
        _sections(),
        expected_order=["intro", "description", "facts", "evidence", "legal", "operative"],
    )

    assert report.issues == []
    assert report.blocking_count == 0
    assert report.review_required is False
    assert report.complete is True
    assert report.checked_sections == [
        "intro",
        "description",
        "facts",
        "evidence",
        "legal",
        "operative",
    ]


def test_missing_section_is_blocking() -> None:
    sections = [s for s in _sections() if s.key != "legal"]
    report = validate_document(sections, expected_order=["intro", "facts", "legal", "operative"])

    assert ConsistencyCode.MISSING_SECTION in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.MISSING_SECTION)
    assert issue.blocking is True
    assert issue.sections == ["legal"]
    assert report.complete is False
    assert report.review_required is True


def test_empty_section_is_blocking() -> None:
    sections = _sections()
    sections[2] = SectionText(key="facts", title="Факты", text="   ")
    report = validate_document(sections, expected_order=["intro", "facts", "operative"])

    assert ConsistencyCode.EMPTY_SECTION in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.EMPTY_SECTION)
    assert issue.blocking is True
    assert "facts" in issue.sections


def test_duplicate_section_detected() -> None:
    sections = _sections()
    sections.append(SectionText(key="facts", title="Факты дубль", text="Другой текст."))
    report = validate_document(sections)

    assert ConsistencyCode.DUPLICATE_SECTION in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.DUPLICATE_SECTION)
    assert issue.blocking is True


def test_order_violation_detected() -> None:
    sections = _sections()
    # Меняем местами facts и description.
    sections[1], sections[2] = sections[2], sections[1]
    report = validate_document(
        sections, expected_order=["intro", "description", "facts", "operative"]
    )

    assert ConsistencyCode.ORDER_VIOLATION in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.ORDER_VIOLATION)
    assert issue.blocking is True


def test_correct_order_no_violation() -> None:
    sections = [
        SectionText(key="intro", title="Вводная", text="Вводная 10.01.2024."),
        SectionText(key="facts", title="Факты", text="Факт 10.01.2024 на 100 руб."),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Взыскать 100 руб. Решение от 10.01.2024.",
        ),
    ]
    report = validate_document(sections, expected_order=["intro", "facts", "operative"])

    assert ConsistencyCode.ORDER_VIOLATION not in _codes(report)


def test_amount_supported_when_present_in_other_section() -> None:
    sections = [
        SectionText(key="facts", title="Факты", text="Долг составил 50 000 руб."),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Взыскать 50 000 руб. с ответчика.",
        ),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.AMOUNT_NOT_SUPPORTED not in _codes(report)


def test_amount_not_supported_is_blocking() -> None:
    sections = [
        SectionText(key="facts", title="Факты", text="Долг составил 50 000 руб."),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Взыскать 70 000 руб. с ответчика.",
        ),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.AMOUNT_NOT_SUPPORTED in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.AMOUNT_NOT_SUPPORTED)
    assert issue.blocking is True
    assert "operative" in issue.sections


def test_amount_contradiction_by_same_marker_is_blocking() -> None:
    sections = [
        SectionText(
            key="description",
            title="Описание",
            text="Истец просил взыскать 10 000 руб. задолженности.",
        ),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Взыскать 20 000 руб. с ответчика.",
        ),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.AMOUNT_CONTRADICTION in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.AMOUNT_CONTRADICTION)
    assert issue.blocking is True
    assert "description" in issue.sections
    assert "operative" in issue.sections


def test_date_supported_when_present_in_other_section() -> None:
    sections = [
        SectionText(key="facts", title="Факты", text="Договор заключён 15.03.2023."),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Решение принято 15.03.2023.",
        ),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.DATE_NOT_SUPPORTED not in _codes(report)


def test_date_not_supported_is_warning_not_blocking() -> None:
    sections = [
        SectionText(key="facts", title="Факты", text="Договор заключён 15.03.2023."),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Решение принято 20.04.2024.",
        ),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.DATE_NOT_SUPPORTED in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.DATE_NOT_SUPPORTED)
    assert issue.blocking is False
    # warning alone does not block
    assert report.blocking_count == 0
    assert report.review_required is False
    assert report.complete is True


def test_date_contradiction_same_context_is_blocking() -> None:
    sections = [
        SectionText(
            key="facts",
            title="Факты",
            text="Договор поставки заключён 01.02.2023 между сторонами.",
        ),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Договор поставки заключён 05.05.2024 между сторонами.",
        ),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.DATE_CONTRADICTION in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.DATE_CONTRADICTION)
    assert issue.blocking is True


def test_repeated_paragraph_is_warning() -> None:
    long_para = (
        "Суд установил, что между сторонами был заключён договор поставки товара, "
        "по условиям которого поставщик обязался передать товар в срок."
    )
    sections = [
        SectionText(key="facts", title="Факты", text=long_para),
        SectionText(key="legal", title="Правовое обоснование", text=long_para),
    ]
    report = validate_document(sections)

    assert ConsistencyCode.REPEATED_PARAGRAPH in _codes(report)
    issue = next(i for i in report.issues if i.code == ConsistencyCode.REPEATED_PARAGRAPH)
    assert issue.blocking is False
    assert report.blocking_count == 0


def test_empty_sections_list() -> None:
    report = validate_document([])

    assert report.issues == []
    assert report.checked_sections == []
    assert report.blocking_count == 0
    assert report.complete is True
    assert report.review_required is False


def test_review_required_and_complete_flags() -> None:
    sections = [
        SectionText(key="facts", title="Факты", text="Долг 100 руб."),
        SectionText(key="operative", title="Резолютивная", text="Взыскать 200 руб."),
    ]
    report = validate_document(sections)

    assert report.blocking_count > 0
    assert report.review_required is True
    assert report.complete is False


def test_json_round_trip_serialization() -> None:
    report = validate_document(
        _sections(),
        expected_order=["intro", "description", "facts", "evidence", "legal", "operative"],
    )

    payload = report.model_dump(mode="json")
    encoded = json.dumps(payload, ensure_ascii=False)
    decoded = json.loads(encoded)
    restored = CrossSectionReport.model_validate(decoded)

    assert restored == report
    assert restored.checked_sections == report.checked_sections


def test_date_not_supported_does_not_duplicate_same_date() -> None:
    sections = [
        SectionText(key="facts", title="Факты", text="Событие без даты."),
        SectionText(
            key="operative",
            title="Резолютивная",
            text="Решение от 20.04.2024. Мотивировано 20.04.2024.",
        ),
    ]
    report = validate_document(sections)

    date_issues = [i for i in report.issues if i.code == ConsistencyCode.DATE_NOT_SUPPORTED]
    assert len(date_issues) == 1
