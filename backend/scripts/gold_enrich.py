"""Перенос сведений из комментария разметчика в поля Gold.

Юрист описывал факт словами: «госпошлина», «проценты по 395 ГК»,
«частично возвратил 50 000». Эти слова содержат и тип, и сумму. Скрипт
аккуратно переносит их в `fact_type` и `amount`, не трогая уже заполненные
поля и сохраняя исходный комментарий в `note`.

Почему тип определяется по тексту факта, а не по комментарию. Комментарий
разметчика часто пуст или повторяет цитату; тип же обязан описывать сам
факт. Поэтому основной источник — `span.quote`, комментарий — запасной.

Правило: если тип уже указан разметчиком — он не переопределяется, кроме
явного `--force` (после ручного просмотра таблицы типов).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from collections import Counter
from datetime import date
from pathlib import Path

DEFAULT_MARK = "тип не указан разметчиком, проставлено значение по умолчанию"
UNRESOLVED_MARK = "тип не определён по комментарию"
AUTO_MARK = "тип уточнён автоматически"

# Порядок групп задаёт приоритет: первое совпадение выигрывает. Порядок
# выверен по конфликтам реального дела — «копия платёжного поручения» это
# документ, а «уплатил по платёжному поручению» уже оплата.
TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # «Задолженность» раньше «договора»: «основной долг по договору займа»
    # описывает сумму долга, а не сделку.
    ("задолженность", ("долг", "задолженност")),
    # «Возврат» без уточнения формы ловил бы обязательство «возвратить
    # сумму займа» и превращал условие договора в платёж. Поэтому только
    # совершённые формы и явное «частичный возврат».
    (
        "оплата",
        (
            "госпошлин", "платёжн", "платежн", "чек-ордер", "уплат", "оплачен",
            "возвратил", "возвращен", "частичный возврат", "возврат:",
            "поступлен", "списан", "перечисл",
        ),
    ),
    ("договор", ("договор", "займ", "расписк", "соглашени")),
    ("ущерб", ("процент", "395 гк", "неустойк", "убыт", "ущерб", "период начисления")),
    ("поставка", ("постав", "передач", "товар")),
    ("заседание", ("заседани", "слушан")),
    ("судебный акт", ("решение суда", "определени", "постановлени")),
)

# Норма права — правовое основание, а не событие дела. Отдельный тип нужен
# затем, чтобы такие строки не смешивались с фактами при обучении.
# «Гражданского кодекса Российской Федерации» — та же норма, записанная
# словами, поэтому шаблон покрывает и полное название.
NORM_RE = re.compile(
    r"\b(?:гк|гпк|ук|упк|кас|тк|нк)\s*рф|\bст\.\s*\d|\bстать[яи]\b"
    r"|\bкодекса российской федерации"
)
# Опись приложений: номер страницы стоит между разделителями —
# «2 | Копия договора … | 2». Одиночный «|» в смете под это не попадает.
ATTACHMENT_RE = re.compile(
    r"\bкопи[яи]\b|\bприложени|\bопись\b|\bзаказное письмо\b|\bрпо\b"
)
PAGE_MARK_RE = re.compile(r"^\s*\d{1,3}\s*\||\|\s*\d{1,3}(?:\s*[–-]\s*\d{1,3})?\s*$")
DATE_RE = re.compile(r"\b\d{1,2}[.]\d{1,2}[.]\d{2,4}\b|\b\d{1,2}\s+[а-яё]+\s+\d{4}")
# Действие, у которого есть дата, — процессуальный шаг, а не документ:
# «18.02.2025 — претензия вручена ответчику».
ACTION_RE = re.compile(r"направ|вруч|пода[нл]|предъяв|изготовл|оглаш")
DEADLINE_RE = re.compile(r"\bсрок|\bпросрочк|\bпросрочен")
# Строка описи «№ 7 от 10.02.2025 с доказательством вручения» описывает
# приложение; без этого шаблона её перехватывает правило о действиях.
LISTED_ITEM_RE = re.compile(r"^\s*№\s*\d")

MONEY_RE = re.compile(r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2}")
#: Дата с полным годом. «10.02.24» не берём: непонятно, 1924 или 2024.
FULL_DATE_RE = re.compile(r"\b\d{1,2}[.]\d{1,2}[.]\d{4}\b")
DATE_MARK = "дата взята из текста факта"

def classify(text: str) -> str | None:
    """Тип факта по его тексту; None — определить нельзя.

    Возвращает None там, где тип не следует из текста. Догадка хуже
    пропуска: неверный тип в Gold отравит обучение и оценку.
    """
    lowered = text.lower()
    # «Проценты по 395 ГК» — денежное требование; относим к ущербу, а не
    # к нормам: для расчёта цены иска важен именно тип требования.
    if "395" in lowered and "гк" in lowered:
        return "ущерб"
    if NORM_RE.search(lowered):
        return "норма права"
    # Опись приложений: номер страницы в начале или в конце строки. Проверка
    # идёт первой, иначе «Копия чека-ордера» уйдёт в оплату, а «№ 7 … с
    # доказательством вручения | 2» — в процессуальные действия.
    if PAGE_MARK_RE.search(text):
        return "документ"
    if LISTED_ITEM_RE.match(text) and "доказательств" in lowered:
        return "документ"
    if ACTION_RE.search(lowered) and DATE_RE.search(lowered):
        return "процессуальное действие"
    if ATTACHMENT_RE.search(lowered):
        return "документ"
    for name, keywords in TYPE_RULES:
        if any(keyword in lowered for keyword in keywords):
            return name
    if DEADLINE_RE.search(lowered):
        return "срок"
    return None


def extract_amount(text: str) -> float | None:
    """Сумма из текста; даты и номера не считаются суммой.

    «50 000,00 руб.» — сумма. «05.09.2024» — дата, и подставлять её в
    amount нельзя: это исказит метрику по суммам.
    """
    for match in MONEY_RE.finditer(text):
        raw = match.group(0)
        tail = text[match.end() : match.end() + 8].lower()
        has_currency = re.search(r"руб|коп|₽|тыс", tail) is not None
        has_grouping = " " in raw or "\u00a0" in raw
        if not (has_currency or has_grouping):
            continue
        if re.fullmatch(r"\d{1,2}[.]\d{1,2}(?:[.]\d{2,4})?", raw.strip()):
            continue
        cleaned = raw.replace(" ", "").replace("\u00a0", "").replace(",", ".")
        cleaned = re.sub(r"[^\d.]", "", cleaned)
        try:
            return float(cleaned)
        except ValueError:
            continue
    return None


AUTO_NOTE_RE = re.compile(rf"{AUTO_MARK} \(было: [^)]*\)\s*\|?\s*")


def _clean_note(note: str) -> str:
    cleaned = note.replace(f" | {DEFAULT_MARK}", "").replace(DEFAULT_MARK, "")
    cleaned = cleaned.replace(f" | {UNRESOLVED_MARK}", "").replace(UNRESOLVED_MARK, "")
    cleaned = cleaned.replace(f" | {DATE_MARK}", "").replace(DATE_MARK, "")
    cleaned = AUTO_NOTE_RE.sub("", cleaned)
    return cleaned.strip(" |")


def _to_date(value: str) -> date | None:
    """ДД.ММ.ГГГГ → date; неоднозначное — None."""
    try:
        day, month, year = (int(part) for part in value.split("."))
    except ValueError:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def fill_date(row: dict[str, object]) -> str | None:
    """Дата из текста факта, если она там ровно одна.

    Две даты в цитате — это период («с 11.08.2024 по 05.03.2025») или
    перечисление; выбрать одну значит соврать. Такие карточки остаются
    разметчику.
    """
    if str(row.get("date_text") or "").strip():
        return None
    found = sorted(set(FULL_DATE_RE.findall(_quote(row))))
    if len(found) != 1:
        return None
    value = found[0]
    row["date_text"] = value
    parsed = _to_date(value)
    if parsed is not None:
        row["fact_date"] = parsed.isoformat()
    return value


def _quote(row: dict[str, object]) -> str:
    span = row.get("span")
    if isinstance(span, dict):
        value = span.get("quote")
        if isinstance(value, str):
            return value
    return ""


def enrich_row(
    row: dict[str, object], *, force: bool = False, dates_only: bool = False
) -> tuple[dict[str, object], list[str]]:
    """Дополнить одну запись. Возвращает запись и список изменений.

    `force` переразмечает тип по тексту факта даже там, где тип уже стоит.
    Применяется после того, как человек просмотрел таблицу: автоматика не
    должна молча затирать осознанный выбор.

    `dates_only` заполняет только даты. Нужен, когда правка касается дат, а
    тип и сумма уже решены разметчиком: «иное» — это тоже решение, и
    переписывать его нельзя.
    """
    changes: list[str] = []
    note = str(row.get("note") or "")
    fact_type = str(row.get("fact_type") or "").strip()
    defaulted = DEFAULT_MARK in note
    unresolved = UNRESOLVED_MARK in note
    note_clean = _clean_note(note)

    if dates_only:
        if fill_date(row) is not None:
            note_clean = f"{note_clean} | {DATE_MARK}".strip(" |")
            changes.append(f"date={row['date_text']}")
        row["note"] = note_clean
        return row, changes

    # Текст факта — первичный источник. Комментарий разметчика часто
    # повторяет цитату или содержит рассуждение («расписка подтверждающая
    # факт задолженности»), которое подменяет тип самого факта.
    source = _quote(row).strip()
    guessed = classify(source) if source else None
    if guessed is None and note_clean:
        guessed = classify(note_clean)
    needs_type = force or not fact_type or fact_type == "иное" or defaulted or unresolved

    if needs_type and guessed is not None and guessed != fact_type:
        if fact_type and fact_type != "иное":
            note_clean = f"{AUTO_MARK} (было: {fact_type}) | {note_clean}".strip(" |")
        row["fact_type"] = guessed
        changes.append(f"type={guessed}")
    elif (defaulted or unresolved) and guessed is None:
        row["fact_type"] = "иное"
        note_clean = f"{UNRESOLVED_MARK} | {note_clean}".strip(" |")

    row["note"] = note_clean

    if row.get("amount") is None and note_clean:
        amount = extract_amount(note_clean)
        if amount is None:
            amount = extract_amount(_quote(row))
        if amount is not None:
            row["amount"] = amount
            changes.append(f"amount={amount}")

    if fill_date(row) is not None:
        note_clean = f"{note_clean} | {DATE_MARK}".strip(" |")
        changes.append(f"date={row['date_text']}")

    row["note"] = note_clean
    return row, changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Дополнить Gold из комментариев")
    parser.add_argument("--gold", required=True, help="Путь к gold.jsonl")
    parser.add_argument("--dry-run", action="store_true", help="Только показать")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Переразметить тип по тексту факта, даже если тип уже стоит",
    )
    parser.add_argument(
        "--dates-only",
        action="store_true",
        help="Заполнить только даты, не трогая тип и сумму",
    )
    args = parser.parse_args(argv)

    path = Path(args.gold)
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    changed = 0
    unresolved = 0
    for row in rows:
        was_defaulted = DEFAULT_MARK in str(row.get("note", "")) or (
            str(row.get("fact_type") or "") in ("", "иное")
        )
        _, changes = enrich_row(row, force=args.force, dates_only=args.dates_only)
        if changes:
            changed += 1
            print(f"{row.get('gold_id')}: {', '.join(changes)}")
        elif was_defaulted:
            unresolved += 1

    if not args.dry_run and changed:
        backup = path.with_suffix(".jsonl.bak")
        if not backup.exists():
            shutil.copyfile(path, backup)
        path.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in rows) + "\n",
            encoding="utf-8",
        )
    counts = Counter(str(row.get("fact_type") or "—") for row in rows)
    print("типы: " + ", ".join(f"{name}={count}" for name, count in counts.most_common()))
    print(f"дополнено: {changed}, без изменений (тип остался иное): {unresolved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
