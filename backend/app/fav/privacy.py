"""PII-обезличивание: Model View для LLM, сохранение юридически значимых признаков.

Модель видит обезличенный текст, но суммы, даты, роли и отрицания должны
сохраняться. Это ограничение осознанное: regex-эвристики достаточны для MVP,
но не являются защитой production-уровня.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class PiiKind(StrEnum):
    PERSON = "PERSON"
    PHONE = "PHONE"
    EMAIL = "EMAIL"
    ADDRESS = "ADDRESS"
    PASSPORT = "PASSPORT"
    SNILS = "SNILS"
    INN = "INN"
    CARD = "CARD"
    OTHER = "OTHER"


class PiiHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: PiiKind
    start: int
    end: int
    original: str
    replacement: str


class ModelView(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    hits: list[PiiHit]


# --- Паттерны PII ---------------------------------------------------------

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+\b",
)

# Телефон: +7/8, скобки, пробелы, дефисы. Требуем минимум 10 цифр, чтобы не
# цеплять короткие числа; префикс/разделители снижают риск ложных срабатываний.
_PHONE_RE = re.compile(
    r"(?<!\w)"
    r"(?:\+7|8)"
    r"[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"
    r"(?!\w)",
)

# СНИЛС: 123-456-789 12 или 123-456-789-12
_SNILS_RE = re.compile(r"\b\d{3}-\d{3}-\d{3}[ -]\d{2}\b")

# Паспорт РФ: серия 4 цифры + номер 6 цифр, с пробелом/без.
_PASSPORT_RE = re.compile(r"\b\d{2}\s?\d{2}\s\d{6}\b")

# Номер карты: 16 цифр, допускаем пробелы/дефисы между четверками.
_CARD_RE = re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b")

# ИНН: 10 или 12 цифр. Берём только с явной меткой "ИНН", чтобы не трогать
# обычные числа/идентификаторы, которые по условию должны остаться.
_INN_RE = re.compile(r"\bИНН\s*:?\s*(\d{10}|\d{12})\b", re.IGNORECASE)

# Адрес: фрагмент с маркерами ул./г./д./кв. Эвристика консервативна:
# не забираем длинные числовые группы, чтобы не съесть суммы/даты.
_ADDR_TOKEN_PART = r"(?:[A-Za-zА-Яа-яЁё]{1,30}|[0-9]{1,4}(?:[/-][0-9A-Za-zА-Яа-яЁё]{1,4})?)"  # noqa: S105
_ADDR_MARKER = (
    r"(?:г\.|город|ул\.|улица|просп\.|проспект|пер\.|переулок|"
    r"д\.|дом|кв\.|квартира|корп\.|корпус|стр\.|строение)"
)
_ADDRESS_RE = re.compile(
    rf"\b{_ADDR_MARKER}(?:\s+{_ADDR_TOKEN_PART}){{0,4}}"
    rf"(?:[,\s]+{_ADDR_MARKER}(?:\s+{_ADDR_TOKEN_PART}){{0,4}})*",
    re.IGNORECASE,
)

# ФИО: три слова с заглавной буквы подряд. Эвристика по ТЗ.
# Роли/служебные слова исключаем, чтобы не красить "Истец Иванов Иван ...".
_PERSON_RE = re.compile(
    r"\b[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?"
    r"\s+[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?"
    r"\s+[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\b",
)
_PERSON_DENY_WORDS = frozenset({
    "истец", "истца", "истцу", "истцом", "истце",
    "ответчик", "ответчика", "ответчику", "ответчиком", "ответчике",
    "покупатель", "покупателя", "покупателю", "покупателем", "покупателе",
    "поставщик", "поставщика", "поставщику", "поставщиком", "поставщике",
    "суд", "суда", "суду", "судом", "суде",
    "эксперт", "эксперта", "эксперту", "экспертом", "эксперте",
    "гражданин", "гражданка", "господин", "госпожа",
})

# --- Паттерны для preservation_report -------------------------------------

_AMOUNT_RE = re.compile(
    r"(?<!\d)"
    r"(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+)"
    r"(?:[.,]\d{1,2})?"
    r"(?:\s*(?:руб(?:\.|ля|лей|л[ья])?|₽))?"
    r"(?!\d)",
    re.IGNORECASE,
)

_DATE_RE = re.compile(
    r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b|\b\d{4}[./-]\d{2}[./-]\d{2}\b",
)

_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bне\s+является\b", re.IGNORECASE),
    re.compile(r"\bне\s+был[аоыи]?\b", re.IGNORECASE),
    re.compile(r"\bнет\b", re.IGNORECASE),
    re.compile(r"\bне\b", re.IGNORECASE),
)

_ROLE_PATTERNS: dict[str, re.Pattern[str]] = {
    "истец": re.compile(r"\bист(?:ец|ца|цом|цу|це)\b", re.IGNORECASE),
    "ответчик": re.compile(r"\bответчик(?:а|у|ом|е|и|ов|ам|ами|ах)?\b", re.IGNORECASE),
    "покупатель": re.compile(r"\bпокупател(?:ь|я|ю|ем|е|и|ей|ям|ями|ях)\b", re.IGNORECASE),
    "поставщик": re.compile(r"\bпоставщик(?:а|у|ом|е|и|ов|ам|ами|ах)?\b", re.IGNORECASE),
    "суд": re.compile(r"\bсуд(?:а|у|ом|е|ы|ов|ам|ами|ах|ь[яеиюёй])?\b", re.IGNORECASE),
    "эксперт": re.compile(r"\bэксперт(?:а|у|ом|е|ы|ов|ам|ами|ах)?\b", re.IGNORECASE),
}


class _Match:
    __slots__ = ("kind", "start", "end", "original", "group_start", "group_end")

    def __init__(
        self,
        kind: PiiKind,
        start: int,
        end: int,
        original: str,
        group_start: int | None = None,
        group_end: int | None = None,
    ) -> None:
        self.kind = kind
        self.start = start
        self.end = end
        self.original = original
        self.group_start = group_start if group_start is not None else start
        self.group_end = group_end if group_end is not None else end


def _collect_matches(text: str) -> list[_Match]:
    matches: list[_Match] = []

    for m in _EMAIL_RE.finditer(text):
        matches.append(_Match(PiiKind.EMAIL, m.start(), m.end(), m.group(0)))

    for m in _PHONE_RE.finditer(text):
        matches.append(_Match(PiiKind.PHONE, m.start(), m.end(), m.group(0)))

    for m in _SNILS_RE.finditer(text):
        matches.append(_Match(PiiKind.SNILS, m.start(), m.end(), m.group(0)))

    for m in _PASSPORT_RE.finditer(text):
        matches.append(_Match(PiiKind.PASSPORT, m.start(), m.end(), m.group(0)))

    for m in _CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) == 16:
            matches.append(_Match(PiiKind.CARD, m.start(), m.end(), m.group(0)))

    for m in _INN_RE.finditer(text):
        # Заменяем только цифры ИНН, метка "ИНН" остаётся в тексте как контекст.
        gs, ge = m.start(1), m.end(1)
        matches.append(_Match(PiiKind.INN, gs, ge, m.group(1), gs, ge))

    for m in _ADDRESS_RE.finditer(text):
        raw = m.group(0).rstrip(" ,.;")
        if raw:
            matches.append(_Match(PiiKind.ADDRESS, m.start(), m.start() + len(raw), raw))

    pos = 0
    while True:
        pm = _PERSON_RE.search(text, pos)
        if pm is None:
            break
        parts = re.findall(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)?", pm.group(0))
        lower_parts = {w.lower() for w in parts}
        if lower_parts & _PERSON_DENY_WORDS:
            pos = pm.start() + 1
            continue
        # Третий компонент ФИО в русских текстах обычно отчество.
        # Учитываем падежные окончания, чтобы не терять ФИО в косвенных падежах.
        third = parts[2].lower() if len(parts) >= 3 else ""
        if not re.search(
            r"(?:ович|овича|овичу|овичем|овиче|"
            r"евич|евича|евичу|евичем|евиче|"
            r"ич|ича|ичу|ичем|иче|"
            r"овна|овны|овне|овну|овной|"
            r"евна|евны|евне|евну|евной|"
            r"ична|ичны|ичне|ичну|ичной|"
            r"инична|иничны|иничне|иничну|иничной)$",
            third,
        ):
            pos = pm.start() + 1
            continue
        matches.append(_Match(PiiKind.PERSON, pm.start(), pm.end(), pm.group(0)))
        pos = pm.end()

    return matches


def _resolve_overlaps(matches: list[_Match]) -> list[_Match]:
    # При пересечении оставляем более длинное совпадение; при равенстве - более раннее.
    ordered = sorted(matches, key=lambda m: (m.group_start, -(m.group_end - m.group_start)))
    resolved: list[_Match] = []
    last_end = -1
    for m in ordered:
        if m.group_start < last_end:
            continue
        resolved.append(m)
        last_end = m.group_end
    return resolved


def redact(text: str) -> ModelView:
    matches = _resolve_overlaps(_collect_matches(text))

    counters: dict[PiiKind, int] = {}
    value_labels: dict[tuple[PiiKind, str], str] = {}
    hits: list[PiiHit] = []

    # Сначала назначаем метки в порядке появления, чтобы нумерация была стабильной.
    for m in matches:
        key = (m.kind, m.original)
        label = value_labels.get(key)
        if label is None:
            counters[m.kind] = counters.get(m.kind, 0) + 1
            label = f"[{m.kind.value}_{counters[m.kind]}]"
            value_labels[key] = label
        hits.append(
            PiiHit(
                kind=m.kind,
                start=m.group_start,
                end=m.group_end,
                original=m.original,
                replacement=label,
            )
        )

    # Замена справа налево, чтобы смещения не ломали позиции исходных hits.
    redacted = text
    for hit in sorted(hits, key=lambda h: h.start, reverse=True):
        redacted = redacted[: hit.start] + hit.replacement + redacted[hit.end :]

    return ModelView(text=redacted, hits=hits)


def restore(view: ModelView) -> str:
    # Восстановление по меткам; одинаковая метка может встречаться несколько раз.
    text = view.text
    seen: set[str] = set()
    for hit in sorted(view.hits, key=lambda h: len(h.replacement), reverse=True):
        if hit.replacement in seen:
            continue
        text = text.replace(hit.replacement, hit.original)
        seen.add(hit.replacement)
    return text


def _amounts_present(original: str, view_text: str) -> bool:
    # Проверяем, что каждая сумма из original сохранилась. Нормализуем пробелы.
    def norm(s: str) -> str:
        return re.sub(r"[\s\u00a0]", "", s).lower()

    view_norm = norm(view_text)
    for m in _AMOUNT_RE.finditer(original):
        raw = m.group(0)
        digits = re.sub(r"\D", "", raw)
        if len(digits) < 4 and "руб" not in raw.lower() and "₽" not in raw:
            continue
        if norm(raw) not in view_norm:
            return False
    return True


def _dates_present(original: str, view_text: str) -> bool:
    return all(m.group(0) in view_text for m in _DATE_RE.finditer(original))


def _negations_present(original: str, view_text: str) -> bool:
    # Если в original есть хоть один паттерн класса, в view должен остаться
    # паттерн того же класса.
    for pat in _NEGATION_PATTERNS:
        if pat.search(original) and not pat.search(view_text):
            return False
    return True


def _roles_present(original: str, view_text: str) -> bool:
    for pat in _ROLE_PATTERNS.values():
        if pat.search(original) and not pat.search(view_text):
            return False
    return True


def preservation_report(original: str, view: ModelView) -> dict[str, bool]:
    return {
        "amounts": _amounts_present(original, view.text),
        "dates": _dates_present(original, view.text),
        "negations": _negations_present(original, view.text),
        "roles": _roles_present(original, view.text),
    }
