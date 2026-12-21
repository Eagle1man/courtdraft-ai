"""Аналитика опубликованной практики по суду и составу (НЕ прогноз исхода).

Модуль отвечает на вопрос «что опубликовано по этому суду/судье и статье»,
а не «чем закончится дело». Поэтому:

* агрегаты считаются по найденной выборке, а не по генеральной совокупности;
* отсутствующее поле не додумывается: исход без маркировки не попадает ни в
  один из исходов, а судья, которого нет в данных, не «угадывается» по тексту;
* если судья не найден, возвращаются агрегаты по суду и явный
  `judge_matched=false` с пояснением в `notes`.

Поиск идёт через существующий `search_practice`, поэтому поведение при
пустой коллекции, недоступных эмбеддингах и ошибке хранилища остаётся
fail-open: пустые агрегаты, дисклеймер и `empty_reason`, без исключения.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.config import Settings
from app.embeddings.base import EmbeddingProvider
from app.rag.practice import PracticeHit, PracticeStore, search_practice
from app.rag.retrieval import tokenize
from app.rag.safe_text import sanitize_context_text
from app.rag.store import SearchFilters

logger = logging.getLogger(__name__)

#: Юридическое предупреждение для интерфейса (п.70 ТЗ).
DISCLAIMER = (
    "Аналитика опубликованных актов; выборка неполная; "
    "не является оценкой судьи и не гарантирует исход."
)

#: Сколько карточек максимум отдаётся в ответе.
MAX_ITEMS = 50
#: Сколько релевантных актов запрашивается у поиска для агрегатов.
SEARCH_TOP_K = 100
#: Сколько повторяющихся формулировок показывать.
MAX_MOTIVATIONS = 5
#: Формулировка попадает в топ, если встретилась хотя бы в двух актах.
_MIN_MOTIVATION_DF = 2

_OUTCOME_BUCKETS = ("satisfied", "denied", "partial", "other")
_APPEAL_BUCKETS = ("upheld", "overturned", "other")

_WORD_RE = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\d+(?:[.,-]\d+)*[а-яa-z]?", re.IGNORECASE)

#: Служебные слова состава: по ним нельзя опознать конкретного судью.
_JUDGE_STOPWORDS = frozenset(
    {
        "суд",
        "судья",
        "судьи",
        "судье",
        "судью",
        "председательствующий",
        "председательствующего",
        "коллегиально",
        "единолично",
        "состав",
        "panel",
        "judge",
    }
)

_JUDGE_KEYS = ("judge", "judges", "judge_name", "presiding_judge")
_APPEAL_KEYS = (
    "appeal_result",
    "appeal_outcome",
    "appeal_status",
    "appeal",
    "instance_result",
)
_ARTICLE_KEYS = ("articles", "article")


class EmptyReason(StrEnum):
    """Машинная причина пустого ответа. Пустая строка — данные есть."""

    NONE = ""
    COURT_REQUIRED = "court_required"
    INVALID_YEAR_RANGE = "invalid_year_range"
    PRACTICE_UNAVAILABLE = "practice_unavailable_or_empty"
    NO_YEAR_MATCHES = "no_year_matches"
    NO_ARTICLE_MATCHES = "no_article_matches"
    NO_MATCHES = "no_matches"


def _zero_outcomes() -> dict[str, int]:
    return dict.fromkeys(_OUTCOME_BUCKETS, 0)


def _zero_appeal() -> dict[str, int]:
    return dict.fromkeys(_APPEAL_BUCKETS, 0)


@dataclass(frozen=True)
class Motivation:
    """Повторяющаяся формулировка из summary/quote найденных актов."""

    text: str
    count: int

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "count": self.count}


@dataclass(frozen=True)
class PracticeItem:
    """Карточка найденного акта: реквизиты и точка проверки."""

    chunk_id: str
    document_id: str
    case_ref: str
    court: str
    judge: str
    composition: str
    instance: str
    region: str
    year: int | None
    decision_date: str | None
    outcome: str
    appeal: str
    summary: str
    quote: str
    official: bool
    official_marked: bool
    kind: str
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "case_ref": self.case_ref,
            "court": self.court,
            "judge": self.judge,
            "composition": self.composition,
            "instance": self.instance,
            "region": self.region,
            "year": self.year,
            "decision_date": self.decision_date,
            "outcome": self.outcome,
            "appeal": self.appeal,
            "summary": self.summary,
            "quote": self.quote,
            "official": self.official,
            "official_marked": self.official_marked,
            "kind": self.kind,
            "source": self.source,
        }


@dataclass(frozen=True)
class JudgePracticeStats:
    """Результат аналитики: агрегаты по выборке и честные оговорки."""

    court: str
    judge: str
    article: str
    year_from: int | None
    year_to: int | None
    total: int
    judge_matched: bool = False
    outcomes: dict[str, int] = field(default_factory=_zero_outcomes)
    outcome_reported: int = 0
    appeal: dict[str, int] = field(default_factory=_zero_appeal)
    appeal_reported: int = 0
    motivations: list[Motivation] = field(default_factory=list)
    items: list[PracticeItem] = field(default_factory=list)
    disclaimer: str = DISCLAIMER
    empty_reason: str = EmptyReason.NONE.value
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "court": self.court,
            "judge": self.judge,
            "judge_matched": self.judge_matched,
            "article": self.article,
            "year_from": self.year_from,
            "year_to": self.year_to,
            "total": self.total,
            "outcomes": dict(self.outcomes),
            "outcome_reported": self.outcome_reported,
            "appeal": dict(self.appeal),
            "appeal_reported": self.appeal_reported,
            "motivations": [item.as_dict() for item in self.motivations],
            "items": [item.as_dict() for item in self.items],
            "disclaimer": self.disclaimer,
            "empty_reason": self.empty_reason,
            "notes": list(self.notes),
        }


# ── Чтение payload ──────────────────────────────────────────────────────


def _payload_text(payload: Mapping[str, Any], *keys: str) -> str:
    """Первое непустое текстовое поле payload; список склеивается."""
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)):
            joined = ", ".join(
                str(item).strip() for item in value if str(item).strip()
            )
            if joined:
                return joined
    return ""


def _words(text: str) -> list[str]:
    """Слова в нижнем регистре, без пунктуации, «ё» приведена к «е»."""
    return [
        word.casefold().replace("ё", "е")
        for word in _WORD_RE.findall(text or "")
    ]


def _judge_source(hit: PracticeHit) -> str:
    """Поле состава из payload; при отсутствии — composition."""
    return _payload_text(hit.payload, *_JUDGE_KEYS) or hit.composition


def _judge_matches(hit: PracticeHit, judge: str) -> bool:
    """Найти судью в реквизитах или тексте.

    Сравниваются значимые слова (фамилия и инициалы), а не строка целиком:
    «Иванов И.И.» и «судья Иванов» должны совпасть. Служебные слова вроде
    «судья» и «единолично» отбрасываются, иначе фильтр совпал бы со всеми
    актами подряд.
    """
    wanted = {
        word
        for word in _words(judge)
        if len(word) >= 3 and word not in _JUDGE_STOPWORDS
    }
    if not wanted:
        return False
    haystack = set(
        _words(
            " ".join(
                (
                    _judge_source(hit),
                    hit.text,
                    hit.summary,
                    hit.quote,
                )
            )
        )
    )
    return bool(wanted & haystack)


def _article_needles(article: str) -> list[str]:
    """Номера статей: «ст. 333 ГК РФ» -> ["333"]."""
    return [
        match.group(0).casefold().replace("ё", "е")
        for match in _NUMBER_RE.finditer(article or "")
    ]


def _article_matches(hit: PracticeHit, article: str) -> bool:
    """Проверить упоминание статьи в реквизитах или тексте акта."""
    cleaned = article.strip()
    if not cleaned:
        return True
    haystack = " ".join(
        (
            _payload_text(hit.payload, *_ARTICLE_KEYS),
            hit.text,
            hit.summary,
            hit.quote,
        )
    )
    needles = _article_needles(cleaned)
    if not needles:
        return cleaned.casefold() in haystack.casefold()
    present = set(_article_needles(haystack))
    return all(needle in present for needle in needles)


def _appeal_value(hit: PracticeHit) -> str:
    return _payload_text(hit.payload, *_APPEAL_KEYS)


def _matches_years(
    hit: PracticeHit, year_from: int | None, year_to: int | None
) -> bool:
    """Год вне диапазона или неизвестный год не проходит фильтр."""
    if year_from is None and year_to is None:
        return True
    if hit.year is None:
        return False
    if year_from is not None and hit.year < year_from:
        return False
    return not (year_to is not None and hit.year > year_to)


def classify_outcome(value: str) -> str:
    """Отнести исход к satisfied/denied/partial/other или "" если пусто.

    Классификация идёт по значению поля, а не по тексту решения. Значение,
    которое не удалось распознать, честно попадает в `other`, а не в
    «удовлетворено» по догадке.
    """
    normalized = " ".join(_words(value))
    if not normalized:
        return ""
    if "частичн" in normalized or "partial" in normalized or "partly" in normalized:
        return "partial"
    if (
        "не удовлетвор" in normalized
        or "отказ" in normalized
        or "denied" in normalized
        or "dismiss" in normalized
        or "reject" in normalized
    ):
        return "denied"
    if (
        "удовлетвор" in normalized
        or "взыскан" in normalized
        or "granted" in normalized
        or "satisfied" in normalized
    ):
        return "satisfied"
    return "other"


def classify_appeal(value: str) -> str:
    """Отнести результат апелляции к upheld/overturned/other.

    «Изменено» не приравнивается к «отменено»: это другая судьба акта, и
    помещать её в overturned значило бы соврать в агрегате.
    """
    normalized = " ".join(_words(value))
    if not normalized:
        return ""
    if (
        "без изменени" in normalized
        or "в силе" in normalized
        or "оставлен" in normalized
        or "upheld" in normalized
        or "affirm" in normalized
    ):
        return "upheld"
    if "отмен" in normalized or "overturn" in normalized or "revers" in normalized:
        return "overturned"
    return "other"


def _to_item(hit: PracticeHit) -> PracticeItem:
    return PracticeItem(
        chunk_id=hit.chunk_id,
        document_id=hit.document_id,
        case_ref=hit.case_ref,
        court=hit.court,
        judge=_payload_text(hit.payload, *_JUDGE_KEYS),
        composition=hit.composition,
        instance=hit.instance,
        region=hit.region,
        year=hit.year,
        decision_date=(
            hit.decision_date.isoformat() if hit.decision_date is not None else None
        ),
        outcome=hit.outcome,
        appeal=_appeal_value(hit),
        summary=hit.summary,
        quote=hit.quote,
        official=hit.official,
        official_marked=hit.official_marked,
        kind=hit.kind.value,
        source=sanitize_context_text(
            _payload_text(hit.payload, "source", "official_source")
            or hit.source_status,
            max_chars=500,
        ),
    )


# ── Мотивы ──────────────────────────────────────────────────────────────


def _motivation_sources(hit: PracticeHit) -> str:
    return hit.summary or hit.quote


def extract_motivations(
    hits: Sequence[PracticeHit], *, limit: int = MAX_MOTIVATIONS
) -> list[Motivation]:
    """Топ повторяющихся формулировок (частотный анализ без LLM).

    Считается document frequency: n-грамма (2–3 слова) должна встретиться
    хотя бы в двух актах. Повтор внутри одного summary не раздувает счётчик.
    Такая сводка — указание, что стоит прочитать, а не «правовая позиция».
    """
    counts: Counter[str] = Counter()
    for hit in hits:
        tokens = tokenize(_motivation_sources(hit))
        seen: set[str] = set()
        for size in (3, 2):
            for start in range(len(tokens) - size + 1):
                gram = tuple(tokens[start : start + size])
                # Номер статьи или обрывок из коротких слов — не мотив.
                if not any(len(token) >= 4 for token in gram):
                    continue
                if all(token.isdigit() for token in gram):
                    continue
                phrase = " ".join(gram)
                if phrase in seen:
                    continue
                seen.add(phrase)
                counts[phrase] += 1

    candidates = [
        (phrase, count)
        for phrase, count in counts.items()
        if count >= _MIN_MOTIVATION_DF
    ]
    # Сначала частые, затем более длинные (три слова информативнее двух),
    # затем алфавит — ради воспроизводимости ответа.
    candidates.sort(key=lambda pair: (-pair[1], -len(pair[0].split()), pair[0]))

    selected: list[tuple[str, int]] = []
    for phrase, count in candidates:
        # Если та же частота уже представлена более длинной фразой,
        # короткий обрывок не добавляет информации.
        if any(count == other_count and phrase in other for other, other_count in selected):
            continue
        selected.append((phrase, count))
        if len(selected) >= limit:
            break
    return [Motivation(text=phrase, count=count) for phrase, count in selected]


# ── Сборка ответа ───────────────────────────────────────────────────────


def _empty_stats(
    *,
    court: str,
    judge: str,
    article: str,
    year_from: int | None,
    year_to: int | None,
    reason: EmptyReason,
    notes: Sequence[str] = (),
) -> JudgePracticeStats:
    return JudgePracticeStats(
        court=court.strip(),
        judge=judge.strip(),
        article=article.strip(),
        year_from=year_from,
        year_to=year_to,
        total=0,
        empty_reason=reason.value,
        notes=list(notes),
    )


def _sort_key(hit: PracticeHit) -> tuple[int, int, str]:
    """Свежие акты первыми; при равенстве — по chunk_id."""
    return (
        -(hit.year or 0),
        -(hit.decision_date.toordinal() if hit.decision_date is not None else 0),
        hit.chunk_id,
    )


def _aggregate(
    selected: Sequence[PracticeHit],
    *,
    court: str,
    judge: str,
    judge_matched: bool,
    article: str,
    year_from: int | None,
    year_to: int | None,
    limit: int,
    notes: Sequence[str],
) -> JudgePracticeStats:
    outcomes = _zero_outcomes()
    outcome_reported = 0
    appeal = _zero_appeal()
    appeal_reported = 0

    for hit in selected:
        outcome_bucket = classify_outcome(hit.outcome)
        if outcome_bucket:
            outcomes[outcome_bucket] += 1
            outcome_reported += 1
        appeal_bucket = classify_appeal(_appeal_value(hit))
        if appeal_bucket:
            appeal[appeal_bucket] += 1
            appeal_reported += 1

    cap = min(max(limit, 0), MAX_ITEMS)
    ordered = sorted(selected, key=_sort_key)[:cap]
    return JudgePracticeStats(
        court=court.strip(),
        judge=judge.strip(),
        judge_matched=judge_matched,
        article=article.strip(),
        year_from=year_from,
        year_to=year_to,
        total=len(selected),
        outcomes=outcomes,
        outcome_reported=outcome_reported,
        appeal=appeal,
        appeal_reported=appeal_reported,
        motivations=extract_motivations(selected),
        items=[_to_item(hit) for hit in ordered],
        notes=list(notes),
    )


def _build_query(court: str, judge: str, article: str) -> str:
    """Поисковый запрос: суд, состав и статья — без домыслов о существе дела."""
    parts = ["судебная практика", court.strip()]
    if judge.strip():
        parts.append(judge.strip())
    if article.strip():
        parts.append(f"статья {article.strip()}")
    return ". ".join(part for part in parts if part)


async def judge_practice_stats(
    court: str,
    judge: str = "",
    article: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    *,
    limit: int = MAX_ITEMS,
    store: PracticeStore | None = None,
    embedder: EmbeddingProvider | None = None,
    settings: Settings | None = None,
) -> JudgePracticeStats:
    """Собрать аналитику практики по суду/составу и статье.

    Возвращает только то, что подтверждено найденными актами. Пустая
    коллекция, ошибка хранилища или отсутствие совпадений дают HTTP-совместимый
    пустой результат с `empty_reason`, а не исключение.
    """
    if not court.strip():
        return _empty_stats(
            court=court,
            judge=judge,
            article=article,
            year_from=year_from,
            year_to=year_to,
            reason=EmptyReason.COURT_REQUIRED,
            notes=["Не указан суд: аналитика без суда не строится."],
        )

    if (
        year_from is not None
        and year_to is not None
        and year_from > year_to
    ):
        return _empty_stats(
            court=court,
            judge=judge,
            article=article,
            year_from=year_from,
            year_to=year_to,
            reason=EmptyReason.INVALID_YEAR_RANGE,
            notes=["Нижняя граница года больше верхней: диапазон не применяется."],
        )

    try:
        hits = await search_practice(
            _build_query(court, judge, article),
            top_k=SEARCH_TOP_K,
            filters=SearchFilters(court=court.strip()),
            store=store,
            embedder=embedder,
            settings=settings,
        )
    except Exception as exc:  # noqa: BLE001
        # search_practice уже fail-open, но агрегатор не должен падать, если
        # хранилище подменено и ведёт себя иначе.
        logger.warning(
            "Аналитика практики не удалась: %s: %s", type(exc).__name__, exc
        )
        hits = []

    if not hits:
        return _empty_stats(
            court=court,
            judge=judge,
            article=article,
            year_from=year_from,
            year_to=year_to,
            reason=EmptyReason.PRACTICE_UNAVAILABLE,
            notes=[
                "Практика не найдена: коллекция пуста, недоступна или поиск "
                "не вернул результатов."
            ],
        )

    notes: list[str] = []
    if len(hits) >= SEARCH_TOP_K:
        notes.append(
            f"Выборка ограничена {SEARCH_TOP_K} наиболее релевантными актами."
        )

    in_years = [hit for hit in hits if _matches_years(hit, year_from, year_to)]
    if not in_years:
        return _empty_stats(
            court=court,
            judge=judge,
            article=article,
            year_from=year_from,
            year_to=year_to,
            reason=EmptyReason.NO_YEAR_MATCHES,
            notes=["Среди найденных актов нет ни одного в указанном диапазоне лет."],
        )
    if year_from is not None or year_to is not None:
        excluded = len(hits) - len(in_years)
        if excluded:
            notes.append(
                f"Вне диапазона лет исключено актов: {excluded} "
                "(включая акты без указанного года)."
            )

    in_articles = (
        [hit for hit in in_years if _article_matches(hit, article)]
        if article.strip()
        else in_years
    )
    if not in_articles:
        return _empty_stats(
            court=court,
            judge=judge,
            article=article,
            year_from=year_from,
            year_to=year_to,
            reason=EmptyReason.NO_ARTICLE_MATCHES,
            notes=[
                "Среди найденных актов нет упоминаний указанной статьи. "
                "Это не значит, что практики нет: выборка неполная."
            ],
        )

    judge_matched = False
    if judge.strip():
        judge_hits = [hit for hit in in_articles if _judge_matches(hit, judge)]
        if judge_hits:
            selected = judge_hits
            judge_matched = True
        else:
            # Честный откат: судья не размечен/не найден. Показываем суд,
            # но не выдаём это за практику конкретного состава.
            selected = in_articles
            notes.append(
                f"Судья «{judge.strip()}» не найден в размеченных данных выборки. "
                "Агрегаты приведены по суду, а не по составу."
            )
    else:
        selected = in_articles

    return _aggregate(
        selected,
        court=court,
        judge=judge,
        judge_matched=judge_matched,
        article=article,
        year_from=year_from,
        year_to=year_to,
        limit=limit,
        notes=notes,
    )


__all__ = [
    "DISCLAIMER",
    "MAX_ITEMS",
    "MAX_MOTIVATIONS",
    "EmptyReason",
    "JudgePracticeStats",
    "Motivation",
    "PracticeItem",
    "classify_appeal",
    "classify_outcome",
    "extract_motivations",
    "judge_practice_stats",
]
