"""Целевые вопросы по семантическим пробелам.

Проверка не может вывести из текста дату подачи, наличие экспертизы или
выбор правового режима — их можно только спросить. Здесь каждая находка
превращается в вопрос; ответ человека станет фактом с источником «ввод
судьи».

Тип ответа задаётся явно (`input_type`), чтобы интерфейс показал не кнопки
с вариантами, а поле даты или число. Проверка ответа — на сервере: дата
«31.02.2024» не должна попасть в проект только потому, что браузер её
пропустил.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

#: Виды поля ответа. «choice» — готовые варианты, остальные — свободный ввод.
INPUT_CHOICE = "choice"
INPUT_TEXT = "text"
INPUT_DATE = "date"
INPUT_NUMBER = "number"


class GapAnswerError(ValueError):
    """Ответ не подходит по типу или формату."""


@dataclass(frozen=True)
class SemanticGap:
    gap_id: str
    kind: str  # filing_date | expertise | qualification | evidence | procedure
    question: str
    reason: str
    options: list[str] = field(default_factory=list)
    blocking: bool = False
    source_hint: str = ""
    #: Что показать разметчику: choice / text / date / number.
    input_type: str = INPUT_CHOICE
    #: Подсказка внутри поля ввода.
    placeholder: str = ""


@dataclass(frozen=True)
class JudgeFact:
    """Ответ судьи — факт с источником, а не догадка модели."""

    gap_id: str
    kind: str
    value: str
    source: str = "ввод судьи"


def parse_gap_date(value: str) -> date | None:
    """Разобрать дату из ответа: ДД.ММ.ГГГГ или ГГГГ-ММ-ДД.

    Возвращает None, если строка не дата. Ноль вместо исключения нужен
    вызывающему коду: отсутствие даты — не ошибка формата, а «не указана».
    """
    text = " ".join(str(value or "").split())
    if not text:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


_DATE_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{4}$|^\d{4}-\d{2}-\d{2}$")
_NUMBER_RE = re.compile(r"^\d[\d\s\u00a0]*(?:[.,]\d{1,2})?$")


def validate_answer(gap: SemanticGap, value: str) -> str:
    """Проверить ответ и вернуть его в каноническом виде.

    Канонический вид — то, что попадёт в текст проекта и в источник
    «ввод судьи»: дата «15.10.2024», число без разрядов, текст без
    управляющих символов.
    """
    text = " ".join(str(value or "").split())
    if not text:
        raise GapAnswerError("Ответ пустой")

    if gap.input_type == INPUT_CHOICE:
        if gap.options and text not in gap.options:
            options = "; ".join(gap.options)
            raise GapAnswerError(f"Выберите один из вариантов: {options}")
        return text

    if gap.input_type == INPUT_DATE:
        if not _DATE_RE.match(text):
            raise GapAnswerError("Дата должна быть в формате ДД.ММ.ГГГГ")
        parsed = parse_gap_date(text)
        if parsed is None:
            raise GapAnswerError("Такой даты не существует")
        return parsed.strftime("%d.%m.%Y")

    if gap.input_type == INPUT_NUMBER:
        if not _NUMBER_RE.match(text):
            raise GapAnswerError("Введите число, например 100000 или 100 000,50")
        integer, _, fraction = text.replace("\u00a0", " ").partition(",")
        if not fraction:
            integer, _, fraction = text.replace("\u00a0", " ").partition(".")
        digits = re.sub(r"[^\d]", "", integer)
        if not digits:
            raise GapAnswerError("Введите число")
        return f"{digits},{fraction}" if fraction else digits

    if len(text) < 2:
        raise GapAnswerError("Слишком короткий ответ")
    if len(text) > 2000:
        raise GapAnswerError("Ответ длиннее 2000 знаков")
    # Управляющие символы в судебный акт не попадают: они ломают
    # вёрстку и мешают сверке с источниками.
    if any(ord(char) < 9 for char in text):
        raise GapAnswerError("Ответ содержит недопустимые символы")
    return text


def apply_answers(
    gaps: list[SemanticGap], answers: dict[str, str]
) -> tuple[list[SemanticGap], list[JudgeFact]]:
    """Разделить вопросы на закрытые и открытые, собрать факты."""
    remaining: list[SemanticGap] = []
    facts: list[JudgeFact] = []
    for gap in gaps:
        answer = str(answers.get(gap.gap_id) or "").strip()
        if answer:
            facts.append(JudgeFact(gap.gap_id, gap.kind, answer))
        else:
            remaining.append(gap)
    return remaining, facts


def _has(issues: list[dict[str, Any]], needle: str) -> bool:
    return any(needle in str(item.get("reason") or "").lower() for item in issues)


def find_gaps(issues: list[dict[str, Any]], claim_text: str = "") -> list[SemanticGap]:
    """Сформировать вопросы из замечаний проверки.

    Один пробел — один вопрос. Повторы не создаются: если даты подачи нет,
    мы спросим её один раз, даже если давность проверялась трижды.
    """
    gaps: list[SemanticGap] = []
    if _has(issues, "дата подачи") or _has(issues, "невозможно проверить"):
        gaps.append(
            SemanticGap(
                gap_id="filing_date",
                kind="filing_date",
                question="Дата обращения в суд (подачи иска)?",
                reason="Без неё нельзя проверить исковую давность и процессуальные сроки.",
                options=[],
                blocking=True,
                source_hint="карточка дела / штамп суда / дата на иске",
                input_type=INPUT_DATE,
                placeholder="ДД.ММ.ГГГГ",
            )
        )
    if _has(issues, "экспертиз") or _has(issues, "оценк") or _has(issues, "ущерб"):
        gaps.append(
            SemanticGap(
                gap_id="expertise",
                kind="expertise",
                question="Есть ли независимая/судебная экспертиза или отчёт об оценке?",
                reason="Оценка ущерба без подтверждающего документа не проверяется.",
                options=["Есть, приложить", "Нет, запросить", "Не требуется"],
                blocking=False,
                source_hint="заключение экспертизы / отчёт об оценке",
            )
        )
    if _has(issues, "квалификац") or _has(issues, "зпп") or _has(issues, "предпринимател"):
        gaps.append(
            SemanticGap(
                gap_id="qualification",
                kind="qualification",
                question="Какой правовой режим применяется к спору?",
                reason="От выбора нормы зависит пошлина, сроки и объём взыскания.",
                options=["ЗПП", "ГК РФ", "ТК РФ", "ЖК РФ", "АПК РФ"],
                blocking=True,
                source_hint="статус истца, предмет договора, цель использования",
            )
        )
    if _has(issues, "претензи") or _has(issues, "досудеб"):
        gaps.append(
            SemanticGap(
                gap_id="pretrial",
                kind="procedure",
                question="Соблюдён ли досудебный порядок?",
                reason="В тексте есть ссылка на претензию, но подтверждения нет.",
                options=["Соблюдён, приложить доказательство", "Не соблюдён", "Не обязателен"],
                blocking=False,
                source_hint="квитанция / опись вложения / отказ страховщика",
            )
        )
    seen: set[str] = set()
    unique = []
    for gap in gaps:
        if gap.gap_id in seen:
            continue
        seen.add(gap.gap_id)
        unique.append(gap)
    return unique
