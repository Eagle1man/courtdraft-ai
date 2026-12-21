from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

NormKind = Literal["procedural", "material", "unknown"]
AsOfStatus = Literal["resolved", "date_unresolved", "ambiguous", "not_applicable"]

# Статусы контракта V15 (docs/evaluation/V15_EVENT_DATE_SOURCE_DECISION.md, раздел 4.2-4.3).
# Маппинг внутреннего решения -> V15 нужен этапу 2 (draft/RAG/verification),
# чтобы не дублировать интерпретацию fail-closed статусов в точках интеграции.
V15AsOfKind = Literal["material_event", "procedural_action", "unknown"]
V15AsOfStatus = Literal["resolved", "missing", "ambiguous", "conflict", "invalid"]

_PROCEDURAL_CODES = frozenset({"ГПК", "АПК", "КАС", "УПК"})
_MATERIAL_CODES = frozenset({"ГК", "НК", "ЖК", "СК", "ТК", "ЗК", "КОАП", "БК"})

_CODE_ALIASES: dict[str, str] = {
    "ГПК": "ГПК",
    "АПК": "АПК",
    "КАС": "КАС",
    "УПК": "УПК",
    "ГК": "ГК",
    "НК": "НК",
    "ЖК": "ЖК",
    "СК": "СК",
    "ТК": "ТК",
    "ЗК": "ЗК",
    "КОАП": "КОАП",
    "БК": "БК",
    "ГРАЖДАНСКИЙ ПРОЦЕССУАЛЬНЫЙ": "ГПК",
    "АРБИТРАЖНЫЙ ПРОЦЕССУАЛЬНЫЙ": "АПК",
    "АДМИНИСТРАТИВНОГО СУДОПРОИЗВОДСТВА": "КАС",
    "УГОЛОВНО-ПРОЦЕССУАЛЬНЫЙ": "УПК",
    "ГРАЖДАНСКИЙ": "ГК",
    "НАЛОГОВЫЙ": "НК",
    "ЖИЛИЩНЫЙ": "ЖК",
    "СЕМЕЙНЫЙ": "СК",
    "ТРУДОВОЙ": "ТК",
    "ЗЕМЕЛЬНЫЙ": "ЗК",
    "ОБ АДМИНИСТРАТИВНЫХ ПРАВОНАРУШЕНИЯХ": "КОАП",
    "БЮДЖЕТНЫЙ": "БК",
}

_CODE_RE = re.compile(r"\b([А-ЯЁA-Z]{2,5})\b", re.IGNORECASE)
_NAMED_CODE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"гражданск\w+\s+процессуальн\w+\s+кодекс", re.IGNORECASE), "ГПК"),
    (re.compile(r"арбитражн\w+\s+процессуальн\w+\s+кодекс", re.IGNORECASE), "АПК"),
    (re.compile(r"административн\w+\s+судопроизводств\w+", re.IGNORECASE), "КАС"),
    (re.compile(r"уголовн\w+[- ]процессуальн\w+\s+кодекс", re.IGNORECASE), "УПК"),
    (re.compile(r"кодекс\w*\s+об\s+административн\w+\s+правонаруш", re.IGNORECASE), "КОАП"),
    (re.compile(r"гражданск\w+\s+кодекс", re.IGNORECASE), "ГК"),
    (re.compile(r"налогов\w+\s+кодекс", re.IGNORECASE), "НК"),
    (re.compile(r"жилищн\w+\s+кодекс", re.IGNORECASE), "ЖК"),
    (re.compile(r"семейн\w+\s+кодекс", re.IGNORECASE), "СК"),
    (re.compile(r"трудов\w+\s+кодекс", re.IGNORECASE), "ТК"),
    (re.compile(r"земельн\w+\s+кодекс", re.IGNORECASE), "ЗК"),
    (re.compile(r"бюджетн\w+\s+кодекс", re.IGNORECASE), "БК"),
)

# Типы фактов, которые можно трактовать как материальное событие при выборе as_of.
# Список намеренно узкий: неизвестный тип не считается подтверждённым материалным событием.
_MATERIAL_FACT_TYPES = frozenset(
    {
        "material_event",
        "obligation",
        "violation",
        "breach",
        "payment",
        "non_payment",
        "due_date",
        "damage",
        "contract",
        "delivery",
        "service",
        "harm",
        "invoice",
        "transfer",
        "event",
    }
)

# Маркеры явного подтверждённого источника даты (приоритет 1).
_EXPLICIT_SOURCE_MARKERS = frozenset({"explicit", "user_confirmed", "confirmed_field", "manual"})

# Процессуальные ключи, которые считаем датами процессуального действия.
_PROCEDURAL_DATE_KEYS = frozenset(
    {
        "filing_date",
        "claim_date",
        "decision_date",
        "court_decision_date",
        "hearing_date",
        "procedural_date",
        "appeal_date",
        "service_date",
        "receipt_date",
    }
)


@dataclass(frozen=True, slots=True)
class AsOfDecision:
    as_of: date | None
    kind: NormKind
    source: str
    status: AsOfStatus
    reason: str
    candidates: tuple[str, ...] = field(default_factory=tuple)


def _get_value(obj: Any, name: str) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _coerce_date(value: Any) -> tuple[date | None, str | None]:
    """Преобразует дату без исключений. Возвращает (date, reason_if_invalid)."""
    if value is None or value == "":
        return None, None
    if isinstance(value, datetime):
        return value.date(), None
    if isinstance(value, date):
        return value, None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None, None
        try:
            return date.fromisoformat(raw[:10]), None
        except ValueError:
            return None, "invalid_date"
    return None, "invalid_date"


def _normalize_code_token(token: str) -> str:
    cleaned = token.strip().upper().replace("Ё", "Е")
    # латинские аналоги, если попались
    latin = {
        "GPK": "ГПК",
        "APK": "АПК",
        "KAS": "КАС",
        "UPK": "УПК",
        "GK": "ГК",
        "NK": "НК",
        "ZHK": "ЖК",
        "SK": "СК",
        "TK": "ТК",
        "ZK": "ЗК",
        "KOAP": "КОАП",
        "BK": "БК",
    }
    if cleaned in latin:
        return latin[cleaned]
    return cleaned


def detect_norm_kind(norm_ref: str) -> NormKind:
    """Определяет тип нормы по домену кода.

    Неизвестное/невалидное -> unknown. Смешанная ссылка на процессуальный и
    материальный коды тоже -> unknown (fail-closed: нельзя угадывать, какая дата
    события релевантна). Несколько кодов одного домена (напр. ГК+НК) дают тип
    этого домена.
    """
    if not isinstance(norm_ref, str) or not norm_ref.strip():
        return "unknown"

    text = norm_ref.strip()
    kinds: set[NormKind] = set()

    for pattern, code in _NAMED_CODE_PATTERNS:
        if pattern.search(text):
            kinds.add(_kind_for_code(code))

    # Токены-коды (аббревиатуры) тоже собираем, чтобы ловить смешанные ссылки
    # вида "ст. 309 ГК РФ и ст. 131 ГПК РФ", где named-pattern может найти не всё.
    for match in _CODE_RE.finditer(text):
        token = _normalize_code_token(match.group(1))
        if token in _PROCEDURAL_CODES or token in _MATERIAL_CODES:
            kinds.add(_kind_for_code(token))

    kinds.discard("unknown")
    if len(kinds) == 1:
        return next(iter(kinds))
    if len(kinds) > 1:
        # Смешанный домен (процессуальный + материальный) — не угадываем.
        return "unknown"
    return "unknown"


def _kind_for_code(code: str) -> NormKind:
    normalized = _normalize_code_token(code)
    if normalized in _PROCEDURAL_CODES:
        return "procedural"
    if normalized in _MATERIAL_CODES:
        return "material"
    return "unknown"


def _candidate_label(source: str, value: Any) -> str:
    coerced, _ = _coerce_date(value)
    rendered = coerced.isoformat() if coerced is not None else "invalid"
    return f"{source}={rendered}"


def _is_truthy_confirmed(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "confirmed"}
    return False


def _fact_is_explicit_confirmed(fact: Any) -> bool:
    # Явный/подтверждённый факт не должен становиться источником as_of,
    # если он уже отклонён/в конфликте/невалиден. Иначе отклонённая дата
    # протечёт в выбор редакции нормы.
    status = _get_value(fact, "status")
    if isinstance(status, str) and status.strip().lower() in {"rejected", "conflict", "invalid"}:
        return False

    if _is_truthy_confirmed(_get_value(fact, "explicit")):
        return True
    source_kind = _get_value(fact, "source_kind")
    if isinstance(source_kind, str) and source_kind.strip().lower() in _EXPLICIT_SOURCE_MARKERS:
        # explicit источник считается подтверждённым только при явном подтверждении/статусе
        confirmed = _get_value(fact, "confirmed")
        return _is_truthy_confirmed(confirmed) or (
            isinstance(status, str) and status.strip().lower() == "confirmed"
        )
    confirmed = _get_value(fact, "confirmed")
    return _is_truthy_confirmed(confirmed) and (
        isinstance(status, str) and status.strip().lower() == "confirmed"
    )


def _fact_is_material_candidate(fact: Any) -> bool:
    fact_type = _get_value(fact, "fact_type")
    if not isinstance(fact_type, str) or not fact_type.strip():
        return False
    normalized = fact_type.strip().lower()
    # Явно подтверждённый факт с датой события может быть материален, но только
    # если вызывающий пометил его как explicit/confirmed_field; иначе тип неизвестен.
    return normalized in _MATERIAL_FACT_TYPES


def _collect_material_fact_dates(
    facts: Sequence[Any],
) -> tuple[list[tuple[date, str]], list[str], bool, bool]:
    """Возвращает (валидные даты, labels, были_невалидные, были_отклонённые_explicit)."""
    explicit: list[tuple[date, str]] = []
    typed: list[tuple[date, str]] = []
    labels: list[str] = []
    saw_invalid = False
    saw_rejected_explicit = False

    for idx, fact in enumerate(facts):
        raw_date = _get_value(fact, "event_date")
        if raw_date is None or raw_date == "":
            continue
        parsed, err = _coerce_date(raw_date)
        label_source = f"case_fact[{idx}].event_date"
        labels.append(_candidate_label(label_source, raw_date))
        if err is not None or parsed is None:
            saw_invalid = True
            continue

        status = _get_value(fact, "status")
        status_norm = status.strip().lower() if isinstance(status, str) else ""

        # Отклонённый/конфликтный/невалидный факт не становится источником истины,
        # даже если он explicit/confirmed. Фиксируем rejected explicit отдельно,
        # чтобы не замаскировать причину как "дата отсутствует".
        if status_norm in {"rejected", "conflict", "invalid"}:
            source_kind = _get_value(fact, "source_kind")
            source_kind_norm = source_kind.strip().lower() if isinstance(source_kind, str) else ""
            is_explicitish = (
                _is_truthy_confirmed(_get_value(fact, "explicit"))
                or _is_truthy_confirmed(_get_value(fact, "confirmed"))
                or source_kind_norm in _EXPLICIT_SOURCE_MARKERS
            )
            if is_explicitish:
                saw_rejected_explicit = True
            continue

        if _fact_is_explicit_confirmed(fact):
            explicit.append((parsed, "explicit_confirmed_case_fact"))
            continue

        if _fact_is_material_candidate(fact):
            typed.append((parsed, "case_fact.event_date"))

    if explicit:
        return explicit, labels, saw_invalid, saw_rejected_explicit
    return typed, labels, saw_invalid, saw_rejected_explicit


def _collect_mention_dates(
    mentions: Sequence[Any],
) -> tuple[list[tuple[date, str]], list[str], bool, bool]:
    """Возвращает (валидные даты, labels, были_невалидные, есть_интервал_без_начала)."""
    candidates: list[tuple[date, str]] = []
    labels: list[str] = []
    saw_invalid = False
    saw_open_interval = False
    for idx, mention in enumerate(mentions):
        # Приоритет внутри mention: factual_action_date, затем event_date_from.
        # event_date_to не берём как as_of молча (интервал = неоднозначность).
        raw_candidates = [
            ("factual_action_date", _get_value(mention, "factual_action_date")),
            ("event_date_from", _get_value(mention, "event_date_from")),
        ]
        chosen_for_mention: tuple[date, str] | None = None
        saw_from_or_factual = False
        for field_name, raw in raw_candidates:
            if raw is None or raw == "":
                continue
            saw_from_or_factual = True
            parsed, err = _coerce_date(raw)
            labels.append(_candidate_label(f"event_mention[{idx}].{field_name}", raw))
            if err is not None or parsed is None:
                saw_invalid = True
                continue
            if chosen_for_mention is None:
                chosen_for_mention = (parsed, f"event_mention.{field_name}")
                # не break по labels, но дату для mention уже выбрали
        if chosen_for_mention is not None:
            candidates.append(chosen_for_mention)

        # interval end фиксируем как кандидат для диагностики конфликта/неоднозначности
        raw_to = _get_value(mention, "event_date_to")
        if raw_to not in (None, ""):
            parsed_to, err_to = _coerce_date(raw_to)
            labels.append(_candidate_label(f"event_mention[{idx}].event_date_to", raw_to))
            if err_to is not None or parsed_to is None:
                saw_invalid = True
            else:
                # если есть и from и to и они разные — это неоднозначность периода
                from_val = _get_value(mention, "event_date_from")
                parsed_from, _ = _coerce_date(from_val)
                if parsed_from is not None and parsed_to != parsed_from:
                    # добавляем как отдельный кандидат, чтобы сработал конфликт/ambiguous
                    candidates.append((parsed_to, "event_mention.event_date_to"))
                elif not saw_from_or_factual and chosen_for_mention is None:
                    # Есть только конец интервала: это не "дата отсутствует", а
                    # неоднозначный интервал без начала. Fail-closed.
                    saw_open_interval = True
    return candidates, labels, saw_invalid, saw_open_interval


def _resolve_procedural(
    procedural_dates: Mapping[str, date | None] | Any,
) -> tuple[date | None, str, AsOfStatus, str, tuple[str, ...]]:
    labels: list[str] = []
    valid: list[tuple[date, str]] = []
    saw_invalid = False

    # Некорректный контейнер (None/не Mapping) — это дефект входа, а не "дата отсутствует".
    if not isinstance(procedural_dates, Mapping):
        return None, "none", "date_unresolved", "procedural_dates_invalid", ()

    for key, raw in procedural_dates.items():
        if not isinstance(key, str):
            continue
        # только процессуальные ключи; материальные/непонятные игнорируем
        normalized_key = key.strip().lower()
        if not normalized_key or normalized_key not in _PROCEDURAL_DATE_KEYS:
            continue
        if raw is None or raw == "":
            continue
        parsed, err = _coerce_date(raw)
        labels.append(_candidate_label(f"procedural_dates.{key}", raw))
        if err is not None or parsed is None:
            saw_invalid = True
            continue
        valid.append((parsed, f"procedural_dates.{key}"))

    # Невалидная дата — сигнал качества данных. Даже если есть другая валидная дата,
    # молча выбирать её опасно: вызывающий не увидит проблему входа.
    if saw_invalid:
        return None, "procedural_dates", "ambiguous", "invalid_procedural_date", tuple(labels)

    if not valid:
        return None, "none", "date_unresolved", "procedural_date_missing", tuple(labels)

    unique_dates = {d for d, _ in valid}
    if len(unique_dates) > 1:
        return None, "procedural_dates", "ambiguous", "procedural_date_conflict", tuple(labels)

    chosen_date, chosen_source = valid[0]
    return chosen_date, chosen_source, "resolved", "procedural_date_resolved", tuple(labels)


def resolve_as_of_for_norm(
    *,
    norm_ref: str,
    facts: Sequence[Any] | Any,
    mentions: Sequence[Any] | Any,
    procedural_dates: Mapping[str, date | None] | Any,
) -> AsOfDecision:
    """Детерминированно выбирает as_of для проверки редакции нормы.

    Чистая функция: без БД/сети/LLM. На невалидных входах не бросает исключения,
    а возвращает fail-closed статус.
    """
    kind = detect_norm_kind(norm_ref)

    # Некорректные контейнеры — предметный fail-closed, а не общий resolver_error.
    # Так вызывающий видит, какой вход сломан.
    if not isinstance(facts, Sequence) or isinstance(facts, (str, bytes, bytearray)):
        return AsOfDecision(
            as_of=None,
            kind=kind,
            source="none",
            status="date_unresolved",
            reason="facts_invalid",
            candidates=(),
        )
    if not isinstance(mentions, Sequence) or isinstance(mentions, (str, bytes, bytearray)):
        return AsOfDecision(
            as_of=None,
            kind=kind,
            source="none",
            status="date_unresolved",
            reason="mentions_invalid",
            candidates=(),
        )
    if not isinstance(procedural_dates, Mapping):
        # Для процедурной нормы это особенно важно, но и для материальной
        # некорректный контейнер не должен маскироваться под "нет даты".
        return AsOfDecision(
            as_of=None,
            kind=kind,
            source="none",
            status="date_unresolved",
            reason="procedural_dates_invalid",
            candidates=(),
        )

    if kind == "unknown":
        # Смешанная ссылка (проц. + матер. коды) — отдельная причина для аудита.
        reason = "norm_kind_ambiguous" if _has_mixed_norm_codes(norm_ref) else "norm_kind_unknown"
        return AsOfDecision(
            as_of=None,
            kind="unknown",
            source="none",
            status="date_unresolved",
            reason=reason,
            candidates=(),
        )

    if kind == "procedural":
        as_of, source, status, reason, candidates = _resolve_procedural(procedural_dates)
        return AsOfDecision(
            as_of=as_of,
            kind=kind,
            source=source,
            status=status,
            reason=reason,
            candidates=candidates,
        )

    # material
    fact_dates, fact_labels, fact_invalid, saw_rejected_explicit = _collect_material_fact_dates(
        facts
    )
    mention_dates, mention_labels, mention_invalid, saw_open_interval = _collect_mention_dates(
        mentions
    )
    candidates = tuple(fact_labels + mention_labels)
    saw_invalid = fact_invalid or mention_invalid

    if fact_dates:
        unique = {d for d, _ in fact_dates}
        if len(unique) > 1:
            return AsOfDecision(
                as_of=None,
                kind="material",
                source="case_fact.event_date",
                status="ambiguous",
                reason="material_date_conflict",
                candidates=candidates,
            )
        chosen_date, chosen_source = fact_dates[0]
        # Сюда попадают только explicit/typed материальные факты.
        # Невалидный кандидат рядом не должен молча игнорироваться: это дефект данных.
        if saw_invalid:
            return AsOfDecision(
                as_of=None,
                kind="material",
                source=chosen_source,
                status="ambiguous",
                reason="invalid_material_date_candidate",
                candidates=candidates,
            )
        return AsOfDecision(
            as_of=chosen_date,
            kind="material",
            source=chosen_source,
            status="resolved",
            reason="material_date_resolved",
            candidates=candidates,
        )

    if mention_dates:
        unique = {d for d, _ in mention_dates}
        # Упоминания — низкая уверенность: даже единственная дата не даёт resolved.
        reason = (
            "material_date_conflict"
            if len(unique) > 1
            else "material_date_only_from_mention"
        )
        return AsOfDecision(
            as_of=None,
            kind="material",
            source="event_mention",
            status="ambiguous",
            reason=reason,
            candidates=candidates,
        )

    if saw_open_interval:
        # Интервал без начала (есть только event_date_to) — не "дата отсутствует".
        return AsOfDecision(
            as_of=None,
            kind="material",
            source="event_mention",
            status="ambiguous",
            reason="material_date_interval_unresolved",
            candidates=candidates,
        )

    if saw_rejected_explicit:
        # Отклонённый/конфликтный explicit-факт с датой не должен выглядеть как
        # отсутствие даты: причина важна для fail-closed аудита.
        return AsOfDecision(
            as_of=None,
            kind="material",
            source="case_fact.event_date",
            status="ambiguous",
            reason="material_date_rejected",
            candidates=candidates,
        )

    if saw_invalid:
        return AsOfDecision(
            as_of=None,
            kind="material",
            source="none",
            status="date_unresolved",
            reason="invalid_material_date",
            candidates=candidates,
        )

    return AsOfDecision(
        as_of=None,
        kind="material",
        source="none",
        status="date_unresolved",
        reason="material_date_missing",
        candidates=candidates,
    )


def _has_mixed_norm_codes(norm_ref: str) -> bool:
    """True, если в ссылке есть и процессуальный, и материальный код."""
    if not isinstance(norm_ref, str) or not norm_ref.strip():
        return False
    kinds: set[NormKind] = set()
    for pattern, code in _NAMED_CODE_PATTERNS:
        if pattern.search(norm_ref):
            kinds.add(_kind_for_code(code))
    for match in _CODE_RE.finditer(norm_ref):
        token = _normalize_code_token(match.group(1))
        if token in _PROCEDURAL_CODES or token in _MATERIAL_CODES:
            kinds.add(_kind_for_code(token))
    kinds.discard("unknown")
    return "procedural" in kinds and "material" in kinds


def to_v15_status(decision: AsOfDecision) -> tuple[V15AsOfKind, V15AsOfStatus, str]:
    """Маппинг внутреннего решения в контракт V15.

    Контракт-источник: docs/evaluation/V15_EVENT_DATE_SOURCE_DECISION.md.
    Возвращает (as_of_kind, as_of_status, as_of_reason_code).

    Почему нужен явный маппинг: внутренние reason-коды более детальные, чем
    статусы V15, а этап 2 должен выставлять gap/issue по стабильному контракту
    из разделов 4.2-4.3 V15, не угадывая по строкам reason.
    """
    kind_map: dict[NormKind, V15AsOfKind] = {
        "procedural": "procedural_action",
        "material": "material_event",
        "unknown": "unknown",
    }
    v15_kind = kind_map[decision.kind]

    if decision.status == "resolved":
        return v15_kind, "resolved", "event_date_resolved"

    # Неоднозначность/конфликт: V15 различает ambiguous/conflict.
    conflict_reasons = {
        "procedural_date_conflict",
        "material_date_conflict",
    }
    ambiguous_reasons = {
        "norm_kind_ambiguous",
        "invalid_procedural_date",
        "invalid_material_date_candidate",
        "material_date_only_from_mention",
        "material_date_interval_unresolved",
        "material_date_rejected",
    }
    missing_reasons = {
        "procedural_date_missing",
        "material_date_missing",
        "procedural_dates_invalid",
        "facts_invalid",
        "mentions_invalid",
    }
    invalid_reasons = {
        "invalid_material_date",
    }

    if decision.reason in conflict_reasons:
        return v15_kind, "conflict", "event_date_conflict"
    if decision.reason in ambiguous_reasons:
        # norm_kind_ambiguous включает смешение procedural/material доменов.
        if decision.reason == "norm_kind_ambiguous":
            return v15_kind, "ambiguous", "norm_type_or_event_date_ambiguous"
        if decision.reason == "material_date_only_from_mention":
            return v15_kind, "ambiguous", "event_date_ambiguous_low_confidence"
        if decision.reason == "material_date_interval_unresolved":
            return v15_kind, "ambiguous", "event_date_interval_unresolved"
        if decision.reason in {"invalid_procedural_date", "invalid_material_date_candidate"}:
            return v15_kind, "ambiguous", "event_date_invalid_candidate"
        if decision.reason == "material_date_rejected":
            return v15_kind, "ambiguous", "event_date_rejected"
        return v15_kind, "ambiguous", "event_date_ambiguous"
    if decision.reason in missing_reasons:
        if decision.reason in {"procedural_dates_invalid", "facts_invalid", "mentions_invalid"}:
            return v15_kind, "invalid", "event_date_input_invalid"
        return v15_kind, "missing", "event_date_missing"
    if decision.reason in invalid_reasons:
        return v15_kind, "invalid", "event_date_invalid"

    # Неизвестная причина/статус — fail-closed в самый безопасный класс.
    if decision.status == "ambiguous":
        return v15_kind, "ambiguous", "event_date_ambiguous"
    if decision.status == "date_unresolved":
        return v15_kind, "missing", "event_date_missing"
    if decision.status == "not_applicable":
        return v15_kind, "missing", "event_date_not_applicable"
    return v15_kind, "invalid", "event_date_unmapped"
