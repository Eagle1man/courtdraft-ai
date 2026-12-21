"""Pydantic-модели модуля «Корреспондент» (разделы 4, 10, 14 спецификации).

Модели — единственная точка валидации данных, которые пересекают границу
контуров А и Б. Схемы намеренно строгие (``extra="forbid"``): неизвестное поле
означает расхождение версий контуров, и безопаснее отказаться от пакета, чем
молча потерять часть смысла.

Юридическая граница (раздел 1): модели задания не содержат и не принимают
материалы дела — ФИО, номера дел, суммы, реквизиты эпизодов. Проверка
содержимого задания выполняется санитайзером (``sanitizer.py``); здесь —
структурная валидация, включая запрет номера дела в ``task_id``.
"""

from __future__ import annotations

import re
import secrets
from datetime import date, datetime, timedelta
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Версия протокола обмена. Поле есть в каждом пакете, который пересекает
# границу контуров, и в квитанции: по нему принимается решение о совместимости
# до разбора содержимого.
ProtocolVersion = Literal["correspondent/1"]
PROTOCOL_VERSION: Final[ProtocolVersion] = "correspondent/1"

# Задание живёт не дольше недели (раздел 4): контур Б не копит вечный архив.
TASK_MAX_LIFETIME = timedelta(days=7)

TASK_ID_RE = re.compile(r"^nt_[0-9a-z]{8,32}_\d{8}$")
PACKAGE_ID_RE = re.compile(r"^pkg_[A-Za-z0-9_.-]{1,64}$")
# Суррогатный ключ судьи: ФИО остаётся на контуре А, сюда приходит только хеш.
JUDGE_KEY_RE = re.compile(r"^jg_[0-9a-f]{16,64}$")

# Формы, по которым узнаётся номер дела. Используются и моделями, и санитайзером.
CASE_NUMBER_RE = re.compile(
    r"\b\d{1,2}-\d{1,4}/\d{2,4}\b"
    r"|\b[АA]\d{1,2}-\d+/\d{4}\b"
    r"|\b\d{1,2}-[А-ЯЁA-Z]{2,4}\d{2}-\d+\b"
    r"|\bдел[оа]\s*№"
    r"|\b№\s*\d+[-/]\d+",
    re.IGNORECASE,
)

# Реквизит нормы: «ст. 75 ч.1 п.1 УПК», «статья 199.1 УК РФ».
NORM_REF_RE = re.compile(
    r"^\s*(?:ст\.|статья|статьи)\s*(?P<article>\d+(?:\.\d+)?)"
    r"(?:\s*ч\.\s*(?P<part>\d+(?:\.\d+)?))?"
    r"(?:\s*п\.\s*(?P<point>[а-яё0-9]+))?"
    r"(?:\s*(?P<code>УК|УПК|ГК|АПК|ГПК|КоАП|ТК|СК|ЖК|НК|УИК))?"
    r"(?:\s*РФ)?\s*$",
    re.IGNORECASE,
)

# Буквенный код нормы (как в реквизите) → код в реестре (раздел 8).
NORM_CODES: dict[str, str] = {
    "УК": "UK",
    "УПК": "UPK",
    "ГК": "GK",
    "ГПК": "GPK",
    "АПК": "APK",
    "КОАП": "KOAP",
    "ТК": "TK",
    "СК": "SK",
    "ЖК": "ZK",
    "НК": "NK",
    "УИК": "UIK",
}


def code_to_id(code: str | None) -> str | None:
    """Буквенный код («УПК») → код реестра («UPK»)."""
    if code is None:
        return None
    return NORM_CODES.get(code.strip().upper().replace("Ё", "Е"))


def id_to_code(code_id: str) -> str | None:
    """Код реестра («UPK») → буквенный код («УПК») для сборки реквизита."""
    normalized = code_id.strip().upper()
    for letter, value in NORM_CODES.items():
        if value == normalized:
            return letter
    return None


def norm_article(ref: str) -> str | None:
    """Номер статьи из реквизита либо ``None``, если реквизит не распознан."""
    match = NORM_REF_RE.match(ref)
    return match.group("article") if match is not None else None


def norm_code(ref: str) -> str | None:
    """Код реестра из реквизита («ст. 75 УПК» → «UPK»)."""
    match = NORM_REF_RE.match(ref)
    if match is None:
        return None
    return code_to_id(match.group("code"))


def norm_signature(ref: str) -> tuple[str, str] | None:
    """Уровень статьи для сопоставления: («UPK», «75»).

    Раздел 6: практика запрашивается и сопоставляется по статье, а не по
    части-пункту. «ст. 75 ч.1 УПК» и «ст. 75 УПК» — одна сигнатура.
    """
    article = norm_article(ref)
    code = norm_code(ref)
    if article is None or code is None:
        return None
    return code, article


def article_sort_key(article: str) -> tuple[int, ...]:
    """Ключ сортировки «75» < «75.1» < «76» без строкового сравнения."""
    return tuple(int(part) for part in article.split("."))


def generate_task_id(on: date | None = None) -> str:
    """Суррогатный идентификатор задания: случайная часть + дата, без номера дела."""
    day = on or date.today()
    return f"nt_{secrets.token_hex(4)}_{day:%Y%m%d}"


def _require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("дата-время должна содержать часовой пояс")
    return value


class Filters(BaseModel):
    """Фильтры поиска практики (раздел 4)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    court_level: tuple[str, ...] = ()
    region: str | None = None
    years: tuple[int, int] | None = None
    practice_kind: tuple[str, ...] = ()

    @field_validator("years")
    @classmethod
    def _check_years(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        if value is None:
            return None
        start, end = value
        if not 1991 <= start <= end <= 2100:
            raise ValueError("диапазон лет должен быть возрастающим и в пределах 1991..2100")
        return value

    @field_validator("region")
    @classmethod
    def _check_region(cls, value: str | None) -> str | None:
        if value is not None and CASE_NUMBER_RE.search(value):
            raise ValueError("регион не должен содержать номер дела")
        return value

    @field_validator("court_level", "practice_kind")
    @classmethod
    def _check_text_list(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for text in value:
            if CASE_NUMBER_RE.search(text):
                raise ValueError("фильтр не должен содержать номер дела")
        return value


class JudgeRef(BaseModel):
    """Судья и суд для «превью» практики, без ФИО (расширение раздела 9).

    Имя судьи остаётся на контуре А: сюда приходят только суррогатный ключ,
    код суда и публичный адрес профиля. URL — без query и fragment, иначе в
    нём можно было бы пронести реквизиты дела.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    judge_key: str
    court_code: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-zА-Яа-яЁё0-9_-]+$")
    profile_url: str
    region: str | None = Field(default=None, max_length=100)
    instance: str | None = Field(default=None, max_length=100)

    @field_validator("judge_key")
    @classmethod
    def _check_key(cls, value: str) -> str:
        if JUDGE_KEY_RE.match(value) is None:
            raise ValueError("judge_key ожидается в виде «jg_<hex>»")
        return value

    @field_validator("court_code")
    @classmethod
    def _check_court(cls, value: str) -> str:
        if CASE_NUMBER_RE.search(value):
            raise ValueError("код суда не должен содержать номер дела")
        return value

    @field_validator("profile_url")
    @classmethod
    def _check_profile(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("допустимы только HTTPS-адреса")
        if "?" in value or "#" in value:
            raise ValueError("адрес профиля судьи — без query и fragment")
        if len(value) > 500:
            raise ValueError("слишком длинный адрес профиля")
        return value


class NormRef(BaseModel):
    """Ссылка на норму с датой, на которую нужна редакция (раздел 4)."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    ref: str = Field(min_length=6, max_length=64)
    edition_as_of: date

    @field_validator("ref")
    @classmethod
    def _check_ref(cls, value: str) -> str:
        if CASE_NUMBER_RE.search(value):
            raise ValueError("реквизит нормы не должен содержать номер дела")
        if NORM_REF_RE.match(value) is None:
            raise ValueError("реквизит нормы ожидается в виде «ст. 158 ч.2 УК»")
        if norm_code(value) is None:
            raise ValueError("в реквизите не указан кодекс (УК, УПК, ГК, ГПК, АПК …)")
        return value

    @field_validator("edition_as_of")
    @classmethod
    def _check_edition_as_of(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("edition_as_of не может быть в будущем")
        return value

    @property
    def article(self) -> str:
        match = NORM_REF_RE.match(self.ref)
        if match is None:  # pragma: no cover - защищено валидатором
            raise ValueError("реквизит нормы не распознан")
        return match.group("article")

    @property
    def code(self) -> str | None:
        return norm_code(self.ref)


class TaskV2(BaseModel):
    """Задание контура А контуру Б (раздел 4).

    Режим ``case`` — основной: одно задание на конкретное дело. В задании
    остаются только реквизиты норм, фильтры и терминологический ``focus``;
    материалы дела (ФИО, суммы, номера) не передаются — это проверяет
    санитайзер, а ``no_case_context`` фиксирует инвариант структурно.

    Режим ``package`` — опция: несколько заданий группируются под общим
    ``package_id`` ради дедупликации и учёта нагрузки. Пакет не даёт права
    приносить в задание контекст дела.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    protocol: ProtocolVersion = PROTOCOL_VERSION
    task_id: str
    type: Literal["NORM_PRACTICE"] = "NORM_PRACTICE"
    # Режим по умолчанию — «по делу»; пакет подключается явно.
    mode: Literal["case", "package"] = "case"
    created_at: datetime
    expires_at: datetime
    # Номер пакета: обязателен для mode="package"; в mode="case" — необязательная
    # группировка (дедупликация, нагрузка), поэтому допустимы и None, и значение.
    package_id: str | None = None
    norms: list[NormRef] = Field(min_length=1, max_length=500)
    filters: Filters = Field(default_factory=Filters)
    focus: str = Field(min_length=3, max_length=300)
    # Расширение: практика конкретного судьи (ключ + публичный профиль, без ФИО).
    judge: JudgeRef | None = None
    scope: Literal["open_only"] = "open_only"
    # Инвариант режима: задание вне контекста дела. False — отказ валидации.
    no_case_context: Literal[True] = True

    @field_validator("task_id")
    @classmethod
    def _check_task_id(cls, value: str) -> str:
        if CASE_NUMBER_RE.search(value):
            raise ValueError("task_id не должен содержать номер дела")
        if TASK_ID_RE.match(value) is None:
            raise ValueError("task_id ожидается в виде «nt_7f3a9c2e_20261210»")
        return value

    @field_validator("package_id")
    @classmethod
    def _check_package_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_package_id(value)

    @field_validator("created_at", "expires_at")
    @classmethod
    def _check_aware(cls, value: datetime) -> datetime:
        return _require_aware(value)

    @field_validator("focus")
    @classmethod
    def _check_focus(cls, value: str) -> str:
        if CASE_NUMBER_RE.search(value):
            raise ValueError("focus не должен содержать номер дела")
        return value

    @model_validator(mode="after")
    def _check_mode(self) -> Self:
        # Пакет — опция, но его номер — обязательный реквизит самого пакета:
        # без него задания не сгруппировать и дедупликацию не посчитать.
        if self.mode == "package" and self.package_id is None:
            raise ValueError("режим package требует package_id: иначе задания не сгруппировать")
        return self

    @model_validator(mode="after")
    def _check_window(self) -> Self:
        lifetime = self.expires_at - self.created_at
        if lifetime <= timedelta(0):
            raise ValueError("expires_at должен быть позже created_at")
        if lifetime > TASK_MAX_LIFETIME:
            raise ValueError("срок жизни задания не может превышать 7 дней")
        return self


def _validate_package_id(value: str) -> str:
    if CASE_NUMBER_RE.search(value):
        raise ValueError("package_id не должен содержать номер дела")
    if PACKAGE_ID_RE.match(value) is None:
        raise ValueError("package_id ожидается в виде «pkg_week_2026-W50»")
    return value


ReceiptState = Literal["accepted", "running", "done", "failed", "expired"]


class Receipt(BaseModel):
    """Квитанция контура Б о судьбе задания (протокол обмена v1).

    Квитанция — служебная запись внутри папки обмена, а не пакет для контура А:
    она не содержит ни задания, ни результата, поэтому подписывается не HMAC,
    а самим фактом нахождения в шифрованной папке. Состояния терминальны:
    ``done``, ``failed`` и ``expired`` повторно не обрабатываются.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    protocol: ProtocolVersion = PROTOCOL_VERSION
    task_id: str
    state: ReceiptState
    ts: datetime
    # Причина отказа — без содержимого задания и материалов дела.
    error: str | None = Field(default=None, max_length=1000)

    @field_validator("task_id")
    @classmethod
    def _check_task_id(cls, value: str) -> str:
        if CASE_NUMBER_RE.search(value):
            raise ValueError("task_id не должен содержать номер дела")
        if TASK_ID_RE.match(value) is None:
            raise ValueError("task_id ожидается в виде «nt_7f3a9c2e_20261210»")
        return value

    @field_validator("ts")
    @classmethod
    def _check_aware(cls, value: datetime) -> datetime:
        return _require_aware(value)

    @model_validator(mode="after")
    def _check_error(self) -> Self:
        # Ошибка допустима только у неудачного задания: иначе квитанция
        # противоречит собственному состоянию.
        if self.error is not None and self.state != "failed":
            raise ValueError("error допустим только в состоянии failed")
        return self


class DocCandidate(BaseModel):
    """Результат разбора страницы источника (раздел 10). Неизменяемый."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    kind: Literal["norm", "practice", "plenum", "review"]
    requisites: dict[str, object] = Field(default_factory=dict)
    text: str = Field(min_length=1)
    trust: Literal["official", "aggregator"]

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        # Только HTTPS: источник не должен отдавать контент по открытому каналу.
        if not value.startswith("https://"):
            raise ValueError("допустимы только HTTPS-адреса")
        if len(value) > 2048:
            raise ValueError("слишком длинный адрес")
        return value


class CurrentEdition(BaseModel):
    """Текущая редакция нормы в манифесте (раздел 14)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    in_force_from: date | None = None
    anchor_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


_NORM_STATUS_RE = re.compile(
    r"^(?:unchanged_since|changed_after)_\d{4}-\d{2}-\d{2}$"
    r"|^revoked$"
    r"|^not_found$"
    r"|^no_registry_entry$"
    r"|^unknown$"
)


class NormResult(BaseModel):
    """Результат сверки одной нормы с реестром (раздел 7.3, 14)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ref: str
    status: str
    change_date: date | None = None
    flag: Literal["effective_unknown"] | None = None
    comment: str | None = None
    current_edition: CurrentEdition | None = None

    @field_validator("ref")
    @classmethod
    def _check_ref(cls, value: str) -> str:
        if NORM_REF_RE.match(value) is None:
            raise ValueError("реквизит нормы ожидается в виде «ст. 75 УПК»")
        return value

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: str) -> str:
        if _NORM_STATUS_RE.match(value) is None:
            raise ValueError("неизвестный статус сверки нормы")
        return value

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        if self.status.startswith("changed_after_") and self.change_date is None:
            raise ValueError("changed_after требует change_date")
        if self.status.startswith("unchanged_since_") and self.current_edition is None:
            raise ValueError("unchanged_since требует current_edition")
        return self


class PracticeItem(BaseModel):
    """Карточка судебного акта в манифесте (раздел 11, 14)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    doc_ref: str = Field(pattern=r"^docs_\d{5}$")
    title: str = Field(min_length=10, max_length=500)
    court: str = Field(min_length=3, max_length=200)
    instance: str = Field(min_length=3, max_length=100)
    date: date
    level: str = Field(min_length=3, max_length=100)
    trust: Literal["official", "aggregator"]
    articles: tuple[str, ...] = Field(min_length=1)
    summary_auto: str = Field(default="", max_length=1500)
    needs_manual_check: bool = False
    case_no: str | None = Field(default=None, max_length=64)
    region: str | None = Field(default=None, max_length=100)
    # Расширение: чей это акт и насколько он совпал с нормами задания.
    judge_key: str | None = Field(default=None, pattern=r"^jg_[0-9a-f]{16,64}$")
    norm_overlap: int | None = Field(default=None, ge=0)

    @field_validator("articles")
    @classmethod
    def _check_articles(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for ref in value:
            if NORM_REF_RE.match(ref) is None:
                raise ValueError(f"некорректный реквизит статьи в карточке: {ref!r}")
            if norm_code(ref) is None:
                raise ValueError(f"в реквизите статьи нет кода: {ref!r}")
        return value

    @field_validator("summary_auto")
    @classmethod
    def _check_summary(cls, value: str) -> str:
        # «до 3 предложений» (раздел 14): сводка — навигация, а не пересказ акта.
        sentences = [part for part in re.split(r"(?<=[.!?])\s+", value.strip()) if part]
        if len(sentences) > 3:
            raise ValueError("summary_auto не может содержать больше трёх предложений")
        return value

    @model_validator(mode="after")
    def _check_requisites(self) -> Self:
        # Раздел 11: без трёх обязательных полей (суд, номер, дата) карточка не имеет силы.
        if self.case_no is None and CASE_NUMBER_RE.search(self.title) is None:
            raise ValueError("реквизиты неполные: не найден номер дела")
        if self.date > date.today():
            raise ValueError("дата акта не может быть в будущем")
        return self


class Miss(BaseModel):
    """Не найденное или отклонённое (раздел 14)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    what: str = Field(min_length=3, max_length=500)
    reason: str = Field(min_length=3, max_length=500)
    suggestion: str | None = Field(default=None, max_length=200)


class CaptchaBlocked(BaseModel):
    """Источник, ушедший в cooldown из-за капчи (раздел 9, 14)."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    domain: str = Field(pattern=r"^[a-z0-9ё.\-]+\.[a-zа-яё]{2,}$")
    until: date

    @field_validator("domain")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


class Stats(BaseModel):
    """Счётчики прогона (раздел 14)."""

    model_config = ConfigDict(extra="forbid")

    fetched: int = Field(ge=0)
    new: int = Field(ge=0)
    duplicates: int = Field(ge=0)
    rejected: int = Field(ge=0)


class ResultItem(BaseModel):
    """Результат по одному заданию (раздел 14)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str
    norms: list[NormResult] = Field(default_factory=list)
    practice: list[PracticeItem] = Field(default_factory=list)
    misses: list[Miss] = Field(default_factory=list)
    captcha_blocked: list[CaptchaBlocked] = Field(default_factory=list)
    # Расширение: задание относилось к практике конкретного судьи.
    judge_key: str | None = Field(default=None, pattern=r"^jg_[0-9a-f]{16,64}$")

    @field_validator("task_id")
    @classmethod
    def _check_task_id(cls, value: str) -> str:
        if TASK_ID_RE.match(value) is None:
            raise ValueError("task_id ожидается в виде «nt_7f3a9c2e_20261210»")
        return value

    @model_validator(mode="after")
    def _check_unique(self) -> Self:
        refs = [item.ref for item in self.norms]
        if len(refs) != len(set(refs)):
            raise ValueError("дубликаты норм в результате задания")
        doc_refs = [item.doc_ref for item in self.practice]
        if len(doc_refs) != len(set(doc_refs)):
            raise ValueError("дубликаты документов практики в результате задания")
        domains = [item.domain for item in self.captcha_blocked]
        if len(domains) != len(set(domains)):
            raise ValueError("дубликаты доменов в captcha_blocked")
        return self


class NormText(BaseModel):
    """Текст статьи для ингеста в Qdrant (раздел 15): чанк = одна статья.

    Манифест отвечает на вопрос «менялась ли редакция», а этот объект отдаёт
    сам текст, из которого контур А строит эмбеддинги. ``anchor_hash`` — тот же,
    что в реестре, поэтому чанк можно сверить с версией нормы без повторного
    хеширования на стороне контура А.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    ref: str
    article: str = Field(pattern=r"^\d+(?:\.\d+)?$")
    text: str = Field(min_length=1, max_length=2_000_000)
    anchor_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_url: str
    edition_id: int | None = Field(default=None, ge=1)
    in_force_from: date | None = None
    edition_as_of: date | None = None

    @field_validator("ref")
    @classmethod
    def _check_ref(cls, value: str) -> str:
        if NORM_REF_RE.match(value) is None or norm_code(value) is None:
            raise ValueError("реквизит нормы ожидается в виде «ст. 75 УПК»")
        return value

    @field_validator("source_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("допустимы только HTTPS-адреса")
        return value


class PracticeText(BaseModel):
    """Текст судебного акта для ингеста: чанк = один акт (раздел 15).

    Текст публичный. Имена участников публичного акта — часть источника, а не
    материалы дела адвоката: граница модуля проходит по материалам дела.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    doc_ref: str = Field(pattern=r"^docs_\d{5}$")
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    title: str = Field(min_length=10, max_length=500)
    text: str = Field(min_length=1, max_length=5_000_000)
    source_url: str
    court: str = Field(min_length=3, max_length=200)
    instance: str = Field(min_length=3, max_length=100)
    date: date
    level: str = Field(min_length=3, max_length=100)
    trust: Literal["official", "aggregator"]
    articles: tuple[str, ...] = Field(min_length=1)
    case_no: str | None = Field(default=None, max_length=64)
    region: str | None = Field(default=None, max_length=100)
    judge_key: str | None = Field(default=None, pattern=r"^jg_[0-9a-f]{16,64}$")

    @field_validator("articles")
    @classmethod
    def _check_articles(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for ref in value:
            if NORM_REF_RE.match(ref) is None or norm_code(ref) is None:
                raise ValueError(f"некорректный реквизит статьи: {ref!r}")
        return value

    @field_validator("source_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("допустимы только HTTPS-адреса")
        return value

    @model_validator(mode="after")
    def _check_date(self) -> Self:
        if self.date > date.today():
            raise ValueError("дата акта не может быть в будущем")
        return self


SectionName = Literal["header", "facts", "motivation", "operative"]


class TemplateSection(BaseModel):
    """Раздел шаблона: имя и смещения в тексте акта (расширение раздела 15)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: SectionName
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        if self.end <= self.start:
            raise ValueError("конец раздела должен быть позже начала")
        return self


class DecisionTemplate(BaseModel):
    """Структура решения судьи, а не его текст.

    Нужна контуру А как каркас проекта: какие разделы есть, в каком порядке,
    где начинаются. Текстом этот объект не является — генерации здесь нет.
    Смещения относятся к тексту из ``PracticeText`` с тем же ``doc_ref``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_ref: str = Field(pattern=r"^docs_\d{5}$")
    judge_key: str | None = Field(default=None, pattern=r"^jg_[0-9a-f]{16,64}$")
    kind: Literal["civil", "criminal", "unknown"]
    sections: list[TemplateSection] = Field(default_factory=list)
    missing: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        starts = [section.start for section in self.sections]
        if starts != sorted(starts):
            raise ValueError("разделы шаблона должны идти по порядку")
        return self


class KnowledgeBundle(BaseModel):
    """Пакет текстов, который контур А превращает в эмбеддинги.

    Отдельный файл, а не поле манифеста: тексты большие, а манифест должен
    оставаться коротким и читаемым. Манифест ссылается на пакет через
    ``content_ref``.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    package_id: str
    generated_at: datetime
    norms: list[NormText] = Field(default_factory=list)
    practice: list[PracticeText] = Field(default_factory=list)
    # Каркасы решений по делам судьи; ссылаются на practice[].doc_ref.
    templates: list[DecisionTemplate] = Field(default_factory=list)

    @field_validator("package_id")
    @classmethod
    def _check_package_id(cls, value: str) -> str:
        return _validate_package_id(value)

    @field_validator("generated_at")
    @classmethod
    def _check_aware(cls, value: datetime) -> datetime:
        return _require_aware(value)

    @model_validator(mode="after")
    def _check_unique(self) -> Self:
        refs = [item.ref for item in self.norms]
        if len(refs) != len(set(refs)):
            raise ValueError("дубликаты норм в пакете знаний")
        doc_refs = [item.doc_ref for item in self.practice]
        if len(doc_refs) != len(set(doc_refs)):
            raise ValueError("дубликаты документов практики в пакете знаний")
        known = set(doc_refs)
        for template in self.templates:
            if template.doc_ref not in known:
                raise ValueError(
                    f"шаблон {template.doc_ref} ссылается на отсутствующий текст акта"
                )
        template_refs = [item.doc_ref for item in self.templates]
        if len(template_refs) != len(set(template_refs)):
            raise ValueError("дубликаты шаблонов в пакете знаний")
        return self


class Manifest(BaseModel):
    """Манифест пакета результатов (раздел 14)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    protocol: ProtocolVersion = PROTOCOL_VERSION
    package_id: str
    generated_at: datetime
    tasks_done: int = Field(ge=0)
    results: list[ResultItem]
    stats: Stats
    # Имя файла пакета знаний в той же папке results/ (расширение раздела 15).
    content_ref: str | None = Field(default=None, max_length=200)

    @field_validator("package_id")
    @classmethod
    def _check_package_id(cls, value: str) -> str:
        return _validate_package_id(value)

    @field_validator("content_ref")
    @classmethod
    def _check_content_ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # Только имя файла в results/: ни путей, ни выхода из каталога.
        if "/" in value or "\\" in value or ".." in value or value.startswith("."):
            raise ValueError("content_ref — имя файла в папке results, без путей")
        if not value.endswith(".knowledge.json"):
            raise ValueError("content_ref должен указывать на *.knowledge.json")
        return value

    @field_validator("generated_at")
    @classmethod
    def _check_aware(cls, value: datetime) -> datetime:
        return _require_aware(value)

    @model_validator(mode="after")
    def _check_completeness(self) -> Self:
        if self.tasks_done != len(self.results):
            raise ValueError("tasks_done должен совпадать с числом результатов")
        task_ids = [result.task_id for result in self.results]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("дубликаты task_id в манифесте")
        return self
