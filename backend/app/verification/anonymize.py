"""Деперсонализация текста судебного акта перед сохранением.

Зачем. Решения, выгруженные с СудАкта, содержат ФИО, адреса, паспорта,
ИНН/СНИЛС и контакты. Хранить это «как есть» нельзя: обработка персональных
данных требует основания по 152-ФЗ, и «потом почистим» — не основание,
потому что копия уже лежит на диске.

Принципы:

1. **До сохранения, а не после.** Коллектор вызывает `anonymize` и пишет на
   диск уже результат; сырой текст живёт только в памяти.
2. **Детерминированно.** Один и тот же текст даёт один и тот же результат,
   а одно и то же лицо — один и тот же плейсхолдер (`[ФИО-1]`), иначе
   проверка «кто кому что поставил» в документе разваливается.
3. **Проверяемо.** После чистки детекторы прогоняются повторно
   (`find_leaks`), и коллектор отказывается писать файл, если что-то
   осталось. Молчаливая утечка опаснее отказа.

Что сохраняется осознанно: суммы, даты, номера дел, ссылки на нормы,
названия судов. Без них выборка бесполезна для сверки фактов, а сами по
себе они не идентифицируют человека.

Исключение — `strict_identifiers=True`. Для пакета, который уходит наружу
(эксперт, контрагент), номер дела + суд + регион вместе указывают на
конкретную карточку в КАД/ГАС «Правосудие». Тогда маскируются и они.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from re import Pattern

from app.verification.persons import FIO_SHORT_RE, ROLE_WORDS

# ── Детекторы ────────────────────────────────────────────────────────────

INN_RE = re.compile(r"\b(?:ИНН[\s:№]*)?(\d{10}|\d{12})\b")
OGRN_RE = re.compile(r"\b(?:ОГРНИП?[\s:№]*)?(\d{13}|\d{15})\b")
KPP_RE = re.compile(r"\b(?:КПП[\s:№]*)?(\d{9})\b")
SNILS_RE = re.compile(r"\b(\d{3}-\d{3}-\d{3}[\s-]?\d{2})\b")
# СНИЛС без разделителей — обычная запись в судебных актах: «СНИЛС 10906154432».
SNILS_RAW_RE = re.compile(r"(?:СНИЛС|страховой\s+номер)[^0-9]{0,15}(\d{11})\b", re.IGNORECASE)
PASSPORT_RE = re.compile(
    r"(?:паспорт\w*|серия)[^0-9]{0,40}(\d{2}\s?\d{2})\s*(?:№|номер|N)?\s*(\d{6})\b",
    re.IGNORECASE,
)
PHONE_RE = re.compile(r"(?:\+7|8)[\s\-(]*\d{3}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")

# Адрес: город/нас. пункт + признак улицы + номер дома. Три условия сразу,
# потому что каждого по отдельности мало: «г. Москва» в шапке суда — не
# адрес, «д. 5» без улицы — не адрес, а «ул. Тверская» без дома — половина.
#
# Точка внутри адреса разрешена: «д. 5», «кв. 12», «корп. 2» — это сокращения,
# и запрет точки рвал совпадение ровно на них. Обратная сторона — правило
# может захватить лишний текст после адреса. Это допустимо: лишний текст
# уйдёт в плейсхолдер (переанонимизация), а вот пропуск адреса — утечка.
CITY = r"(?:г\.|город|пос\.|пгт|дер\.|с\.)\s*[А-ЯЁ][А-ЯЁа-яё\-]{1,25}"
STREET = (
    r"(?:ул\.|улица|пр\.|просп\.|проспект|пер\.|переулок|ш\.|шоссе|"
    r"наб\.|набережная|пл\.|площадь|мкр\.|микрорайон|д\.|дом|кв\.|"
    r"квартира|корп\.|стр\.|литер)"
)
ADDRESS_RE = re.compile(
    rf"{CITY}[^\n;]{{0,60}}?{STREET}[^\n;]{{0,100}}\d[\w\-/]*",
    re.IGNORECASE,
)

# Явно помеченные места: «место рождения: …», «адрес регистрации: …».
# Одного ADDRESS_RE мало: место рождения часто записано как «с. Николаевка
# Красногорского района» — без улицы и дома, и правило адреса не сработает.
PLACE_RE = re.compile(
    r"(?:(?:место\s+(?:рождения|жительства|регистрации|нахождения))|"
    r"(?:адрес(?:\s+(?:регистрации|проживания|места\s+нахождения))?))"
    r"\s*:\s*[^\n;)]{2,200}",
    re.IGNORECASE,
)

ORG_RE = re.compile(
    r"\b(?:ООО|АО|ПАО|ЗАО|ОАО|МУП|ГУП|ФГУП|НКО|АНО|Ассоциация|Фонд)\s+"
    r"(?:[«\"“][^»\"”]{2,80}[»\"”]|[А-ЯЁ][А-ЯЁа-яё0-9\-]+(?:\s+[А-ЯЁа-яё0-9\-]+){0,4})"
)
IP_RE = re.compile(
    r"\bИП\s+([А-ЯЁ][а-яё\-]{1,20})\s+([А-ЯЁ]\.\s?[А-ЯЁ]\.|[А-ЯЁ][а-яё\-]{1,20}\s+[А-ЯЁ][а-яё\-]{1,20})"
)

# ── Судебные идентификаторы (только strict_identifiers) ──────────────────
# Номер дела, суд и регион по отдельности не идентифицируют человека, но
# вместе однозначно указывают на карточку дела. Для пакета «наружу» их
# маскируем; для внутренней сверки фактов оставляем.
CASE_NO_RE = re.compile(
    r"\b(?:гражданск\w+|административн\w+|уголовн\w+)?\s*дел[оау]\s*"
    r"(?:№|N)\s*[\wА-Яа-яЁё/\-]+(?:\s*\((?:№|N)\s*[\wА-Яа-яЁё/\-]+\))?",
    re.IGNORECASE,
)
COURT_RE = re.compile(
    r"\b(?:миров\w*\s+судь\w*|судебн\w+\s+участ\w*|"
    r"(?:районн\w+|городск\w+|областн\w+|краев\w+|верховн\w+|арбитражн\w+)\s+суд\w*)"
    r"(?:\s*(?:№|N)\s*\d+)?",
    re.IGNORECASE,
)
REGION_RE = re.compile(
    r"\b[А-ЯЁ][а-яё\-]{2,20}(?:ской|ский|ского|скому|ая|ой|ого|ому|ий)\s+"
    r"(?:области|края|района|города|республики|округа)\b"
)
CITY_RE = re.compile(r"\b(?:г\.|город)\s+[А-ЯЁ][а-яё\-]{2,20}\b")
ORG_EXTRA_RE = re.compile(
    r"\b(?:ТСЖ|СНТ|ЖСК|УК|ГБУ|ГКУ|МБУ|МКУ|ГАУ|МУП|ГУП|ФГБУ)\s+"
    r"(?:[«\"“][^»\"”]{2,80}[»\"”]|[А-ЯЁ][А-ЯЁа-яё0-9\-]+)"
)

SURNAME_SUFFIXES = (
    "ов",
    "ев",
    "ёв",
    "ин",
    "ын",
    "ский",
    "цкий",
    "енко",
    "ко",
    "ук",
    "юк",
    "ич",
)
# Роли, после которых фамилия не ищется: «суд Брянской области» — это не
# человек по фамилии Брянской, а прилагательное. «Судья» остаётся: там
# фамилия настоящая.
SAFE_ROLES = frozenset({"суд", "суда", "суду", "суде"})
PATRONYMIC_STEM_RE = re.compile(r"^[А-ЯЁ][а-яё]*(?:ович|евич|ьич|овн|евн|ичн|иничн)")
TOKEN_RE = re.compile(r"[А-ЯЁ][а-яё\-]{1,25}")


CASE_ENDINGS = tuple(
    sorted(
        (
            "ыми",
            "ими",
            "ого",
            "его",
            "ому",
            "ему",
            "ыми",
            "ей",
            "ой",
            "ом",
            "ем",
            "ую",
            "юю",
            "ых",
            "их",
            "а",
            "я",
            "у",
            "ю",
            "ы",
            "и",
            "е",
        ),
        key=len,
        reverse=True,
    )
)


def _looks_like_surname(token: str) -> bool:
    """Фамилия по суффиксу, с падежными окончаниями.

    «Иванова», «Ивановой», «Петровской» — одна и та же фамилия в разных
    падежах, и без снятия окончания половина ФИО в решении остаётся
    незамеченной. Но снимать надо аккуратно: без этого «Брянской»,
    «Российской», «Тверской» читаются как фамилии, и правило съедает
    название области или улицы вместо человека.
    """
    lower = token.lower().rstrip("-")
    candidates = [lower]
    for ending in CASE_ENDINGS:
        if lower.endswith(ending) and len(lower) - len(ending) >= 3:
            candidates.append(lower[: -len(ending)])
    for candidate in candidates:
        if any(candidate.endswith(suffix) for suffix in SURNAME_SUFFIXES):
            return True
    return False


def _looks_like_patronymic(token: str) -> bool:
    return bool(PATRONYMIC_STEM_RE.match(token))


def _fio_spans(text: str) -> list[tuple[int, int]]:
    """Найти полные ФИО как три подряд идущих слова.

    Своими руками, а не regex-ом «три слова с заглавной»: жадный regex
    начинает с роли («Представитель Сидоров Пётр») и, отвергнув совпадение
    по правилам, уже не возвращается к «Сидоров Пётр Ильич» — ФИО остаётся
    в тексте. Окно из трёх токенов такой ошибки не делает.
    """
    tokens = [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(text)]
    spans: list[tuple[int, int]] = []
    for i in range(len(tokens) - 2):
        first, second, third = tokens[i], tokens[i + 1], tokens[i + 2]
        if text[first[2] : second[1]].strip() or text[second[2] : third[1]].strip():
            continue
        if first[0].lower() in ROLE_WORDS:
            continue
        if _looks_like_surname(first[0]) and _looks_like_patronymic(third[0]):
            spans.append((first[1], third[2]))
    accepted: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if accepted and start < accepted[-1][1]:
            continue
        accepted.append((start, end))
    return accepted


@dataclass
class AnonymizeReport:
    """Счётчики замен. Оригиналы НЕ сохраняются: отчёт не должен утекать."""

    counts: dict[str, int] = field(default_factory=dict)
    input_sha256: str = ""
    output_sha256: str = ""
    leaks: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.leaks

    def bump(self, kind: str, amount: int = 1) -> None:
        if amount:
            self.counts[kind] = self.counts.get(kind, 0) + amount

    def to_dict(self) -> dict[str, object]:
        return {
            "counts": dict(self.counts),
            "input_sha256": self.input_sha256,
            "output_sha256": self.output_sha256,
            "clean": self.clean,
            "leaks": list(self.leaks),
        }


class _Replacer:
    """Нумерует плейсхолдеры по первому появлению и держит соответствие."""

    def __init__(self, report: AnonymizeReport) -> None:
        self.report = report
        self._seen: dict[tuple[str, str], str] = {}

    def make(self, kind: str, original: str) -> str:
        key = (kind, " ".join(original.lower().split()))
        if key not in self._seen:
            index = 1 + sum(1 for k, _ in self._seen if k == kind)
            self._seen[key] = f"[{kind}-{index}]"
            self.report.bump(kind)
        return self._seen[key]


def _replace_with(replacer: _Replacer, kind: str) -> Callable[[re.Match[str]], str]:
    def _inner(match: re.Match[str]) -> str:
        return replacer.make(kind, match.group(0))

    return _inner


def _fio_full(text: str, replacer: _Replacer) -> str:
    """Полное ФИО: фамилия + имя + отчество.

    Плейсхолдеры нумеруются в порядке появления в тексте, а подстановка идёт
    с конца: иначе сдвиг индексов после первой замены ломает следующие.
    """
    spans = _fio_spans(text)
    placeholders = [replacer.make("ФИО", text[start:end]) for start, end in spans]
    result = text
    for (start, end), placeholder in reversed(list(zip(spans, placeholders, strict=True))):
        result = result[:start] + placeholder + result[end:]
    return result


def _fio_role_anchored(text: str, replacer: _Replacer) -> str:
    """Фамилия сразу после роли: «представитель Иванов», «судья Петрова»."""
    roles = "|".join(sorted(ROLE_WORDS, key=len, reverse=True))
    pattern = re.compile(
        rf"\b({roles})\s+([А-ЯЁ][а-яё\-]{{2,25}})(?![а-яё])",
        re.IGNORECASE,
    )

    def _inner(match: re.Match[str]) -> str:
        role, word = match.group(1), match.group(2)
        if role.lower() in SAFE_ROLES:
            return match.group(0)
        if not _looks_like_surname(word) and not _looks_like_patronymic(word):
            return match.group(0)
        placeholder = replacer.make("ФИО", word)
        return f"{role} {placeholder}"

    return pattern.sub(_inner, text)


def _apply(text: str, pattern: Pattern[str], kind: str, replacer: _Replacer) -> str:
    return pattern.sub(_replace_with(replacer, kind), text)


def anonymize(
    text: str, *, keep_orgs: bool = False, strict_identifiers: bool = False
) -> tuple[str, AnonymizeReport]:
    """Обезличить текст. Возвращает (текст, отчёт).

    `keep_orgs=True` оставляет названия организаций: иногда нужно сохранить
    контекст спора. По умолчанию они тоже заменяются — название организации
    вместе с номером дела однозначно указывает на карточку КАД.

    `strict_identifiers=True` дополнительно маскирует номер дела, суд, регион
    и город, а также ТСЖ/СНТ/ЖСК. Нужен для текстов, которые уходят наружу.
    """
    report = AnonymizeReport(input_sha256=sha256(text.encode("utf-8")).hexdigest())
    replacer = _Replacer(report)

    result = text
    if not keep_orgs:
        # Организации и ИП — до ФИО: иначе «ИП Иванов И.И.» развалится на части.
        result = _apply(result, IP_RE, "ИП", replacer)
        result = _apply(result, ORG_RE, "ОРГ", replacer)
        result = _apply(result, ORG_EXTRA_RE, "ОРГ", replacer)

    if strict_identifiers:
        # Номер дела — до суда: «дело № 2-7/2013» содержит номер, который
        # иначе попадёт в плейсхолдер суда и останется читаемым.
        result = _apply(result, CASE_NO_RE, "ДЕЛО", replacer)
        result = _apply(result, COURT_RE, "СУД", replacer)
        result = _apply(result, REGION_RE, "РЕГИОН", replacer)
        result = _apply(result, CITY_RE, "ГОРОД", replacer)

    result = _apply(result, EMAIL_RE, "EMAIL", replacer)
    result = _apply(result, PHONE_RE, "ТЕЛЕФОН", replacer)
    # Явно помеченные места — до адреса: «адрес регистрации: 242604, обл., …»
    # иначе правило адреса начнёт с «г. Дятьково» и оставит индекс и область.
    result = _apply(result, PLACE_RE, "АДРЕС", replacer)
    result = _apply(result, ADDRESS_RE, "АДРЕС", replacer)
    result = _apply(result, SNILS_RE, "СНИЛС", replacer)
    result = _apply(result, SNILS_RAW_RE, "СНИЛС", replacer)
    # ИНН/ОГРН/КПП — до паспорта: 10-значный ИНН иначе распознаётся как
    # «серия 77 12 + номер 345678» и получает неверную метку (утечки нет,
    # но аудит потом не сойдётся).
    result = _apply(result, INN_RE, "ИНН", replacer)
    result = _apply(result, OGRN_RE, "ОГРН", replacer)
    result = _apply(result, KPP_RE, "КПП", replacer)
    result = _apply(result, PASSPORT_RE, "ПАСПОРТ", replacer)

    result = _fio_full(result, replacer)
    result = FIO_SHORT_RE.sub(_replace_with(replacer, "ФИО"), result)
    result = _fio_role_anchored(result, replacer)

    report.output_sha256 = sha256(result.encode("utf-8")).hexdigest()
    report.leaks = find_leaks(result, strict_identifiers=strict_identifiers)
    return result, report


def find_leaks(text: str, *, strict_identifiers: bool = False) -> list[str]:
    """Повторный прогон детекторов: что осталось после чистки.

    Возвращает названия сработавших правил (без самих значений — иначе
    проверка сама становится источником утечки).
    """
    leaks: list[str] = []
    checks = (
        ("ТЕЛЕФОН", PHONE_RE),
        ("EMAIL", EMAIL_RE),
        ("СНИЛС", SNILS_RE),
        ("СНИЛС", SNILS_RAW_RE),
        ("ИНН", INN_RE),
        ("ОГРН", OGRN_RE),
        ("ПАСПОРТ", PASSPORT_RE),
        ("АДРЕС", ADDRESS_RE),
        ("АДРЕС", PLACE_RE),
    )
    for name, pattern in checks:
        if pattern.search(text):
            leaks.append(name)

    if strict_identifiers:
        for name, pattern in (
            ("ДЕЛО", CASE_NO_RE),
            ("СУД", COURT_RE),
            ("РЕГИОН", REGION_RE),
            ("ГОРОД", CITY_RE),
            ("ОРГ", ORG_EXTRA_RE),
        ):
            if pattern.search(text):
                leaks.append(name)

    if _fio_spans(text):
        leaks.append("ФИО")
    if FIO_SHORT_RE.search(text):
        leaks.append("ФИО-инициалы")
    return sorted(set(leaks))


def assert_clean(text: str) -> None:
    """Упасть, если в тексте остались персональные данные."""
    leaks = find_leaks(text)
    if leaks:
        raise ValueError("после деперсонализации остались персональные данные: " + ", ".join(leaks))
