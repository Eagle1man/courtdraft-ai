"""Проверяемые процедуры по материалам защиты без участия модели.

Все события и противоречия несут точную цитату и идентификатор документа.
Юридические ориентиры и недостающие вводные помечаются как требующие
проверки специалистом, а не как готовый процессуальный вывод.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum

from app.verification.laws import LawRegistry

REQUIRES_REVIEW = "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ"


class Severity(StrEnum):
    INFO = "INFO"
    WARN = "WARN"
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class SourceQuote:
    document_id: str
    quote: str


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    reason: str
    source: str = ""
    quote: str = ""
    evidence: tuple[SourceQuote, ...] = ()
    verification: str = ""


@dataclass
class Event:
    when: date
    kind: str
    source: str
    quote: str = ""


@dataclass
class Timeline:
    events: list[Event] = field(default_factory=list)

    def ordered(self) -> list[Event]:
        return sorted(self.events, key=lambda event: (event.when, event.source))


_DATE_DOT = re.compile(r"\b(\d{1,2})[.](\d{1,2})[.](\d{4})\b")
_CLAUSE_BOUNDARY = re.compile(
    r"[,;.!?](?=\s|$)|\n+"
    r"|\s+(?:и|а|но)\s+(?=(?:[а-яё]+\s+){0,2}"
    r"(?:задержан|допрош|провед|состоя|обвин|привлеч|заключ|избрана|вынес))",
    re.IGNORECASE,
)
_ARTICLE = re.compile(
    r"\bст(?:атья|атьи|\.|ье)\s*(\d+(?:\.\d+)*)"
    r"(?:\s*ч(?:асть|\.)?\s*(\d+))?"
    r"(?:\s*п(?:ункт|\.)?\s*([а-зa-z]))?"
    r"\s*(УК|УПК|КоАП|ГПК)\s*РФ",
    re.IGNORECASE,
)

# Расчётный ориентир по ст. 78 УК РФ. Категория задаётся человеком: выводить
# её из номера статьи нельзя, поскольку зависят санкция и форма вины.
LIMITATION_YEARS: dict[str, int] = {
    "небольшой тяжести": 2,
    "средней тяжести": 6,
    "тяжкое": 10,
    "особо тяжкое": 15,
}
DETENTION_HOURS = 48
APPEAL_DAYS = 15
CUSTODY_INITIAL_MONTHS = 2


def _documents(text: str | Mapping[str, str]) -> Iterator[tuple[str, str]]:
    if isinstance(text, Mapping):
        for source, value in text.items():
            yield source, value or ""
    else:
        yield "", text or ""


def _source_finding(
    code: str,
    severity: Severity,
    reason: str,
    source: str,
    quote: str,
    *,
    verification: str = "QUOTE_MATCHED",
) -> Finding:
    evidence = (SourceQuote(source, quote),) if source and quote else ()
    return Finding(
        code=code,
        severity=severity,
        reason=reason,
        source=source,
        quote=quote,
        evidence=evidence,
        verification=verification if evidence else REQUIRES_REVIEW,
    )


def _add_years(value: date, years: int) -> date:
    try:
        return date(value.year + years, value.month, value.day)
    except ValueError:
        # 29 февраля в невисокосный год: консервативный ориентир 28 февраля,
        # точный порядок исчисления всё равно проверяет специалист.
        return date(value.year + years, value.month, 28)


def limitation_check(
    *,
    act_date: date | None,
    category: str | None,
    filing_date: date | None,
) -> Finding:
    """Расчётный ориентир давности; без подтверждённых вводных — gap."""
    if act_date is None:
        return Finding(
            "LIMITATION_NO_ACT_DATE", Severity.BLOCK,
            f"дата деяния не установлена — давность не рассчитывается; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    if not category or category not in LIMITATION_YEARS:
        return Finding(
            "LIMITATION_NO_CATEGORY", Severity.BLOCK,
            f"категория тяжести не установлена (ст. 15 УК) — срок давности "
            f"не рассчитывается; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    years = LIMITATION_YEARS[category]
    expired = _add_years(act_date, years)
    end = filing_date or date.today()
    if end >= expired:
        return Finding(
            "LIMITATION_EXPIRED", Severity.WARN,
            f"расчётный срок {years} лет достиг {expired:%d.%m.%Y}; проверьте "
            f"исчисление, приостановление и редакцию ст. 78 УК; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    return Finding(
        "LIMITATION_RUNNING", Severity.INFO,
        f"расчётный ориентир — {expired:%d.%m.%Y}; проверьте исчисление "
        f"и редакцию ст. 78 УК; {REQUIRES_REVIEW}",
        verification=REQUIRES_REVIEW,
    )


_DETENTION_MOMENT = (
    r"(?P<day>\d{1,2})\.(?P<month>\d{1,2})\.(?P<year>\d{4})\s*,?\s*"
    r"(?P<hour>\d{1,2})\s*ч\s*(?P<minute>\d{1,2})\s*мин"
)
#: Явная формулировка начала задержания. Дата и время обязательны вместе:
#: по одной дате 48 часов не посчитать, и угадывать время нельзя.
_DETENTION_START = re.compile(
    r"время\s+фактического\s+задержания\s*:\s*" + _DETENTION_MOMENT,
    re.IGNORECASE,
)
#: Явная формулировка окончания: освобождение или предъявление обвинения.
_DETENTION_END = re.compile(
    r"(?:освобожд[её]н\w*(?:\s*/\s*предъявлено\s+обвинение)?"
    r"|предъявлено\s+обвинение)\s*:\s*" + _DETENTION_MOMENT,
    re.IGNORECASE,
)


def _detention_moment(match: re.Match[str]) -> datetime | None:
    """Собрать naive datetime из групп; несуществующая дата — не момент."""
    try:
        return datetime(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            int(match.group("hour")),
            int(match.group("minute")),
        )
    except ValueError:
        return None


def parse_detention_moments(
    text: str | Mapping[str, str],
) -> tuple[datetime | None, datetime | None]:
    """Начало и окончание задержания из протокола — только по явной записи.

    Понимаются две формулировки:

        Время фактического задержания: 12.01.2026, 10 ч 05 мин
        Освобождён / предъявлено обвинение: 15.01.2026, 11 ч 05 мин

    Дата без времени, время без даты и битый формат моментом не считаются:
    по половине пары 48 часов по ст. 94 УПК не посчитать. Часовой пояс в
    протоколе не указан, поэтому datetime остаётся naive — расхождение
    поясов проверяет человек.
    """
    start: datetime | None = None
    end: datetime | None = None
    for _source, document in _documents(text):
        start_match = _DETENTION_START.search(document)
        end_match = _DETENTION_END.search(document)
        local_start = _detention_moment(start_match) if start_match else None
        local_end = _detention_moment(end_match) if end_match else None
        # Оба момента из одного протокола — самый надёжный случай: соседний
        # документ мог относиться к другому задержанию.
        if local_start is not None and local_end is not None:
            return local_start, local_end
        start = start or local_start
        end = end or local_end
    return start, end


def detention_check(
    detained_at: datetime | None, released_or_charged_at: datetime | None,
) -> Finding | None:
    """Сравнить полные timestamps задержания и решения по ст. 94 УПК РФ."""
    if detained_at is None:
        return None
    if released_or_charged_at is None:
        return Finding(
            "DETENTION_OPEN", Severity.BLOCK,
            f"момент задержания есть, окончание не установлено — проверьте "
            f"48 часов по ст. 94 УПК; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    if (detained_at.tzinfo is None) != (released_or_charged_at.tzinfo is None):
        return Finding(
            "DETENTION_TIMEZONE_UNKNOWN", Severity.BLOCK,
            f"часовой пояс одного из моментов не указан — 48 часов не считаются; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    hours = (released_or_charged_at - detained_at).total_seconds() / 3600
    if hours < 0:
        return Finding(
            "DETENTION_INVALID_ORDER", Severity.BLOCK,
            f"окончание задержания раньше начала — проверьте timestamps; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    if hours > DETENTION_HOURS:
        return Finding(
            "DETENTION_OVER_48H", Severity.BLOCK,
            f"промежуток составляет {hours:.1f} ч (> 48 ч); проверьте точное "
            f"время и порядок применения ст. 94 УПК; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    return Finding(
        "DETENTION_OK", Severity.INFO,
        f"промежуток составляет {hours:.1f} ч; проверьте точное время по протоколу",
        verification=REQUIRES_REVIEW,
    )


def appeal_deadline(
    sentenced_at: date | None,
    copy_received_at: date | None,
    *,
    today: date | None = None,
) -> Finding | None:
    """Ориентир 15 суток по ст. 389.4 УПК; правила исчисления проверяет человек."""
    start = copy_received_at or sentenced_at
    if start is None:
        return None
    due = start + timedelta(days=APPEAL_DAYS)
    left = (due - (today or date.today())).days
    if left < 0:
        return Finding(
            "APPEAL_TERM_MISSED", Severity.BLOCK,
            f"расчётный срок достиг {due:%d.%m.%Y}; проверьте исчисление и "
            f"основания восстановления по ст. 389.5 УПК; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )
    return Finding(
        "APPEAL_TERM", Severity.WARN if left <= 3 else Severity.INFO,
        f"расчётный срок — до {due:%d.%m.%Y}, осталось {left} дн.; "
        f"проверьте правила исчисления; {REQUIRES_REVIEW}",
        verification=REQUIRES_REVIEW,
    )


_NO_COUNSEL = re.compile(
    r"(?:без\s+(?:участия\s+)?защитник|защитник\w*\s+не\s+(?:участвова|присутствова|был))",
    re.IGNORECASE,
)
_NOT_CONFIRMED = re.compile(r"в\s+судебном\s+заседании\s+не\s+подтверд", re.IGNORECASE)
_HEARSAY = re.compile(r"со\s+слов|как\s+сообщил\w*\s+ему|по\s+слухам|предполага", re.IGNORECASE)
_NO_SIGNATURE = re.compile(
    r"от\s+подписи\s+отказал|подпись\s+отсутствует|не\s+подписан",
    re.IGNORECASE,
)
_NO_WITNESSES = re.compile(r"понят\w*\s+не\s+(?:участвова|присутствова|были)", re.IGNORECASE)


def admissibility_check(texts: dict[str, str]) -> list[Finding]:
    """Найти признаки для проверки допустимости, не вынося решение суда."""
    out: list[Finding] = []
    for name, text in texts.items():
        low = (text or "").lower()
        is_interrogation = "протокол" in low and ("допрос" in low or "объяснени" in low)
        if is_interrogation:
            match = _NO_COUNSEL.search(text)
            if match and not _NOT_CONFIRMED.search(text):
                quote = text[max(0, match.start() - 60): match.end() + 60].strip()
                out.append(_source_finding(
                    "EVIDENCE_NO_COUNSEL", Severity.WARN,
                    "есть признак отсутствия защитника; проверьте обстоятельства "
                    f"участия и ч. 2 ст. 75 УПК; {REQUIRES_REVIEW}",
                    name, quote, verification=REQUIRES_REVIEW,
                ))
            match = _HEARSAY.search(text)
            if match:
                quote = text[max(0, match.start() - 60): match.end() + 60].strip()
                out.append(_source_finding(
                    "EVIDENCE_HEARSAY", Severity.WARN,
                    "есть формулировка пересказа или предположения; проверьте "
                    f"источник показаний и ч. 2 ст. 75 УПК; {REQUIRES_REVIEW}",
                    name, quote, verification=REQUIRES_REVIEW,
                ))
        if "протокол" in low:
            match = _NO_SIGNATURE.search(text)
            if match:
                quote = text[max(0, match.start() - 60): match.end() + 60].strip()
                out.append(_source_finding(
                    "PROTOCOL_SIGNATURE", Severity.WARN,
                    f"отмечен отказ/отсутствие подписи; проверьте удостоверение "
                    f"по ст. 167 УПК; {REQUIRES_REVIEW}",
                    name, quote, verification=REQUIRES_REVIEW,
                ))
        if re.search(r"осмотр|обыск|выемка", low):
            match = _NO_WITNESSES.search(text)
            if match:
                quote = text[max(0, match.start() - 60): match.end() + 60].strip()
                out.append(_source_finding(
                    "NO_ATTESTING_WITNESSES", Severity.WARN,
                    "отмечено отсутствие понятых; проверьте основание и порядок "
                    f"применения ст. 170 УПК; {REQUIRES_REVIEW}",
                    name, quote, verification=REQUIRES_REVIEW,
                ))
    return out


_EVENT_OCCURRENCE: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bзадержан(?:а|ы|о)?\b", re.I), "detention"),
    (
        re.compile(
            r"\b(?:осмотр|обыск|выемк)\w*\s+"
            r"(?:провед[её]н|проведена|проведено|произвед[её]н|"
            r"произведена|произведено|состоял\w*)"
            r"|\b(?:провед[её]н|проведена|проведено|произвед[её]н|"
            r"произведена|произведено)\s+(?:осмотр|обыск|выемк)\w*",
            re.I,
        ),
        "investigative_action",
    ),
    (
        re.compile(
            r"\bдопрошен(?:а)?\b|\bдопрос\w*\s+"
            r"(?:провед[её]н|проведена|проведено|состоял\w*)"
            r"|\b(?:провед[её]н|проведена|проведено|состоял\w*)\s+допрос\w*",
            re.I,
        ),
        "interrogation",
    ),
    (
        re.compile(
            r"\bпредъявлен\w*\s+обвинени|\bпривлеч[её]н\w*\s+"
            r"в\s+качестве\s+обвиняем",
            re.I,
        ),
        "charge",
    ),
    (
        re.compile(r"\bзаключ[её]н\w*\s+под\s+стражу|\bизбрана\s+мера\s+пресечени", re.I),
        "custody",
    ),
    (
        re.compile(r"\bприговор\w*\s+(?:вынесен|вынесён|постановлен)", re.I),
        "sentence",
    ),
)
_EVENT_MODALITY = re.compile(
    r"назначен|запланирован|будет|должен|предстоит|планир|подлежит|"
    r"\bне\s+(?:провед|состоя|произвед|вынес)",
    re.IGNORECASE,
)


def _clause_at(text: str, start: int, end: int) -> str:
    """Отдельный clause вокруг даты: соседнее событие не должно приклеиваться."""
    left = max(
        (match.end() for match in _CLAUSE_BOUNDARY.finditer(text, 0, start)),
        default=0,
    )
    right_match = _CLAUSE_BOUNDARY.search(text, end)
    right = right_match.start() + 1 if right_match is not None else len(text)
    return text[left:right].strip()[:500]


def build_timeline(texts: dict[str, str]) -> Timeline:
    timeline = Timeline()
    for name, text in texts.items():
        for match in _DATE_DOT.finditer(text or ""):
            day, month, year = map(int, match.groups())
            try:
                when = date(year, month, day)
            except ValueError:
                continue
            window = _clause_at(text, match.start(), match.end())
            kind = next(
                (kind for pattern, kind in _EVENT_OCCURRENCE if pattern.search(window)),
                "mention",
            )
            if _EVENT_MODALITY.search(window):
                kind = "mention"
            timeline.events.append(Event(when, kind, name, window.strip()[:200]))
    return timeline


def timeline_contradictions(timeline: Timeline) -> list[Finding]:
    """Отметить возможные расхождения; разные события могли пройти в разные дни."""
    by_kind: dict[str, list[Event]] = {}
    for event in timeline.events:
        if event.kind != "mention":
            by_kind.setdefault(event.kind, []).append(event)
    out: list[Finding] = []
    for kind, events in by_kind.items():
        dates = {event.when for event in events}
        if len(dates) <= 1:
            continue
        evidence = tuple(
            SourceQuote(event.source, event.quote)
            for event in sorted(events, key=lambda item: (item.when, item.source))
            if event.source and event.quote
        )
        listing = "; ".join(
            f"{event.when:%d.%m.%Y} ({event.source})"
            for event in sorted(events, key=lambda item: (item.when, item.source))[:6]
        )
        out.append(Finding(
            "TIMELINE_CONFLICT", Severity.WARN,
            f"возможное расхождение дат для события «{kind}»: {listing}; "
            f"проверьте, речь ли об одном действии; {REQUIRES_REVIEW}",
            source=evidence[0].document_id if evidence else "",
            quote=evidence[0].quote if evidence else "",
            evidence=evidence,
            verification=REQUIRES_REVIEW,
        ))
    return out


def alibi_windows(timeline: Timeline, defence_positions: list[str]) -> list[Finding]:
    """Сопоставить заявленное алиби с событиями; позиция не считается фактом."""
    out: list[Finding] = []
    for position in defence_positions:
        found: list[date] = []
        for day, month, year in _DATE_DOT.findall(position):
            try:
                found.append(date(int(year), int(month), int(day)))
            except ValueError:
                continue
        if len(found) < 2:
            continue
        start, end = min(found), max(found)
        clashes = [
            event for event in timeline.events
            if event.kind in {"investigative_action", "charge"} and start <= event.when <= end
        ]
        if clashes:
            evidence = tuple(
                SourceQuote(event.source, event.quote)
                for event in clashes
                if event.source and event.quote
            )
            out.append(Finding(
                "ALIBI_OVERLAP", Severity.WARN,
                f"заявленное алиби {start:%d.%m.%Y}–{end:%d.%m.%Y} пересекается "
                f"с {len(clashes)} событиями; проверьте биллинг, свидетелей и "
                f"записи; {REQUIRES_REVIEW}",
                source=evidence[0].document_id if evidence else "",
                quote=evidence[0].quote if evidence else "",
                evidence=evidence,
                verification=REQUIRES_REVIEW,
            ))
    return out


@dataclass(frozen=True)
class CallRecord:
    when: date
    peer: str
    duration_sec: int
    cell: str = ""


_BILL_LINE = re.compile(
    r"(\d{1,2}[.]\d{1,2}[.]\d{4})[;,\t ]+(\d{1,2}:\d{2}(?::\d{2})?)[;,\t ]+"
    r"([+\d][\d\-() ]{5,20})[;,\t ]+(\d{1,6})"
)


def parse_billing(text: str) -> list[CallRecord]:
    """Разбор строки детализации; неизвестный формат не угадывается."""
    out: list[CallRecord] = []
    for match in _BILL_LINE.finditer(text or ""):
        day, month, year = map(int, match.group(1).split("."))
        try:
            when = date(year, month, day)
        except ValueError:
            continue
        out.append(CallRecord(when, match.group(3).strip(), int(match.group(4))))
    return out


def parse_billing_documents(texts: str | Mapping[str, str]) -> list[CallRecord]:
    """Собрать соединения из всех документов дела одним списком."""
    out: list[CallRecord] = []
    for _source, document in _documents(texts):
        out.extend(parse_billing(document))
    return out


def billing_window(records: list[CallRecord]) -> tuple[date, date]:
    """Окно детализации — от первого до последнего соединения.

    Records обязаны быть непустыми: окно по пустому списку не определено,
    а выдумывать даты нельзя. Вызывающий код проверяет `if records`.
    """
    days = [record.when for record in records]
    return min(days), max(days)


def billing_gaps(records: list[CallRecord], window: tuple[date, date]) -> list[Finding]:
    """Отметить дни без соединений; это не доказывает неполноту выгрузки."""
    start, end = window
    inside = [record for record in records if start <= record.when <= end]
    if not inside:
        return [Finding(
            "BILLING_EMPTY_WINDOW", Severity.WARN,
            f"в предоставленной детализации нет соединений за "
            f"{start:%d.%m.%Y}–{end:%d.%m.%Y}; проверьте полноту выгрузки; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )]
    days = {record.when for record in inside}
    missing = [start + timedelta(days=index) for index in range((end - start).days + 1)
               if start + timedelta(days=index) not in days]
    if missing:
        return [Finding(
            "BILLING_DAY_GAPS", Severity.INFO,
            f"нет соединений за {len(missing)} дн. внутри окна; отсутствие звонка "
            f"не доказывает неполноту детализации; {REQUIRES_REVIEW}",
            verification=REQUIRES_REVIEW,
        )]
    return []


def criminal_norms(text: str) -> set[tuple[str, str, str, str]]:
    """Вернуть статью, часть, пункт и кодекс без потери состава нормы."""
    out: set[tuple[str, str, str, str]] = set()
    for match in _ARTICLE.finditer(text or ""):
        article, part, point, code = match.groups()
        out.add((article, part or "", (point or "").lower(), code.upper()))
    return out


def norms_check(
    text: str | Mapping[str, str],
    registry: LawRegistry,
    *,
    on_date: date | None = None,
) -> list[Finding]:
    """Проверить норму по реестру; часть/пункт без данных остаются неподтверждёнными."""
    out: list[Finding] = []
    for source, document in _documents(text):
        for match in _ARTICLE.finditer(document):
            article, part, point, code = match.groups()
            code = code.upper()
            quote = match.group(0)
            if code not in {"УК", "УПК"}:
                out.append(_source_finding(
                    "FOREIGN_CODE", Severity.BLOCK,
                    f"ссылка на {code} РФ в уголовном документе — проверьте "
                    f"вид производства; {REQUIRES_REVIEW}",
                    source, quote, verification=REQUIRES_REVIEW,
                ))
                continue
            if not registry.contains(code, article):
                out.append(_source_finding(
                    "LAW_NOT_FOUND", Severity.WARN,
                    f"ст. {article} {code} РФ отсутствует в локальном реестре — "
                    f"норма не подтверждена; проверьте официальный текст и "
                    f"редакцию; {REQUIRES_REVIEW}",
                    source, quote, verification=REQUIRES_REVIEW,
                ))
                continue
            if on_date is None:
                out.append(_source_finding(
                    "LAW_EVENT_DATE_MISSING", Severity.WARN,
                    f"дата события для проверки редакции ст. {article} {code} РФ "
                    f"не установлена; {REQUIRES_REVIEW}",
                    source, quote, verification=REQUIRES_REVIEW,
                ))
            elif (
                (norm := registry.norms.get(code, {}).get(article)) is None
                or norm.valid_from is None
                or not norm.is_in_force(on_date)
            ):
                out.append(_source_finding(
                    "LAW_EDITION_UNVERIFIED", Severity.WARN,
                    f"действие ст. {article} {code} РФ на {on_date:%d.%m.%Y} "
                    f"не подтверждено реестром; {REQUIRES_REVIEW}",
                    source, quote, verification=REQUIRES_REVIEW,
                ))
            if part or point:
                out.append(_source_finding(
                    "LAW_PART_UNVERIFIED", Severity.WARN,
                    f"часть/пункт ст. {article} {code} РФ не подтверждены структурой "
                    f"локального реестра; {REQUIRES_REVIEW}",
                    source, quote, verification=REQUIRES_REVIEW,
                ))
    return out


_GUILT_ASSERTION = re.compile(
    r"\b(?:виновен|виновна|совершил\w*\s+преступление|вина\s+доказана)\b",
    re.IGNORECASE,
)


def presumption_check(text: str | Mapping[str, str]) -> list[Finding]:
    """Не допускать собственного утверждения виновности вместо версии обвинения."""
    out: list[Finding] = []
    for source, document in _documents(text):
        for match in _GUILT_ASSERTION.finditer(document):
            prefix = document[max(0, match.start() - 24): match.start()]
            if re.search(r"\b(?:не|отрица\w*|оспарива\w*)\s*$", prefix, re.IGNORECASE):
                continue
            window = document[max(0, match.start() - 80): match.end() + 80]
            if re.search(
                r"по\s+версии\s+обвинени|обвинение\s+утвержда|в\s+обвинени\w*\s+указан",
                window,
                re.IGNORECASE,
            ):
                continue
            out.append(_source_finding(
                "PRESUMPTION_VIOLATION", Severity.BLOCK,
                "утверждение виновности без оговорки о версии обвинения; "
                f"проверьте ст. 14 УПК и ст. 49 Конституции; {REQUIRES_REVIEW}",
                source, window[:160], verification=REQUIRES_REVIEW,
            ))
    return out
