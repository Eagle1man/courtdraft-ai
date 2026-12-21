"""Консервативный детектор персональных данных.

Regex здесь — не гарантия production-защиты, а первый фильтр для локального
предпросмотра. Поэтому детектор намеренно предпочитает пропуск спорного
совпадения ложному срабатыванию, а итоговое решение остаётся за человеком.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable, Iterable

from .checksums import inn_is_valid, luhn_is_valid, snils_is_valid
from .models import Detection, MaskingPolicy

_NAME_TOKEN = r"[А-ЯЁA-Z][а-яёa-z]+(?:-[А-ЯЁA-Z][а-яёa-z]+)*"  # noqa: S105
_PATRONYMIC = (
    r"(?:ович|евич|инич|ич|овна|евна|ична|инична)"
    r"(?:а|у|ом|ем|ой|ою|ы|е)?"
)
_PERSON = re.compile(
    rf"(?=(?<![\w])({_NAME_TOKEN}\s+{_NAME_TOKEN}\s+{_NAME_TOKEN})(?![\w]))"
)
_PATRONYMIC_TAIL = re.compile(rf"(?:{_PATRONYMIC})$", re.IGNORECASE)
_SHORT_PERSON = re.compile(
    rf"(?=(?<![\w])({_NAME_TOKEN}\s+{_NAME_TOKEN})(?![\w]))"
)
_SURNAME_TAIL = re.compile(
    r"(?:ов|ев|ёв|ин|ын|ий|ая|яя|ое|ые|ова|ева|ёва|ина|ына|ский|ская|ской|"
    r"ко|ук|юк|ого|ому|ом|ым|им|ыми|ых|ой|ою)"
    r"(?:а|у|ом|ем|ой|ою|ым|им|ыми|ых|ы|е|и|я|ю)?$",
    re.IGNORECASE,
)
_INITIALS = r"[А-ЯЁ]\.(?:\s*[А-ЯЁ]\.)?"
_INITIALS_NAME = re.compile(
    rf"(?<![\w])(?:({_NAME_TOKEN})\s+{_INITIALS}|{_INITIALS}\s+({_NAME_TOKEN}))(?![\w])"
)

_PHONE = re.compile(
    r"(?<![\d+])(?:\+[^\d]{0,2}7?|8)[^\d]{0,3}\d{3}[^\d]{0,3}\d{3}"
    r"[^\d]{0,3}\d{2}[^\d]{0,3}\d{2}(?!\d)"
)
_EMAIL = re.compile(r"(?i)(?<![\w.+-])[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_DATE = r"\d{1,2}[./-]\d{1,2}[./-]\d{4}"
#: Дата рождения, запись «слово → дата». Голого слова «дата» здесь нет:
#: «Дата: 10.09.2024» — это дата документа, и превращать её в дату
#: рождения нельзя, иначе из документа исчезают все даты подряд.
_BIRTH_DATE_PREFIX = re.compile(
    rf"(?i)(?:(?:дата\s+)?рождения|д\.\s*р\.|nata|pata|родил(?:ся|ась|ись))"
    rf"\s*[:№-]?\s*({_DATE})"
)
#: Дата рождения, запись «дата → слово»: «14.05.1987 года рождения»,
#: «03.09.1980 г.р.». Без этого варианта настоящие даты рождения
#: оставались в тексте открытыми.
_BIRTH_DATE_SUFFIX = re.compile(
    rf"(?i)({_DATE}\s*(?:года\s+)?(?:рождения|г\.\s*р\.?))"
)
_PASSPORT = re.compile(
    r"(?i)(?:паспорт(?:\s+гражданина)?|паспортные\s+данные)\s*[:№-]?\s*"
    # Серия и номер встречаются в трёх записях: 4510 123456, 4510123456
    # и 45 10 123456 — последнюю форма даёт часть выгрузок, и без неё
    # номер оставался в тексте открытым.
    r"(\d{4}[\s-]?\d{6}|\d{6}[\s-]?\d{4}|\d{2}[\s-]?\d{2}[\s-]?\d{6})"
)
_SNILS = re.compile(r"(?i)(?:снилс)\s*[:№-]?\s*(\d{3}[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{2})")
_INN = re.compile(r"(?i)(?:инн)\s*[:№-]?\s*(\d{10}|\d{12})(?!\d)")
_BANK_ACCOUNT = re.compile(
    r"(?i)(?:р/?с|расчёт(?:ный)?\s+сч[её]т|сч[её]т)\s*[:№-]?\s*(\d{20})(?!\d)"
)
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)")
_CASE_NUMBER = re.compile(
    r"(?i)(?:дело|№\s+дела)\s*№?\s*([А-ЯЁA-Z0-9-]+/\d{4}(?:/[А-ЯЁA-Z0-9-]+)?)"
)
_RPO = re.compile(r"(?i)(?:РПО|PMO)\s*(?:№)?\s*\)?\s*:?\s*\d{12,20}")
_CITY = (
    r"(?:г\.|город)[ \t]*[А-ЯЁA-Z][а-яё-]+"
    r"(?:[ \t]+[А-ЯЁA-Z][а-яё-]+){0,3}"
)
_STREET = (
    r"(?:ул\.|yn\.|улица|просп\.|проспект|пер\.|переулок|пл\.|площадь|"
    r"ш\.|шоссе|наб\.|набережная)[ \t]*[А-ЯЁA-Z0-9][А-ЯЁA-Zа-яё0-9-]+"
    r"(?:[ \t]+[А-ЯЁA-Zа-яё0-9-]+){0,4}"
)
_HOUSE = r"(?:д\.|дом|стр\.|строение)[ \t]*\d+[А-ЯЁA-Zа-яё]?(?:/\d+)?"
_FLAT = r"(?:кв\.|KB\.|квартира|офис|помещение)[ \t]*\d+[А-ЯЁA-Zа-яё]?"
_ADDRESS = re.compile(
    rf"(?i)(?<!\w)(?:{_CITY}|{_STREET})"
    rf"(?:[ \t]*,[ \t]*{_STREET})?"
    rf"(?:[ \t]*,[ \t]*{_HOUSE})?"
    rf"(?:[ \t]*,[ \t]*{_FLAT})?"
)

_CATEGORY_LABELS = {
    "person": "ФИО",
    "phone": "ТЕЛЕФОН",
    "email": "EMAIL",
    "address": "АДРЕС",
    "birth_date": "ДАТА_РОЖДЕНИЯ",
    "passport": "ПАСПОРТ",
    "snils": "СНИЛС",
    "inn": "ИНН",
    "bank_account": "СЧЁТ",
    "card": "КАРТА",
    "case_number": "ДЕЛО",
    "rpo": "РПО",
}

#: Категории, у которых можно проверить контрольную сумму. У паспорта,
#: счёта и РПО такой проверки нет — для них поведение прежнее.
_CHECKSUM_VALIDATORS: dict[str, Callable[[str], bool | None]] = {
    "snils": snils_is_valid,
    "inn": inn_is_valid,
    "card": luhn_is_valid,
}

#: Неверная контрольная сумма означает не «это не ПДн», а «это кандидат».
#: Совпадение остаётся в предпросмотре, но с низкой уверенностью: решает
#: человек, а не детектор.
_CHECKSUM_MISMATCH_CONFIDENCE = 0.45


def fingerprint(value: str, secret: str) -> str:
    """Необратимый отпечаток: одинаковое PII получает одинаковый токен."""
    digest = hmac.new(secret.encode("utf-8"), value.encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:12]


def token_label(category: str) -> str:
    return _CATEGORY_LABELS.get(category, category.upper())


def _looks_like_person(value: str) -> bool:
    parts = value.split()
    return len(parts) == 3 and _PATRONYMIC_TAIL.search(parts[-1]) is not None


def _looks_like_short_person(value: str) -> bool:
    parts = value.split()
    return len(parts) == 2 and _SURNAME_TAIL.search(parts[0]) is not None


def _initials_name_surname(match: re.Match[str]) -> str:
    return match.group(1) or match.group(2)


def _dedupe_overlaps(items: Iterable[Detection]) -> list[Detection]:
    """Оставить только непересекающиеся совпадения.

    При пересечении выигрывает более длинное и уверенное совпадение: например,
    «дата рождения 01.02.1990» важнее отдельной даты внутри неё.
    """

    ordered = sorted(
        items,
        key=lambda item: (item.start, -(item.end - item.start), -item.confidence),
    )
    selected: list[Detection] = []
    for item in ordered:
        if any(not (item.end <= other.start or item.start >= other.end) for other in selected):
            continue
        selected.append(item)
    return selected


def detect(
    text: str,
    *,
    policy: MaskingPolicy | None = None,
    known_names: Iterable[str] = (),
    secret: str = "change-me-in-production",  # noqa: S107
) -> tuple[Detection, ...]:
    """Найти PII. Сырые значения возвращаются только внутри памяти процесса."""

    active = policy or MaskingPolicy()
    found: list[Detection] = []

    if active.enabled("person"):
        for match in _PERSON.finditer(text):
            value = match.group(1)
            if _looks_like_person(value):
                found.append(
                    Detection("person", value, match.start(1), match.end(1), 0.92)
                )
        for match in _SHORT_PERSON.finditer(text):
            value = match.group(1)
            if _looks_like_short_person(value):
                found.append(
                    Detection("person", value, match.start(1), match.end(1), 0.88)
                )
        for match in _INITIALS_NAME.finditer(text):
            surname = _initials_name_surname(match)
            if _SURNAME_TAIL.search(surname):
                found.append(
                    Detection("person", match.group(0), match.start(), match.end(), 0.9)
                )
        if active.mask_known_names:
            for raw_name in known_names:
                name = raw_name.strip()
                if len(name.split()) < 2:
                    continue
                name_pattern = rf"(?<![\w]){re.escape(name)}(?![\w])"
                for match in re.finditer(name_pattern, text, flags=re.IGNORECASE):
                    found.append(
                        Detection("person", match.group(0), match.start(), match.end(), 0.99)
                    )

    patterns: tuple[tuple[str, re.Pattern[str], float], ...] = (
        ("birth_date", _BIRTH_DATE_PREFIX, 0.99),
        ("birth_date", _BIRTH_DATE_SUFFIX, 0.99),
        ("passport", _PASSPORT, 0.99),
        ("snils", _SNILS, 0.99),
        ("inn", _INN, 0.98),
        ("bank_account", _BANK_ACCOUNT, 0.99),
        ("email", _EMAIL, 0.99),
        ("phone", _PHONE, 0.96),
        ("card", _CARD, 0.93),
        ("case_number", _CASE_NUMBER, 0.9),
        ("rpo", _RPO, 0.99),
        ("address", _ADDRESS, 0.82),
    )
    for category, pattern, confidence in patterns:
        if not active.enabled(category):
            continue
        validator = _CHECKSUM_VALIDATORS.get(category)
        for match in pattern.finditer(text):
            value = match.group(0)
            score = confidence
            if validator is not None and validator(value) is False:
                score = _CHECKSUM_MISMATCH_CONFIDENCE
            # У идентификаторов оставляем в маске и подпись, и значение:
            # так в документе видно, что именно скрыто.
            found.append(Detection(category, value, match.start(), match.end(), score))

    return tuple(_dedupe_overlaps(found))
