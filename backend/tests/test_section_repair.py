"""Тесты локального repair loop для секции судебного акта."""
from __future__ import annotations

from app.draft_orchestrator.repair import (
    CODE_EMPTY_OR_TOO_SHORT,
    CODE_NO_CITATION,
    CODE_REPAIR_ERROR,
    CODE_TRUNCATED,
    CODE_UNSOURCED_AMOUNT,
    CODE_UNSOURCED_DATE,
    RepairIssue,
    RepairStatus,
    classify_issues,
    repair_section,
)


def _good_text() -> str:
    """Достаточно длинный текст без детерминированных проблем."""
    return (
        "Суд установил, что между сторонами заключён договор поставки, "
        "по условиям которого ответчик обязан был оплатить товар в срок. "
        "Истец представил накладные и акт сверки, подтверждающие поставку. "
        "Ответчик факт поставки не оспорил, доказательств оплаты не представил."
    )


def test_classify_issues_no_issues() -> None:
    """Корректный длинный текст не даёт проблем."""
    issues = classify_issues(_good_text())

    assert issues == []


def test_classify_issues_empty_text() -> None:
    """Пустой текст помечается как слишком короткий."""
    issues = classify_issues("   ")

    assert len(issues) == 1
    assert issues[0].code == CODE_EMPTY_OR_TOO_SHORT
    assert issues[0].blocking is True


def test_classify_issues_too_short_text() -> None:
    """Текст короче минимума считается неполным."""
    issues = classify_issues("Коротко.", min_chars=200)

    assert len(issues) == 1
    assert issues[0].code == CODE_EMPTY_OR_TOO_SHORT


def test_classify_issues_truncated_text() -> None:
    """Явный признак обрыва фиксируется отдельной проблемой."""
    issues = classify_issues(_good_text(), truncated=True)

    assert [issue.code for issue in issues] == [CODE_TRUNCATED]


def test_classify_issues_unsourced_amount() -> None:
    """Неподтверждённая сумма попадает в список проблем."""
    issues = classify_issues(_good_text(), unsourced_amounts=["100 000 руб."])

    assert len(issues) == 1
    assert issues[0].code == CODE_UNSOURCED_AMOUNT
    assert "100 000 руб." in issues[0].message


def test_classify_issues_unsourced_date() -> None:
    """Неподтверждённая дата попадает в список проблем."""
    issues = classify_issues(_good_text(), unsourced_dates=["01.02.2024"])

    assert len(issues) == 1
    assert issues[0].code == CODE_UNSOURCED_DATE
    assert "01.02.2024" in issues[0].message


def test_classify_issues_no_citation() -> None:
    """Отсутствие цитаты фиксируется как блокирующая проблема."""
    issues = classify_issues(_good_text(), has_citation=False)

    assert len(issues) == 1
    assert issues[0].code == CODE_NO_CITATION


async def test_repair_section_no_issues_does_not_call_regenerate() -> None:
    """При отсутствии проблем регенерация не запускается."""
    calls = 0

    async def regenerate(_text: str, _issues: list[RepairIssue], _attempt: int) -> str:
        nonlocal calls
        calls += 1
        return "не должно вызываться"

    outcome = await repair_section("facts", _good_text(), regenerate=regenerate)

    assert outcome.status is RepairStatus.NO_ISSUES
    assert outcome.attempts == 0
    assert calls == 0
    assert outcome.unsolved == []
    assert outcome.resolved == []
    assert outcome.history


async def test_repair_section_regenerate_none() -> None:
    """Без регенерации проблемы возвращаются как REPAIR_UNAVAILABLE."""
    outcome = await repair_section("facts", "коротко", regenerate=None)

    assert outcome.status is RepairStatus.REPAIR_UNAVAILABLE
    assert outcome.attempts == 0
    assert [issue.code for issue in outcome.unsolved] == [CODE_EMPTY_OR_TOO_SHORT]
    assert outcome.history


async def test_repair_section_fixed_on_first_attempt() -> None:
    """Ремонт завершается успешно после первой удачной попытки."""
    calls: list[int] = []

    async def regenerate(text: str, issues: list[RepairIssue], attempt: int) -> str:
        calls.append(attempt)
        assert "коротко" in text
        assert [issue.code for issue in issues] == [CODE_EMPTY_OR_TOO_SHORT]
        return _good_text()

    outcome = await repair_section("facts", "коротко", regenerate=regenerate)

    assert outcome.status is RepairStatus.FIXED
    assert outcome.attempts == 1
    assert calls == [1]
    assert outcome.text == _good_text()
    assert CODE_EMPTY_OR_TOO_SHORT in outcome.resolved
    assert outcome.unsolved == []


async def test_repair_section_fixed_on_second_attempt() -> None:
    """Ремонт может исправить текст на второй попытке."""

    async def regenerate(_text: str, _issues: list[RepairIssue], attempt: int) -> str:
        if attempt == 1:
            return "всё ещё коротко"
        return _good_text()

    outcome = await repair_section("facts", "коротко", regenerate=regenerate)

    assert outcome.status is RepairStatus.FIXED
    assert outcome.attempts == 2
    assert outcome.text == _good_text()
    assert len(outcome.history) >= 2


async def test_repair_section_unfixed_after_two_attempts_exactly() -> None:
    """При неуспехе выполняется ровно 2 попытки, не 3."""
    calls = 0

    async def regenerate(_text: str, _issues: list[RepairIssue], _attempt: int) -> str:
        nonlocal calls
        calls += 1
        return "коротко"

    outcome = await repair_section("facts", "коротко", regenerate=regenerate, max_attempts=2)

    assert outcome.status is RepairStatus.UNFIXED
    assert outcome.attempts == 2
    assert calls == 2
    assert [issue.code for issue in outcome.unsolved] == [CODE_EMPTY_OR_TOO_SHORT]


async def test_repair_section_regenerate_exception_becomes_unfixed() -> None:
    """Исключение регенерации не пробрасывается и фиксируется как REPAIR_ERROR."""

    async def regenerate(_text: str, _issues: list[RepairIssue], _attempt: int) -> str:
        raise RuntimeError("boom")

    outcome = await repair_section("facts", "коротко", regenerate=regenerate)

    assert outcome.status is RepairStatus.UNFIXED
    assert outcome.attempts == 1
    codes = [issue.code for issue in outcome.unsolved]
    assert CODE_EMPTY_OR_TOO_SHORT in codes
    assert CODE_REPAIR_ERROR in codes
    assert outcome.history


async def test_repair_section_max_attempts_capped_to_two() -> None:
    """Лимит попыток жёстко ограничен двумя даже при большем запросе."""
    calls = 0

    async def regenerate(_text: str, _issues: list[RepairIssue], _attempt: int) -> str:
        nonlocal calls
        calls += 1
        return "коротко"

    outcome = await repair_section("facts", "коротко", regenerate=regenerate, max_attempts=5)

    assert outcome.attempts == 2
    assert calls == 2
    assert outcome.status is RepairStatus.UNFIXED


async def test_repair_section_history_is_preserved() -> None:
    """История попыток сохраняет шаги ремонта."""

    async def regenerate(_text: str, _issues: list[RepairIssue], attempt: int) -> str:
        if attempt == 1:
            return "тоже коротко"
        return _good_text()

    outcome = await repair_section("facts", "коротко", regenerate=regenerate)

    assert outcome.history[0].startswith("Попытка 1:")
    assert any("Попытка 2" in line for line in outcome.history)
    assert any("блокирующих проблем не осталось" in line.lower() for line in outcome.history)


async def test_repair_section_uses_present_sources_for_citation_check() -> None:
    """Проверка цитат использует только переданные источники."""

    async def regenerate(_text: str, issues: list[RepairIssue], _attempt: int) -> str:
        assert any(issue.code == CODE_NO_CITATION for issue in issues)
        return _good_text() + " Источник: док. 1."

    outcome = await repair_section(
        "facts",
        _good_text(),
        regenerate=regenerate,
        present_sources=["док. 1"],
    )

    assert outcome.status is RepairStatus.FIXED
    assert outcome.attempts == 1
    assert outcome.unsolved == []


def test_classify_issues_ignores_empty_unsourced_values() -> None:
    """Пустые строки в списках неподтверждённых значений не создают шум."""
    issues = classify_issues(
        _good_text(),
        unsourced_amounts=["", "   "],
        unsourced_dates=[""],
    )

    assert issues == []
