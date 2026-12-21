"""FAV: контракты представления фактов и событий.

Главное решение продукта: **первична факт-упоминание (FactMention)**,
событие (UniqueEvent) — производная сущность, а связь между ними
(EventLink) хранится отдельно и имеет собственный статус.

Почему так, а не «событие сразу»:

* упоминание привязано к точному месту текста, поэтому его можно проверить
  цитатой и смещением — это единственная проверяемая единица;
* одно и то же событие в разных документах описано по-разному, и решение
  «это одно событие» — юридический вывод, а не факт текста; поэтому оно
  живёт в EventLink со статусом и автором решения;
* ошибка склейки (over-merge) необратима, если события уже слиты:
  восстановить границу можно только по упоминаниям, которые нельзя удалять.

Модуль содержит только типы и инварианты. Хранилище, метрики и линковка
живут в соседних модулях и обязаны использовать эти типы, а не свои.

Инвариант, который нельзя проверить здесь: ``text[start:end] == quote``.
Он проверяется в хранилище, где доступен исходный текст версии документа
(``TextVersion.text``), и обязан проверяться при каждой записи упоминания.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum, unique
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: Версия схемы разметки. Меняется при изменении смысла полей, а не при
#: добавлении необязательного поля: иначе старые разметки станут «другой
#: задачей» и метрики перестанут быть сравнимыми.
LABEL_SCHEMA_VERSION = "fav-labels-1.0"

#: Версия валидатора. Позволяет отличить «данные другие» от «правила другие»
#: при разборе расхождений между прогонами.
VALIDATOR_VERSION = "fav-validator-1.0"

#: Идентификаторы — строки, а не UUID: gold-файлы приходят извне, и жёсткий
#: формат заставил бы переписывать чужие данные при импорте.
Id = Annotated[str, Field(min_length=1, max_length=128)]


class FavModel(BaseModel):
    """База контрактов: неизменяемость и запрет лишних полей.

    ``extra="forbid"`` ловит опечатку в имени поля на входе, вместо того
    чтобы молча потерять данные. ``frozen=True`` не даёт «поправить»
    упоминание на месте: любое изменение — новая версия записи.

    Обрезка пробелов намеренно НЕ включена: цитата — это точный отрезок
    текста, и ``str_strip_whitespace`` сломал бы инвариант
    ``text[start:end] == quote`` на цитатах, начинающихся или
    заканчивающихся пробелом.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


@unique
class LabelSource(StrEnum):
    """Откуда взялась разметка.

    Silver и Gold — разные сущности, а не степени уверенности одной.
    Gold extraction (что именно написано в тексте) и Gold legal (какой
    юридический вывод верен) тоже различаются: совпадение текста не
    означает правильность вывода. Автоматический переход Silver в Gold
    запрещён на уровне ``assert_gold_annotation``.
    """

    SILVER = "SILVER"
    GOLD_EXTRACTION = "GOLD_EXTRACTION"
    GOLD_LEGAL = "GOLD_LEGAL"


@unique
class LinkStatus(StrEnum):
    """Статус связи «упоминание → событие».

    CONFIRMED — решение принято и обосновано (детерминированно или человеком).
    PROPOSED — вероятностная гипотеза; не влияет на выводы до подтверждения.
    REQUIRES_REVIEW — нужен человек; единственный статус, который может
    перейти в CONFIRMED после проверки.
    SEPARATE — проверено: это разные события.
    CONFLICT — данные противоречат друг другу, автоматика бессильна.
    UNRESOLVED — недостаточно данных, решение отложено.
    """

    LINK_CONFIRMED = "LINK_CONFIRMED"
    LINK_PROPOSED = "LINK_PROPOSED"
    LINK_REQUIRES_REVIEW = "LINK_REQUIRES_REVIEW"
    LINK_SEPARATE = "LINK_SEPARATE"
    LINK_CONFLICT = "LINK_CONFLICT"
    LINK_UNRESOLVED = "LINK_UNRESOLVED"


#: Разрешённые переходы статуса связи. Терминальные статусы не меняются:
#: «подтверждено» и «раздельно» — это решения, а не промежуточные состояния.
ALLOWED_LINK_TRANSITIONS: dict[LinkStatus, frozenset[LinkStatus]] = {
    LinkStatus.LINK_PROPOSED: frozenset({LinkStatus.LINK_REQUIRES_REVIEW}),
    LinkStatus.LINK_REQUIRES_REVIEW: frozenset(
        {
            LinkStatus.LINK_CONFIRMED,
            LinkStatus.LINK_SEPARATE,
            LinkStatus.LINK_CONFLICT,
            LinkStatus.LINK_UNRESOLVED,
        }
    ),
    LinkStatus.LINK_UNRESOLVED: frozenset(
        {LinkStatus.LINK_REQUIRES_REVIEW, LinkStatus.LINK_SEPARATE, LinkStatus.LINK_CONFLICT}
    ),
    LinkStatus.LINK_CONFIRMED: frozenset(),
    LinkStatus.LINK_SEPARATE: frozenset(),
    LinkStatus.LINK_CONFLICT: frozenset(),
}


def can_transition(old: LinkStatus, new: LinkStatus) -> bool:
    """Проверить допустимость перехода статуса связи."""
    return new in ALLOWED_LINK_TRANSITIONS[old]


@unique
class DependencyKind(StrEnum):
    """Степень независимости источника (по мотивам PROV-O).

    Копия протокола из другого дела не подтверждает факт: она произведена
    от того же источника. Без этого различия «три документа говорят одно»
    превращается в ложное подтверждение.
    """

    INDEPENDENT = "INDEPENDENT"
    DERIVED = "DERIVED"
    PARTIALLY_DEPENDENT = "PARTIALLY_DEPENDENT"
    UNKNOWN = "UNKNOWN"


@unique
class DatePrecision(StrEnum):
    """Точность даты. Диапазон и «примерно» нельзя сравнивать как точную дату."""

    DAY = "DAY"
    MONTH = "MONTH"
    YEAR = "YEAR"
    UNKNOWN = "UNKNOWN"


@unique
class DateKind(StrEnum):
    """Что именно за дата: документа, события, заседания или решения.

    Смешение этих дат — типовая ошибка: дата составления протокола не равна
    дате описанного в нём события, и «через 3 дня» считается от разных точек.
    """

    DOCUMENT_DATE = "DOCUMENT_DATE"
    EVENT_DATE = "EVENT_DATE"
    HEARING_DATE = "HEARING_DATE"
    DECISION_DATE = "DECISION_DATE"
    UNKNOWN = "UNKNOWN"


@unique
class ReviewAction(StrEnum):
    """Действие человека над кластером или упоминанием."""

    CONFIRM = "CONFIRM"
    REJECT = "REJECT"
    SPLIT = "SPLIT"
    MERGE = "MERGE"
    UNRESOLVED = "UNRESOLVED"
    ADD_FACT = "ADD_FACT"


@unique
class TargetKind(StrEnum):
    """Тип объекта, к которому относится действие проверки."""

    MENTION = "MENTION"
    EVENT = "EVENT"
    LINK = "LINK"
    CLUSTER = "CLUSTER"


@unique
class DecisionMethod(StrEnum):
    """Чем принято решение о связи.

    PROBABILISTIC требует утверждённой политики: до APPROVED вероятностная
    линковка не имеет права создавать CONFIRMED.
    """

    DETERMINISTIC = "DETERMINISTIC"
    PROBABILISTIC = "PROBABILISTIC"
    HUMAN = "HUMAN"


class TextSpan(FavModel):
    """Место в тексте версии документа. Единственная проверяемая привязка."""

    start: int = Field(ge=0, description="Смещение от начала текста, включительно")
    end: int = Field(gt=0, description="Смещение конца, не включается")
    quote: str = Field(min_length=1, description="Точный текст отрезка")
    page: int | None = Field(default=None, ge=0, description="0-based страница, если известна")

    @model_validator(mode="after")
    def _check_bounds(self) -> Self:
        if self.end <= self.start:
            msg = f"end ({self.end}) должен быть больше start ({self.start})"
            raise ValueError(msg)
        if len(self.quote) != self.end - self.start:
            msg = (
                f"длина цитаты ({len(self.quote)}) не равна длине отрезка "
                f"({self.end - self.start}); цитата должна совпадать с текстом"
            )
            raise ValueError(msg)
        return self


class FactDate(FavModel):
    """Дата с типом и точностью: «примерно в марте» — не 01.03."""

    raw: str = ""
    value: date | None = None
    precision: DatePrecision = DatePrecision.UNKNOWN
    kind: DateKind = DateKind.UNKNOWN

    @model_validator(mode="after")
    def _check_precision(self) -> Self:
        if self.precision is DatePrecision.UNKNOWN and self.value is not None:
            msg = "при точности UNKNOWN значение даты должно быть пустым"
            raise ValueError(msg)
        if self.precision is not DatePrecision.UNKNOWN and self.value is None:
            msg = f"для точности {self.precision} нужно значение даты"
            raise ValueError(msg)
        return self


class SourceDocument(FavModel):
    """Документ-источник. ``case_family_id`` связывает версии одного дела."""

    source_id: Id
    case_id: Id
    case_family_id: Id
    filename: str = ""
    sha256: str = Field(default="", pattern=r"^[0-9a-f]{64}$")
    doc_type: str = ""
    pages: int = Field(default=0, ge=0)
    dependency: DependencyKind = DependencyKind.UNKNOWN
    root_source_id: Id | None = Field(
        default=None, description="Источник, от которого произведён этот документ"
    )
    added_at: datetime


class TextVersion(FavModel):
    """Версия текста документа с картой страниц.

    ``page_offsets`` — пары (start, end) по страницам в порядке следования.
    Нужна, чтобы страница вычислялась из смещения, а не хранилась отдельно
    и не расходилась с текстом. Пустая страница допустима и описывается
    диапазоном нулевой длины: смещений на ней нет, но нумерация страниц
    не сдвигается.
    """

    version_id: Id
    source_id: Id
    text: str
    page_offsets: list[tuple[int, int]] = Field(default_factory=list)
    created_at: datetime
    supersedes: Id | None = None

    @model_validator(mode="after")
    def _check_offsets(self) -> Self:
        previous_end = 0
        for index, (start, end) in enumerate(self.page_offsets):
            if start < 0 or end < start:
                msg = f"страница {index}: некорректный диапазон ({start}, {end})"
                raise ValueError(msg)
            if start < previous_end:
                msg = f"страница {index}: диапазоны страниц пересекаются или не упорядочены"
                raise ValueError(msg)
            if end > len(self.text):
                msg = f"страница {index}: конец {end} за пределами текста ({len(self.text)})"
                raise ValueError(msg)
            previous_end = end
        return self


class AnnotationVersion(FavModel):
    """Версия разметки: кто, по какой схеме и на какой основе размечал.

    ``parent_annotation_id`` — предыдущая версия той же разметки.
    """

    annotation_id: Id
    case_id: Id
    case_family_id: Id
    source: LabelSource
    label_schema_version: str = LABEL_SCHEMA_VERSION
    validator_version: str = VALIDATOR_VERSION
    parent_annotation_id: Id | None = None
    annotator_id: str = ""
    created_at: datetime
    supersedes: Id | None = None
    note: str = ""

    @property
    def is_gold(self) -> bool:
        """Является ли разметка золотой (любого из двух видов)."""
        return self.source is not LabelSource.SILVER


class FactMention(FavModel):
    """Первичная единица: конкретное упоминание факта в конкретном тексте."""

    mention_id: Id
    case_id: Id
    case_family_id: Id
    annotation_id: Id
    source_id: Id
    text_version_id: Id
    span: TextSpan
    fact_type: str = Field(min_length=1)
    subject: str = ""
    predicate: str = ""
    object_text: str = ""
    amount: float | None = Field(default=None, ge=0)
    dates: list[FactDate] = Field(default_factory=list)
    participants: list[str] = Field(default_factory=list)
    negation: bool = False
    label_source: LabelSource = LabelSource.SILVER
    label_schema_version: str = LABEL_SCHEMA_VERSION
    validator_version: str = VALIDATOR_VERSION
    created_at: datetime

    @property
    def is_gold(self) -> bool:
        return self.label_source is not LabelSource.SILVER


class UniqueEvent(FavModel):
    """Производная единица: событие, собранное из упоминаний.

    ``parent_event_id`` задаёт составное событие (например, «поставка»,
    внутри которой «отгрузка» и «приёмка»). Родитель не отменяет дочерние:
    оба уровня остаются в данных.
    """

    event_id: Id
    case_id: Id
    case_family_id: Id
    event_type: str = Field(min_length=1)
    summary: str = ""
    mention_ids: list[Id] = Field(min_length=1)
    parent_event_id: Id | None = None
    dates: list[FactDate] = Field(default_factory=list)
    amount: float | None = Field(default=None, ge=0)
    participants: list[str] = Field(default_factory=list)
    created_at: datetime

    @model_validator(mode="after")
    def _check_composite(self) -> Self:
        if self.parent_event_id is not None and self.parent_event_id == self.event_id:
            msg = "событие не может быть родителем само себе"
            raise ValueError(msg)
        if len(set(self.mention_ids)) != len(self.mention_ids):
            msg = "mention_ids содержит повторы"
            raise ValueError(msg)
        return self


class EventLink(FavModel):
    """Связь упоминания с событием. Отдельная сущность, а не поле события."""

    link_id: Id
    case_id: Id
    case_family_id: Id
    event_id: Id
    mention_id: Id
    status: LinkStatus
    method: DecisionMethod
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    policy_version: str = ""
    rationale: str = ""
    decided_by: str | None = None
    decided_at: datetime | None = None
    created_at: datetime
    supersedes: Id | None = None

    @model_validator(mode="after")
    def _check_status(self) -> Self:
        if self.status is LinkStatus.LINK_PROPOSED and self.score is None:
            msg = "LINK_PROPOSED требует числовую оценку score"
            raise ValueError(msg)
        needs_author = self.decided_by is None or self.decided_at is None
        if self.status is LinkStatus.LINK_CONFIRMED and needs_author:
            msg = "LINK_CONFIRMED требует decided_by и decided_at"
            raise ValueError(msg)
        if self.method is DecisionMethod.PROBABILISTIC and self.policy_version == "":
            msg = "вероятностная связь требует policy_version"
            raise ValueError(msg)
        return self

    @property
    def affects_output(self) -> bool:
        """Влияет ли связь на вывод. Гипотезы — нет, только подтверждённые связи."""
        return self.status is LinkStatus.LINK_CONFIRMED


class EventLinkDecision(FavModel):
    """Записанное решение по связи: кто, когда, на каком основании."""

    decision_id: Id
    link_id: Id
    from_status: LinkStatus
    to_status: LinkStatus
    method: DecisionMethod
    actor: str = Field(min_length=1)
    role: str = ""
    reason: str = ""
    approval_ref: str | None = Field(
        default=None, description="Ссылка на утверждённую политику для вероятностных решений"
    )
    decided_at: datetime

    @model_validator(mode="after")
    def _check_transition(self) -> Self:
        if not can_transition(self.from_status, self.to_status):
            msg = f"недопустимый переход {self.from_status} -> {self.to_status}"
            raise ValueError(msg)
        probabilistic_confirm = (
            self.method is DecisionMethod.PROBABILISTIC
            and self.to_status is LinkStatus.LINK_CONFIRMED
        )
        if probabilistic_confirm and not self.approval_ref:
            msg = "вероятностное подтверждение требует approval_ref"
            raise ValueError(msg)
        return self


class ReviewEvent(FavModel):
    """Действие человека. Единственный способ изменить решение по связи."""

    review_id: Id
    case_id: Id
    target_kind: TargetKind
    target_id: Id
    action: ReviewAction
    actor: str = Field(min_length=1)
    role: str = ""
    reason: str = ""
    payload: dict[str, str] = Field(default_factory=dict)
    created_at: datetime


class GoldMention(FavModel):
    """Золотое упоминание: эталон извлечения, а не вывод по праву."""

    gold_id: Id
    annotation_id: Id
    case_id: Id
    mention_id: Id | None = None
    fact_type: str = Field(min_length=1)
    span: TextSpan
    #: Первая сумма факта. Одного поля мало: в предложении бывает несколько
    #: сумм (долг, копейки, пошлина), и все они — части одного факта.
    amount: float | None = Field(default=None, ge=0)
    amounts: list[Annotated[float, Field(ge=0)]] = Field(default_factory=list)
    #: Дата как написано в тексте («с июня по декабрь 2010 года») и она же в
    #: ISO, если распознаётся. В обезличенных выгрузках даты заменены на
    #: <ДАТА10>, и требовать ISO от разметчика бессмысленно.
    date_text: str = ""
    fact_date: date | None = None
    parties: list[str] = Field(default_factory=list)
    negation: bool = False
    is_negative_example: bool = False
    note: str = ""

    @model_validator(mode="before")
    @classmethod
    def _align_amounts(cls, data: object) -> object:
        """Держать ``amount`` и ``amounts`` согласованными.

        Старые разметки приходят с одной суммой, новые могут принести
        список. Расхождение между «главной» суммой и списком сделало бы
        метрики несравнимыми, поэтому приводим к одному виду при разборе.
        """
        if not isinstance(data, dict):
            return data
        values = dict(data)
        amounts = list(values.get("amounts") or [])
        amount = values.get("amount")
        if amount is None and amounts:
            values["amount"] = amounts[0]
        elif amount is not None and not amounts:
            amounts = [amount]
        values["amounts"] = amounts
        return values


class GoldLink(FavModel):
    """Золотая связь: правильный ответ на вопрос «одно ли это событие»."""

    gold_id: Id
    annotation_id: Id
    case_id: Id
    mention_id: Id
    event_id: Id
    expected_status: LinkStatus
    note: str = ""


class GoldEvent(FavModel):
    """Золотое событие: эталон агрегации упоминаний."""

    gold_id: Id
    annotation_id: Id
    case_id: Id
    event_type: str = Field(min_length=1)
    mention_ids: list[Id] = Field(min_length=1)
    parent_event_id: Id | None = None
    note: str = ""

    @model_validator(mode="after")
    def _check_mentions(self) -> Self:
        if len(set(self.mention_ids)) != len(self.mention_ids):
            msg = "mention_ids содержит повторы"
            raise ValueError(msg)
        return self


def assert_gold_annotation(annotation: AnnotationVersion) -> None:
    """Не дать выдать Silver за Gold.

    Проверка вызывается при импорте gold-файлов: разметка Silver не может
    использоваться как эталон, даже если её так назвали в файле. Молчаливое
    превращение Silver в Gold обесценило бы все метрики качества.
    """
    if annotation.source is LabelSource.SILVER:
        msg = (
            f"разметка {annotation.annotation_id} имеет источник SILVER "
            "и не может использоваться как Gold"
        )
        raise ValueError(msg)


def assert_gold_separation(extraction: GoldMention, legal: GoldLink) -> None:
    """Gold extraction и Gold legal — разные сущности с разными annotation_id.

    Ссылка «это одно событие» — юридический вывод. Он не может быть получен
    автоматически из эталона извлечения: совпадение текста не доказывает
    тождество событий.
    """
    if extraction.annotation_id == legal.annotation_id:
        msg = (
            "Gold extraction и Gold legal должны ссылаться на разные "
            "annotation_id: вывод по праву не выводится из эталона извлечения"
        )
        raise ValueError(msg)
