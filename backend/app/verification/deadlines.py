"""Детерминированный контроль сроков: гражданские, арбитражные, КоАП, УПК.

Зачем отдельный слой, а не модель. Срок — это арифметика по календарю:
«подано 2 июня, решение 30 апреля, апелляция — месяц». Модель здесь
ошибается правдоподобно, а цена ошибки — пропущенный срок и возврат
жалобы. Поэтому правила зашиты кодом, каждая цифра сопровождается
нормой-основанием, а всё, что посчитать нельзя (праздничные дни вне
известного календаря, исчисление «со дня вступления в силу» без даты),
честно помечается `unknown`, а не додумывается.

Уголовные сроки считаются по ст. 128 УПК РФ: течение начинается со
следующих суток после события, срок в сутках истекает в 24 часа
последних суток, окончание в нерабочий день переносится на первый
рабочий день. Для апелляции осуждённого, содержащегося под стражей,
точка отсчёта — день вручения копии приговора; без этой даты результат
`unknown`, а не «15 суток от приговора».

Ограничения, которые заявляются явно:
- редакция норм — из локального снапшота, `edition_unverified`;
- производственный календарь (праздники) известен для 2026–2027;
  для остальных лет учитываются только суббота и воскресенье, и это
  попадает в `caveats` ответа;
- срок в часах (задержание) считается по календарным суткам: время
  фактического задержания в расчёт не входит;
- специальные сроки (отдельные категории споров, длящиеся нарушения,
  приостановление течения) не покрыты: для них результат `unknown`
  с причиной, а не «примерно верно».

Таблица сроков — конфиг `backend/data/schedule.json`. Код читает её при
импорте; файла нет или он повреждён — используется встроенный дефолт
`DEFAULT_RULES`, повторяющий правила ниже. Новая норма добавляется записью
в конфиг, а не правкой кода.

Пример:
    from app.verification.deadlines import evaluate, DeadlineInput

    report = evaluate(DeadlineInput(kind="appeal", process="civil",
                                    start_date="2026-04-30",
                                    filed_date="2026-06-02"))
    report.status  # 'expired'
"""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal, cast

from app.verification.holidays import calendar_status, is_working_day

DeadlineKind = Literal[
    "limitation",
    "appeal",
    "cassation",
    "admin_limitation",
    "criminal_appeal",
    "criminal_cassation",
    "criminal_remarks",
    "criminal_125",
    "criminal_detention",
    "criminal_other",
]
Process = Literal["civil", "arbitration", "admin", "criminal"]

_DEADLINE_KINDS: frozenset[str] = frozenset(
    {
        "limitation",
        "appeal",
        "cassation",
        "admin_limitation",
        "criminal_appeal",
        "criminal_cassation",
        "criminal_remarks",
        "criminal_125",
        "criminal_detention",
        "criminal_other",
    }
)
_PROCESSES: frozenset[str] = frozenset({"civil", "arbitration", "admin", "criminal"})

SCHEDULE_PATH = Path(__file__).resolve().parents[2] / "data" / "schedule.json"


@dataclass(frozen=True)
class DeadlineRule:
    """Правило срока вместе с нормой-основанием.

    `start_next_day` — течение начинается со следующих суток (ст. 128 УПК).
    `roll_to_working_day` — окончание в нерабочий день переносится на
    первый рабочий день (ч. 4 ст. 128 УПК).
    `reasonable_time` — закон не устанавливает точного срока; считается
    только критерий разумности, поэтому результат `unknown`.
    `hours` — срок в часах (задержание); при датах без времени переводится
    в календарные сутки.
    """

    rule_id: str
    kind: DeadlineKind
    process: Process | None
    title: str
    act: str
    article: str
    years: int = 0
    months: int = 0
    days: int = 0
    hours: int = 0
    working_days: bool = False
    start_next_day: bool = False
    roll_to_working_day: bool = False
    reasonable_time: bool = False
    start_rule: str = ""
    caveats: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "kind": self.kind,
            "process": self.process,
            "title": self.title,
            "act": self.act,
            "article": self.article,
            "period": {
                "years": self.years,
                "months": self.months,
                "days": self.days,
                "hours": self.hours,
            },
            "working_days": self.working_days,
            "start_next_day": self.start_next_day,
            "roll_to_working_day": self.roll_to_working_day,
            "reasonable_time": self.reasonable_time,
            "start_rule": self.start_rule,
            "caveats": list(self.caveats),
            "edition_status": "edition_unverified",
        }


# Встроенный дефолт: используется, если data/schedule.json отсутствует или
# повреждён. Держим его синхронным с конфигом, иначе поведение системы
# начнёт зависеть от наличия файла, а не от нормы.
DEFAULT_RULES: tuple[DeadlineRule, ...] = (
    DeadlineRule(
        rule_id="limitation_general",
        kind="limitation",
        process=None,
        title="Общий срок исковой давности",
        act="ГК РФ",
        article="ст. 196",
        years=3,
        start_rule="со дня, когда лицо узнало или должно было узнать о нарушении права",
        caveats=("течение может приостанавливаться и прерываться (ст. 202–204 ГК)",),
    ),
    DeadlineRule(
        rule_id="limitation_contestable_deal",
        kind="limitation",
        process=None,
        title="Срок по требованию о признании оспоримой сделки недействительной",
        act="ГК РФ",
        article="п. 2 ст. 181",
        years=1,
        start_rule=(
            "со дня, когда истец узнал или должен был узнать об обстоятельствах, "
            "являющихся основанием для признания сделки недействительной"
        ),
        caveats=("для ничтожных сделок действует трёхлетний срок (п. 1 ст. 181 ГК)",),
    ),
    DeadlineRule(
        rule_id="appeal_civil",
        kind="appeal",
        process="civil",
        title="Апелляционная жалоба (гражданское дело)",
        act="ГПК РФ",
        article="ст. 321",
        months=1,
        start_rule="со дня принятия решения судом в окончательной форме",
    ),
    DeadlineRule(
        rule_id="appeal_arbitration",
        kind="appeal",
        process="arbitration",
        title="Апелляционная жалоба (арбитражное дело)",
        act="АПК РФ",
        article="ст. 259",
        months=1,
        start_rule="со дня принятия решения арбитражным судом",
    ),
    DeadlineRule(
        rule_id="cassation_civil",
        kind="cassation",
        process="civil",
        title="Кассационная жалоба (гражданское дело)",
        act="ГПК РФ",
        article="ст. 376",
        months=3,
        start_rule="со дня вступления в законную силу обжалуемого судебного постановления",
    ),
    DeadlineRule(
        rule_id="cassation_arbitration",
        kind="cassation",
        process="arbitration",
        title="Кассационная жалоба (арбитражное дело)",
        act="АПК РФ",
        article="ст. 276",
        months=2,
        start_rule="со дня вступления в законную силу решения арбитражного суда первой инстанции",
    ),
    DeadlineRule(
        rule_id="admin_limitation_general",
        kind="admin_limitation",
        process="admin",
        title="Давность привлечения к административной ответственности (общее правило)",
        act="КоАП РФ",
        article="ч. 1 ст. 4.5",
        days=60,
        working_days=False,
        start_rule="со дня совершения административного правонарушения",
        caveats=("за отдельные виды правонарушений сроки больше (ч. 1 ст. 4.5 КоАП)",),
    ),
    DeadlineRule(
        rule_id="admin_limitation_court",
        kind="admin_limitation",
        process="admin",
        title="Давность привлечения к административной ответственности (дело рассматривает судья)",
        act="КоАП РФ",
        article="ч. 1 ст. 4.5",
        days=90,
        start_rule="со дня совершения административного правонарушения при рассмотрении судьёй",
        caveats=("для длящихся нарушений срок считается со дня обнаружения",),
    ),
    DeadlineRule(
        rule_id="criminal_appeal",
        kind="criminal_appeal",
        process="criminal",
        title="Апелляционная жалоба (уголовное дело)",
        act="УПК РФ",
        article="ч. 1 ст. 389.4",
        days=15,
        start_next_day=True,
        roll_to_working_day=True,
        start_rule=(
            "со дня постановления приговора; для осуждённого, содержащегося под стражей, — "
            "со дня вручения копии приговора"
        ),
        caveats=(
            "для содержащегося под стражей срок считается со дня вручения копии приговора",
            "пропущенный срок может быть восстановлен по ходатайству (ст. 389.5 УПК)",
        ),
    ),
    DeadlineRule(
        rule_id="criminal_cassation",
        kind="criminal_cassation",
        process="criminal",
        title="Кассационная жалоба (уголовное дело)",
        act="УПК РФ",
        article="ч. 1 ст. 401.2",
        months=3,
        start_next_day=True,
        roll_to_working_day=True,
        start_rule="со дня вступления в законную силу обжалуемого судебного постановления",
        caveats=(
            "срок исчисляется со дня вступления постановления в законную силу",
            "порядок и сроки кассации различаются для отдельных категорий дел: проверить норму",
        ),
    ),
    DeadlineRule(
        rule_id="criminal_remarks",
        kind="criminal_remarks",
        process="criminal",
        title="Замечания на протокол судебного заседания (уголовное дело)",
        act="УПК РФ",
        article="ч. 1 ст. 260",
        days=3,
        start_next_day=True,
        roll_to_working_day=True,
        start_rule="со дня ознакомления с протоколом судебного заседания",
        caveats=("замечания рассматриваются председательствующим (ст. 260 УПК)",),
    ),
    DeadlineRule(
        rule_id="criminal_125",
        kind="criminal_125",
        process="criminal",
        title="Жалоба в порядке ст. 125 УПК РФ (действия должностных лиц)",
        act="УПК РФ",
        article="ст. 125",
        reasonable_time=True,
        start_rule=(
            "точный срок законом не установлен; жалоба рассматривается в разумный срок "
            "с учётом даты обращения"
        ),
        caveats=(
            "срок обращения не ограничен, но затягивание может влиять на оценку разумности",
            "проверить подсудность и допустимость предмета обжалования (ст. 125 УПК)",
        ),
    ),
    DeadlineRule(
        rule_id="criminal_detention",
        kind="criminal_detention",
        process="criminal",
        title="Срок задержания подозреваемого",
        act="УПК РФ",
        article="ч. 2 ст. 94",
        hours=48,
        start_next_day=False,
        roll_to_working_day=False,
        start_rule="с момента фактического задержания",
        caveats=(
            "срок исчисляется часами и не продлевается переносами выходных",
            "продление допускается только по судебному решению (ст. 22 Конституции, ст. 108 УПК)",
        ),
    ),
    DeadlineRule(
        rule_id="criminal_other",
        kind="criminal_other",
        process="criminal",
        title="Иной процессуальный срок (норма не уточнена)",
        act="УПК РФ",
        article="ст. 128",
        reasonable_time=True,
        start_rule="зависит от конкретной нормы; без указания статьи срок не рассчитывается",
        caveats=(
            "для расчёта нужно явно указать rule_id или вид срока",
            "общие правила исчисления — ст. 128 УПК",
        ),
    ),
)


def _as_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key, "")
    return value if isinstance(value, str) else ""


def _as_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value if value >= 0 else 0


def _as_bool(payload: dict[str, Any], key: str) -> bool:
    value = payload.get(key, False)
    return value if isinstance(value, bool) else False


def _as_caveats(payload: dict[str, Any]) -> tuple[str, ...]:
    raw = payload.get("caveats", [])
    if not isinstance(raw, list):
        return ()
    return tuple(item for item in raw if isinstance(item, str))


def _rule_from_payload(payload: dict[str, Any]) -> DeadlineRule | None:
    """Разобрать одну запись конфига. Некорректная запись отбрасывается."""
    rule_id = _as_str(payload, "rule_id")
    raw_kind = payload.get("kind")
    raw_process = payload.get("process")
    if not rule_id or not isinstance(raw_kind, str) or raw_kind not in _DEADLINE_KINDS:
        return None
    process: Process | None
    if raw_process is None:
        process = None
    elif isinstance(raw_process, str) and raw_process in _PROCESSES:
        process = cast(Process, raw_process)
    else:
        return None
    title = _as_str(payload, "title")
    act = _as_str(payload, "act")
    article = _as_str(payload, "article")
    if not title or not act or not article:
        return None
    return DeadlineRule(
        rule_id=rule_id,
        kind=cast(DeadlineKind, raw_kind),
        process=process,
        title=title,
        act=act,
        article=article,
        years=_as_int(payload, "years"),
        months=_as_int(payload, "months"),
        days=_as_int(payload, "days"),
        hours=_as_int(payload, "hours"),
        working_days=_as_bool(payload, "working_days"),
        start_next_day=_as_bool(payload, "start_next_day"),
        roll_to_working_day=_as_bool(payload, "roll_to_working_day"),
        reasonable_time=_as_bool(payload, "reasonable_time"),
        start_rule=_as_str(payload, "start_rule"),
        caveats=_as_caveats(payload),
    )


def _read_schedule(path: Path | None = None) -> dict[str, Any]:
    target = path or SCHEDULE_PATH
    try:
        raw: Any = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return cast(dict[str, Any], raw)


def load_rules(path: Path | None = None) -> tuple[DeadlineRule, ...]:
    """Прочитать таблицу сроков из конфига; при сбое — встроенный дефолт."""
    payload = _read_schedule(path)
    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, list):
        return DEFAULT_RULES
    loaded: list[DeadlineRule] = []
    for item in raw_rules:
        if isinstance(item, dict):
            rule = _rule_from_payload(cast(dict[str, Any], item))
            if rule is not None:
                loaded.append(rule)
    return tuple(loaded) if loaded else DEFAULT_RULES


def _schedule_meta() -> dict[str, Any]:
    payload = _read_schedule()
    meta: dict[str, Any] = {}
    for key in ("updated_at", "source", "edition", "note"):
        if key in payload:
            meta[key] = payload[key]
    return meta


#: Таблица правил, загруженная из data/schedule.json или встроенного дефолта.
RULES: tuple[DeadlineRule, ...] = load_rules()
#: Дата актуализации и ссылка на редакцию норм из того же конфига.
SCHEDULE_META: dict[str, Any] = _schedule_meta()


def schedule_meta() -> dict[str, Any]:
    """Метаданные конфига сроков: дата актуализации и редакции кодексов."""
    return dict(SCHEDULE_META)


def rule_by_id(rule_id: str) -> DeadlineRule | None:
    return next((r for r in RULES if r.rule_id == rule_id), None)


def resolve_rule(
    kind: DeadlineKind, process: Process | None = None, *, scope: str | None = None
) -> DeadlineRule | None:
    """Подобрать норму по виду срока и производству.

    `scope` нужен только для КоАП: общее правило 60 дней против 90 дней
    при рассмотрении судьёй. Без явного указания берём общее правило и
    предупреждаем — молча выбирать более мягкий срок нельзя.
    """
    if kind == "admin_limitation":
        if scope == "court":
            return rule_by_id("admin_limitation_court")
        return rule_by_id("admin_limitation_general")
    for rule in RULES:
        if rule.kind == kind and (process is None or rule.process == process):
            return rule
    return None


# --- арифметика -----------------------------------------------------------


def add_months(start: date, months: int) -> date:
    """Прибавить месяцы с прижатием к концу месяца (31.01 + 1 мес = 28.02)."""
    total = start.month - 1 + months
    year = start.year + total // 12
    month = total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_years(start: date, years: int) -> date:
    return add_months(start, years * 12)


def add_working_days(start: date, days: int) -> date:
    """Прибавить рабочие дни по производственному календарю.

    Нерабочими считаются суббота, воскресенье и нерабочие праздничные дни
    (ст. 112 ТК) с переносами — календарь 2026–2027 лежит в
    `app.verification.holidays` и сверен с опубликованными нормами
    рабочего времени. Для годов вне этого диапазона остаются только
    субботы и воскресенья, и это попадает в `caveats` ответа.
    """
    current = start
    left = days
    while left > 0:
        current += timedelta(days=1)
        if is_working_day(current):
            left -= 1
    return current


def roll_to_working_day(day: date) -> date:
    """Первый рабочий день, начиная с указанного (ч. 4 ст. 128 УПК)."""
    current = day
    while not is_working_day(current):
        current += timedelta(days=1)
    return current


def compute_expiry(rule: DeadlineRule, start: date) -> date:
    """Дата окончания срока по правилу.

    Для гражданских и арбитражных правил поведение прежнее: отсчёт с
    переданной даты, без переноса выходных. Уголовные правила сами
    объявляют `start_next_day` и `roll_to_working_day`, поэтому старые
    вызовы не меняют результат.
    """
    if rule.working_days and rule.days:
        return add_working_days(start, rule.days)
    result = start + timedelta(days=1) if rule.start_next_day else start
    if rule.years:
        result = add_years(result, rule.years)
    if rule.months:
        result = add_months(result, rule.months)
    if rule.days:
        result = result + timedelta(days=rule.days)
    if rule.hours:
        # date не хранит время: 48 часов = 2 календарных суток. Остаток
        # часов не отбрасывается молча — он попадает в caveats ответа.
        result = result + timedelta(days=rule.hours // 24)
    if rule.roll_to_working_day:
        result = roll_to_working_day(result)
    return result


# --- разбор входа ---------------------------------------------------------


@dataclass(frozen=True)
class DeadlineInput:
    """Что известно о сроке из материалов дела.

    Даты — в ISO (`YYYY-MM-DD`). `filed_date` — когда документ реально
    подан (для давности — дата иска, для жалобы — дата подачи).

    `detained` и `copy_served_date` нужны только для уголовной апелляции:
    осуждённый под стражей считает 15 суток со дня вручения копии
    приговора. Без даты вручения результат `unknown`.
    """

    kind: DeadlineKind
    start_date: str
    filed_date: str
    process: Process | None = None
    scope: str | None = None
    rule_id: str | None = None
    detained: bool = False
    copy_served_date: str | None = None
    notes: tuple[str, ...] = ()


@dataclass
class DeadlineReport:
    status: Literal["ok", "near", "expired", "unknown"]
    kind: str
    rule: dict[str, Any] | None
    start_date: str | None = None
    filed_date: str | None = None
    expires_on: str | None = None
    days_left: int | None = None
    reasons: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    evidence_status: str = "edition_unverified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "kind": self.kind,
            "rule": self.rule,
            "start_date": self.start_date,
            "filed_date": self.filed_date,
            "expires_on": self.expires_on,
            "days_left": self.days_left,
            "reasons": list(self.reasons),
            "caveats": list(self.caveats),
            "evidence_status": self.evidence_status,
            "verified": False,
        }


NEAR_DAYS = 30


def _parse(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip())
    except Exception:  # noqa: BLE001
        return None


def _unknown(
    *,
    rule: DeadlineRule,
    kind: str,
    reasons: list[str],
    caveats: list[str],
    start_date: str | None = None,
    filed_date: str | None = None,
) -> DeadlineReport:
    return DeadlineReport(
        status="unknown",
        kind=kind,
        rule=rule.to_dict(),
        start_date=start_date,
        filed_date=filed_date,
        reasons=reasons,
        caveats=caveats,
    )


def _criminal_start(
    rule: DeadlineRule, data: DeadlineInput, caveats: list[str]
) -> tuple[date | None, DeadlineReport | None]:
    """Точка отсчёта для уголовного срока с учётом содержания под стражей."""
    if rule.kind != "criminal_appeal" or not data.detained:
        if rule.kind == "criminal_appeal" and data.copy_served_date:
            caveats.append(
                "передана дата вручения копии приговора, но признак содержания под стражей "
                "не установлен: срок считается со дня постановления приговора"
            )
        return _parse(data.start_date), None

    copy_date = _parse(data.copy_served_date or "")
    if copy_date is None:
        if not data.copy_served_date:
            reason = (
                "copy_served_date_missing: для содержащегося под стражей срок апелляции "
                "исчисляется со дня вручения копии приговора; дата вручения не передана"
            )
        else:
            reason = (
                "copy_served_date_not_parsed: дата вручения копии приговора должна быть "
                "в формате ГГГГ-ММ-ДД"
            )
        return None, _unknown(
            rule=rule,
            kind=data.kind,
            reasons=[reason],
            caveats=caveats,
            start_date=data.start_date or None,
            filed_date=data.filed_date or None,
        )
    return copy_date, None


def evaluate(data: DeadlineInput, *, near_days: int = NEAR_DAYS) -> DeadlineReport:
    """Посчитать срок и сравнить с фактической датой подачи. Ничего не выдумывает."""
    rule = (
        rule_by_id(data.rule_id)
        if data.rule_id
        else resolve_rule(data.kind, data.process, scope=data.scope)
    )
    if rule is None:
        return DeadlineReport(
            status="unknown",
            kind=data.kind,
            rule=None,
            reasons=["rule_not_found: подходящая норма не найдена, срок не считается"],
        )

    caveats = list(rule.caveats)
    if rule.start_next_day:
        caveats.append("течение срока начинается со следующих суток (ст. 128 УПК РФ)")
    if rule.roll_to_working_day:
        caveats.append(
            "окончание срока в нерабочий день переносится на первый рабочий день "
            "(ч. 4 ст. 128 УПК РФ)"
        )
    if rule.hours:
        caveats.append(
            "срок в часах считается по календарным суткам: время фактического события "
            "не учитывается, нужна сверка с протоколом"
        )
    if rule.reasonable_time:
        return _unknown(
            rule=rule,
            kind=data.kind,
            reasons=[
                f"term_not_fixed: срок не установлен законом ({rule.article}); "
                "применяется критерий разумности, поэтому точная дата не рассчитывается"
            ],
            caveats=caveats,
            start_date=data.start_date or None,
            filed_date=data.filed_date or None,
        )

    start, early = _criminal_start(rule, data, caveats)
    if early is not None:
        return early
    filed = _parse(data.filed_date)
    if start is None or filed is None:
        return _unknown(
            rule=rule,
            kind=data.kind,
            reasons=["date_not_parsed: нужны даты в формате ГГГГ-ММ-ДД"],
            caveats=caveats,
            start_date=data.start_date or None,
            filed_date=data.filed_date or None,
        )

    expires = compute_expiry(rule, start)
    days_left = (expires - filed).days
    if rule.working_days or rule.roll_to_working_day:
        calendar_state = calendar_status(expires.year)
        if calendar_state == "unknown":
            caveats.append(
                f"нерабочие дни {expires.year} года неизвестны: учтены только суббота и воскресенье"
            )
        elif calendar_state == "partially_assumed":
            caveats.append(
                f"нерабочие дни {expires.year} года сверены частично: переносы могут отличаться"
            )
        else:
            caveats.append("нерабочие дни учтены по производственному календарю")
    if rule.kind == "admin_limitation" and data.scope is None:
        caveats.append("не указано, рассматривает ли дело судья: взят общий срок 60 дней")

    if days_left < 0:
        status: Literal["ok", "near", "expired"] = "expired"
        reasons = [f"срок истёк {abs(days_left)} дн. назад ({expires.isoformat()})"]
    elif days_left <= near_days:
        status = "near"
        reasons = [f"до истечения срока осталось {days_left} дн. ({expires.isoformat()})"]
    else:
        status = "ok"
        reasons = [f"срок не истёк, осталось {days_left} дн. ({expires.isoformat()})"]

    return DeadlineReport(
        status=status,
        kind=data.kind,
        rule=rule.to_dict(),
        start_date=start.isoformat(),
        filed_date=filed.isoformat(),
        expires_on=expires.isoformat(),
        days_left=days_left,
        reasons=reasons,
        caveats=caveats,
    )


def evaluate_many(items: list[DeadlineInput]) -> list[DeadlineReport]:
    return [evaluate(item) for item in items]


def gate_outcome(reports: list[DeadlineReport]) -> tuple[str, str]:
    """Свернуть отчёты в исход гейта: fail / warn / pass / unknown.

    Правило: пропущенный срок — это `fail` (документ не примут), близкий
    срок — `warn` (нужно действие), отсутствие данных — `unknown`, а не
    «всё хорошо». Пустой список — `unknown`: нечего проверять.
    """
    if not reports:
        return "unknown", "dates_not_provided: сроки не переданы в проверку"
    statuses = {r.status for r in reports}
    if "expired" in statuses:
        expired = [r for r in reports if r.status == "expired"]
        expired_rule = expired[0].rule
        if expired_rule is None:
            return "unknown", "rule_not_resolved: истёкший срок без нормы"
        return "fail", f"срок истёк: {expired[0].kind} ({expired_rule['article']})"
    if "near" in statuses:
        near = [r for r in reports if r.status == "near"]
        return "warn", f"срок истекает: {near[0].kind}, осталось {near[0].days_left} дн."
    if statuses == {"unknown"}:
        return "unknown", "срок не определён: данных для расчёта нет"
    return "pass", "сроки соблюдены"
