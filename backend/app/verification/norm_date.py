"""Определение as_of (даты редакции нормы) для проверки норм.

Обёртка над `services.norm_as_of`: вытаскивает факты/упоминания/процессуальные
даты из trace_context и возвращает fail-closed решение.

Важно: дата не угадывается. Если редакция не подтверждена однозначно — вызывающий
код должен добавить gap «ТРЕБУЕТ ПРОВЕРКИ» и не считать норму подтверждённой.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from app.services.norm_as_of import AsOfDecision, resolve_as_of_for_norm

# Единый маркер для gap/причины (кириллица, как требует ТЗ).
EDITION_REQUIRES_REVIEW = "ТРЕБУЕТ ПРОВЕРКИ: редакция нормы не подтверждена"

# Процессуальные даты, которые могут жить в gap_answers (ответы пользователя).
_GAP_ANSWER_DATE_KEYS = {
    "filing_date": "filing_date",
    "claim_date": "claim_date",
    "decision_date": "decision_date",
    "court_decision_date": "court_decision_date",
    "hearing_date": "hearing_date",
    "appeal_date": "appeal_date",
    "service_date": "service_date",
    "receipt_date": "receipt_date",
}


def _coerce_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None
    return None


def _extract_procedural_dates(
    trace_context: Mapping[str, Any] | None,
) -> dict[str, date | None]:
    """Собрать процессуальные даты из trace_context.

    Источники (все опциональны): trace_context["procedural_dates"],
    trace_context["gap_answers"]. Даты из gap_answers используются только как
    процессуальные (подача/решение/заседание) — это не дата материального события.
    """
    result: dict[str, date | None] = {}
    if not isinstance(trace_context, Mapping):
        return result

    raw_proc = trace_context.get("procedural_dates")
    if isinstance(raw_proc, Mapping):
        for key, value in raw_proc.items():
            if isinstance(key, str) and key.strip():
                result[key.strip()] = _coerce_date(value)

    gap_answers = trace_context.get("gap_answers")
    if isinstance(gap_answers, Mapping):
        for gap_key, proc_key in _GAP_ANSWER_DATE_KEYS.items():
            if proc_key in result and result[proc_key] is not None:
                continue
            parsed = _coerce_date(gap_answers.get(gap_key))
            if parsed is not None:
                result[proc_key] = parsed

    return result


def _extract_facts(trace_context: Mapping[str, Any] | None) -> list[Any]:
    if not isinstance(trace_context, Mapping):
        return []
    facts = trace_context.get("facts")
    if not isinstance(facts, list):
        return []
    return list(facts)


def _extract_mentions(trace_context: Mapping[str, Any] | None) -> list[Any]:
    if not isinstance(trace_context, Mapping):
        return []
    # Поддерживаем несколько возможных ключей, чтобы не привязываться к одному имени.
    for key in ("event_mentions", "mentions", "case_event_mentions"):
        mentions = trace_context.get(key)
        if isinstance(mentions, list):
            return list(mentions)
    return []


def resolve_norm_as_of_from_trace(
    norm_ref: str,
    trace_context: Mapping[str, Any] | None,
    *,
    as_of_override: date | None = None,
) -> AsOfDecision:
    """Разрешить as_of для нормы по trace_context (fail-closed).

    `as_of_override` — явная дата от вызывающего кода (не угадывание). Используется
    только как fallback, когда norm_as_of не смог однозначно разрешить дату по фактам.
    """
    facts = _extract_facts(trace_context)
    mentions = _extract_mentions(trace_context)
    procedural_dates = _extract_procedural_dates(trace_context)
    decision = resolve_as_of_for_norm(
        norm_ref=norm_ref,
        facts=facts,
        mentions=mentions,
        procedural_dates=procedural_dates,
    )
    if decision.as_of is None and as_of_override is not None:
        # Явно переданная дата — не угадывание; фиксируем как источник override.
        return AsOfDecision(
            as_of=as_of_override,
            kind=decision.kind,
            source="explicit_as_of",
            status="resolved",
            reason="explicit_as_of_override",
            candidates=decision.candidates,
        )
    return decision


def format_edition_gap(decision: AsOfDecision, norm_ref: str) -> str:
    """Человекочитаемый gap с обязательным маркером ТРЕБУЕТ ПРОВЕРКИ."""
    detail = decision.reason or "date_unresolved"
    kind = decision.kind
    return f"{EDITION_REQUIRES_REVIEW} для {norm_ref} ({kind}, reason={detail})"
