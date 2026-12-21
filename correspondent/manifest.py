"""Сборка и валидация манифеста результатов (раздел 11, 14).

Манифест — контракт с контуром А, поэтому он собирается только через pydantic:
неполная карточка не должна попасть в пакет. Практика без трёх обязательных
реквизитов (суд, номер, дата) не выбрасывается молча — она превращается в
``misses`` с причиной, чтобы адвокат знал, что искать руками.

Сводка ``summary_auto`` ограничена тремя предложениями: это навигация по акту,
а не пересказ, за который кто-то отвечает.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from models import (
    CaptchaBlocked,
    Manifest,
    Miss,
    NormResult,
    PracticeItem,
    ResultItem,
    Stats,
)


class PracticeCandidate(BaseModel):
    """Черновая карточка из адаптера: реквизиты могут быть неполными."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    doc_ref: str = Field(pattern=r"^docs_\d{5}$")
    title: str = Field(min_length=10, max_length=500)
    court: str | None = Field(default=None, max_length=200)
    instance: str | None = Field(default=None, max_length=100)
    date: dt.date | None = None
    level: str | None = Field(default=None, max_length=100)
    trust: Literal["official", "aggregator"] = "official"
    articles: tuple[str, ...] = ()
    summary_auto: str = Field(default="", max_length=1500)
    case_no: str | None = Field(default=None, max_length=64)
    region: str | None = Field(default=None, max_length=100)
    judge_key: str | None = Field(default=None, pattern=r"^jg_[0-9a-f]{16,64}$")
    norm_overlap: int | None = Field(default=None, ge=0)


class IncompleteRequisites(ValueError):
    """В карточке не хватает обязательных реквизитов (раздел 11)."""


def _require(value: str | None, name: str) -> str:
    if value is None or not value.strip():
        raise IncompleteRequisites(f"не хватает реквизита: {name}")
    return value


def build_practice_item(candidate: PracticeCandidate) -> PracticeItem:
    """Черновик → карточка манифеста. Неполные реквизиты — исключение."""
    if candidate.date is None:
        raise IncompleteRequisites("не хватает реквизита: date")
    return PracticeItem(
        doc_ref=candidate.doc_ref,
        title=candidate.title,
        court=_require(candidate.court, "court"),
        instance=_require(candidate.instance, "instance"),
        date=candidate.date,
        level=_require(candidate.level, "level"),
        trust=candidate.trust,
        articles=candidate.articles,
        summary_auto=candidate.summary_auto,
        needs_manual_check=False,
        case_no=candidate.case_no,
        region=candidate.region,
        judge_key=candidate.judge_key,
        norm_overlap=candidate.norm_overlap,
    )


def _dedupe_misses(misses: Sequence[Miss]) -> list[Miss]:
    unique: dict[tuple[str, str], Miss] = {}
    for miss in misses:
        unique.setdefault((miss.what, miss.reason), miss)
    return list(unique.values())


def build_result(
    *,
    task_id: str,
    norms: Sequence[NormResult] = (),
    practice: Sequence[PracticeCandidate] = (),
    misses: Sequence[Miss] = (),
    captcha_blocked: Sequence[CaptchaBlocked] = (),
    judge_key: str | None = None,
) -> ResultItem:
    """Собрать результат задания: дедуп документов, misses для неполных карточек.

    При дубликате побеждает ``official``: реквизиты из агрегатора — только
    наводка (раздел 9). Порядок практики: совпадение норм (для дел судьи),
    затем свежесть.
    """
    collected: dict[str, PracticeItem] = {}
    rejected: list[Miss] = list(misses)

    for candidate in practice:
        try:
            item = build_practice_item(candidate)
        except (IncompleteRequisites, ValidationError):
            rejected.append(
                Miss(
                    what=candidate.title[:200],
                    reason="реквизиты не подтверждены правилами раздела 11",
                    suggestion="ручной поиск в официальной карточке",
                )
            )
            continue
        existing = collected.get(item.doc_ref)
        if existing is None or (existing.trust == "aggregator" and item.trust == "official"):
            collected[item.doc_ref] = item

    ordered = sorted(
        collected.values(),
        key=lambda item: (item.norm_overlap or 0, item.date, item.doc_ref),
        reverse=True,
    )
    captcha: dict[str, CaptchaBlocked] = {}
    for blocked in captcha_blocked:
        captcha.setdefault(blocked.domain, blocked)
    return ResultItem(
        task_id=task_id,
        norms=list(norms),
        practice=ordered,
        misses=_dedupe_misses(rejected),
        captcha_blocked=list(captcha.values()),
        judge_key=judge_key,
    )


def build_manifest(
    *,
    package_id: str,
    generated_at: dt.datetime,
    results: Sequence[ResultItem],
    stats: Stats,
    content_ref: str | None = None,
) -> Manifest:
    """Собрать манифест. ``tasks_done`` выводится из результатов, не задаётся руками."""
    return Manifest(
        package_id=package_id,
        generated_at=generated_at,
        tasks_done=len(results),
        results=list(results),
        stats=stats,
        content_ref=content_ref,
    )


def validate_manifest(payload: Mapping[str, object]) -> Manifest:
    """Валидировать внешний манифест (например, при импорте на контуре А)."""
    return Manifest.model_validate(dict(payload))


def make_stats(
    *,
    fetched: int,
    new: int,
    duplicates: int,
    rejected: int,
) -> Stats:
    """Счётчики прогона без пересчёта: цифры приходят из пайплайна, не из догадки."""
    return Stats(fetched=fetched, new=new, duplicates=duplicates, rejected=rejected)
