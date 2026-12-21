"""Обработчик ночного прогона: сбор публичной практики по нормам задания.

Модуль только собирает и нормализует уже доступные данные адаптеров.
Сеть не включается здесь: если адаптер отключён, обработчик возвращает
пустой валидный результат без исключений и сетевых вызовов.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any, Literal

from adapters.base import AdapterError, BaseAdapter
from adapters.http import AdapterRunResult, NetworkDisabled
from bundle import BUNDLE_MAX_BYTES, BundleError, build_bundle, practice_text_from_document
from cli import TaskHandler
from manifest import make_stats
from models import (
    DocCandidate,
    KnowledgeBundle,
    Miss,
    PracticeItem,
    ResultItem,
    Stats,
    TaskV2,
    norm_signature,
)

_EMPTY_SUMMARY = "По заданным нормам публичных актов не найдено."
_DISABLED_REASON = "Адаптеры отключены: сетевой сбор не выполнялся."
_ERROR_SUMMARY = "Сбор практики не завершён: данные не получены."


def _norm_refs(task: TaskV2) -> list[str]:
    return [norm.ref for norm in task.norms]


def _is_adapter_disabled(adapter: BaseAdapter) -> bool:
    config = getattr(adapter, "_config", None)
    enabled = getattr(config, "enabled", None)
    if enabled is False:
        return True
    fetcher = getattr(adapter, "_fetcher", None)
    fetcher_config = getattr(fetcher, "config", None)
    fetcher_enabled = getattr(fetcher_config, "enabled", None)
    return fetcher_enabled is False


def _discover_links(adapter: BaseAdapter, query: str) -> list[str]:
    """Получить ссылки из адаптера, не навязывая конкретный интерфейс."""
    discover = getattr(adapter, "discover", None)
    if discover is None:
        return []
    try:
        links = discover(query)
    except TypeError:
        links = discover()
    except (NetworkDisabled, AdapterError):
        return []
    except Exception:
        return []
    if not isinstance(links, list):
        return []
    result: list[str] = []
    for item in links:
        if isinstance(item, str) and item.strip():
            result.append(item)
    return result


def _search_links(adapter: BaseAdapter, query: str) -> list[str]:
    """Опциональный search(query) -> AdapterRunResult/список ссылок."""
    search = getattr(adapter, "search", None)
    if search is None:
        return []
    try:
        outcome = search(query)
    except Exception:
        return []
    if isinstance(outcome, AdapterRunResult):
        links: list[str] = []
        for item in outcome.items:
            url = getattr(item, "url", None)
            if isinstance(url, str) and url:
                links.append(url)
        return links
    if isinstance(outcome, list):
        return [item for item in outcome if isinstance(item, str) and item]
    return []


def _fetch_one(adapter: BaseAdapter, url: str) -> AdapterRunResult:
    fetch_and_parse = getattr(adapter, "fetch_and_parse", None)
    if fetch_and_parse is None:
        return AdapterRunResult(status="unsupported", reason="no_fetch_and_parse")
    try:
        outcome = fetch_and_parse(url)
    except NetworkDisabled as exc:
        return AdapterRunResult(status="disabled", reason=str(exc) or "network disabled")
    except AdapterError as exc:
        return AdapterRunResult(status="error", reason=f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        return AdapterRunResult(status="error", reason=f"{type(exc).__name__}: {exc}")
    if not isinstance(outcome, AdapterRunResult):
        return AdapterRunResult(status="error", reason="invalid_adapter_result")
    return outcome


def _candidate_practice_items(
    outcome: AdapterRunResult,
    *,
    doc_prefix: str,
    index: int,
) -> list[tuple[PracticeItem, DocCandidate | None]]:
    pairs: list[tuple[PracticeItem, DocCandidate | None]] = []
    practice_items = list(outcome.practice_items)
    docs = list(outcome.items)
    if practice_items:
        for offset, item in enumerate(practice_items):
            candidate = item
            # Переназначаем стабильный doc_ref в рамках текущего прогона.
            new_ref = f"{doc_prefix}{index + offset:05d}"
            candidate = candidate.model_copy(update={"doc_ref": new_ref})
            doc = docs[offset] if offset < len(docs) else None
            pairs.append((candidate, doc))
        return pairs

    # Фолбэк: попробуем собрать PracticeItem из DocCandidate.
    for offset, doc in enumerate(docs):
        practice = _practice_from_candidate(doc, doc_ref=f"{doc_prefix}{index + offset:05d}")
        if practice is not None:
            pairs.append((practice, doc))
    return pairs


def _practice_from_candidate(doc: DocCandidate, *, doc_ref: str) -> PracticeItem | None:
    req = doc.requisites if isinstance(doc.requisites, dict) else {}
    case_no = req.get("case_no") or req.get("case_number")
    date_raw = req.get("date")
    court = req.get("court")
    instance = req.get("instance")
    level = req.get("level") or req.get("instance")
    title = req.get("title")
    articles = req.get("articles")
    trust = req.get("trust") or doc.trust
    if not isinstance(case_no, str) or not case_no.strip():
        return None
    if not isinstance(date_raw, str) or not date_raw.strip():
        return None
    if not isinstance(court, str) or not court.strip():
        return None
    if not isinstance(instance, str) or not instance.strip():
        return None
    if not isinstance(level, str) or not level.strip():
        return None
    if not isinstance(title, str) or len(title.strip()) < 10:
        return None
    if not isinstance(articles, (list, tuple)) or not articles:
        return None
    article_refs = tuple(str(item) for item in articles if str(item).strip())
    if not article_refs:
        return None
    trust_value: Literal["official", "aggregator"] | None = None
    if trust == "official":
        trust_value = "official"
    elif trust == "aggregator":
        trust_value = "aggregator"
    if trust_value is None:
        return None
    region_value = req.get("region")
    judge_value = req.get("judge_key")
    try:
        from datetime import date

        return PracticeItem(
            doc_ref=doc_ref,
            title=title.strip(),
            court=court.strip(),
            instance=instance.strip(),
            date=date.fromisoformat(date_raw[:10]),
            level=level.strip(),
            trust=trust_value,
            articles=article_refs,
            case_no=case_no.strip(),
            region=region_value if isinstance(region_value, str) else None,
            judge_key=judge_value if isinstance(judge_value, str) else None,
        )
    except Exception:
        return None


def _has_full_requisites(item: PracticeItem) -> bool:
    # PracticeItem сам валидирует обязательные поля; дополнительно проверяем case_no/articles.
    return bool(
        item.case_no
        and item.case_no.strip()
        and item.articles
        and item.court
        and item.title
    )


def _article_match(item: PracticeItem, norm_refs: list[str]) -> bool:
    """Совпадение по нормализованной статье: статья/часть (через norm_signature)."""
    wanted = {sig for ref in norm_refs if (sig := norm_signature(ref)) is not None}
    if not wanted:
        return False
    actual = {sig for ref in item.articles if (sig := norm_signature(ref)) is not None}
    return bool(wanted & actual)


def _dedupe_key(item: PracticeItem) -> str:
    case_no = (item.case_no or "").strip().lower()
    return "|".join(
        [
            case_no,
            item.date.isoformat(),
            item.court.strip().lower(),
            item.instance.strip().lower(),
        ]
    )


@dataclass
class PracticeHandlerConfig:
    adapters: list[BaseAdapter] | None = None
    limit: int = 10
    min_items: int = 1


@dataclass
class PracticeRunReport:
    task_id: str
    mode: str
    queries: list[str]
    found: int = 0
    accepted: int = 0
    rejected: int = 0
    skipped_disabled: int = 0
    errors: list[str] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)

    def add_reason(self, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "mode": self.mode,
            "queries": list(self.queries),
            "found": self.found,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "skipped_disabled": self.skipped_disabled,
            "errors": list(self.errors),
            "reasons": dict(self.reasons),
        }


def _empty_result(task: TaskV2, *, summary: str, reason: str) -> ResultItem:
    # reason фиксируется в misses.reason для диагностики, без ПДн и без текста документов.
    return ResultItem(
        task_id=task.task_id,
        norms=[],
        practice=[],
        misses=[
            Miss(
                what=summary,
                reason=reason,
                suggestion="Уточните нормы или повторите позже при доступном источнике.",
            )
        ],
        captcha_blocked=[],
        judge_key=task.judge.judge_key if task.judge is not None else None,
    )


def _build_bundle_safe(
    *,
    task: TaskV2,
    practice: list[PracticeItem],
    docs: dict[str, DocCandidate],
) -> KnowledgeBundle | None:
    practice_texts = []
    for item in practice:
        doc = docs.get(item.doc_ref)
        if doc is None:
            continue
        try:
            text_item = practice_text_from_document(
                doc,
                item.doc_ref,
                judge_key=item.judge_key or (task.judge.judge_key if task.judge else None),
                case_no=item.case_no,
            )
        except (BundleError, Exception):
            continue
        if text_item is not None:
            practice_texts.append(text_item)
    try:
        return build_bundle(
            package_id=task.package_id or f"pkg_task_{task.task_id}",
            generated_at=task.created_at,
            practice=practice_texts,
            max_bytes=BUNDLE_MAX_BYTES,
        )
    except Exception:
        return None


def build_practice_handler(config: PracticeHandlerConfig | None = None) -> TaskHandler:
    """Построить обработчик TaskV2 -> ResultItem для nightly/CLI."""
    cfg = config or PracticeHandlerConfig()
    adapters = list(cfg.adapters or [])
    limit = max(0, int(cfg.limit))
    state: dict[str, Any] = {"last_report": None, "last_bundle": None, "last_stats": None}

    def handler(task: TaskV2) -> ResultItem:
        refs = _norm_refs(task)
        report = PracticeRunReport(task_id=task.task_id, mode=task.mode, queries=refs)
        state["last_report"] = report
        state["last_bundle"] = None
        state["last_stats"] = None

        if not refs:
            report.add_reason("no_refs")
            result = _empty_result(task, summary=_EMPTY_SUMMARY, reason="no_refs")
            state["last_stats"] = make_stats(fetched=0, new=0, duplicates=0, rejected=0)
            _attach_bundle(result, None)
            return result

        if not adapters:
            report.add_reason("adapters_disabled")
            result = _empty_result(task, summary=_EMPTY_SUMMARY, reason=_DISABLED_REASON)
            state["last_stats"] = make_stats(fetched=0, new=0, duplicates=0, rejected=0)
            _attach_bundle(result, None)
            return result

        accepted: list[PracticeItem] = []
        accepted_docs: dict[str, DocCandidate] = {}
        seen: set[str] = set()
        found = 0

        for adapter in adapters:
            if _is_adapter_disabled(adapter):
                report.skipped_disabled += 1
                report.add_reason("adapter_disabled")
                continue

            for query in refs:
                links: list[str] = []
                try:
                    links.extend(_discover_links(adapter, query))
                    links.extend(_search_links(adapter, query))
                except Exception as exc:
                    report.errors.append(f"discover:{type(exc).__name__}")
                    report.add_reason("adapter_error")
                    continue

                # Дедуп ссылок в рамках прогона.
                uniq_links: list[str] = []
                seen_links: set[str] = set()
                for link in links:
                    if link not in seen_links:
                        seen_links.add(link)
                        uniq_links.append(link)

                for link in uniq_links:
                    if len(accepted) >= limit:
                        break
                    outcome = _fetch_one(adapter, link)
                    if outcome.status == "disabled":
                        report.skipped_disabled += 1
                        report.add_reason("adapter_disabled")
                        continue
                    if outcome.status == "blocked":
                        report.add_reason("blocked")
                        continue
                    if outcome.status == "unsupported":
                        report.add_reason("unsupported")
                        continue
                    if outcome.status == "error":
                        report.errors.append(outcome.reason or "adapter_error")
                        report.add_reason("adapter_error")
                        continue
                    if outcome.status != "ok":
                        report.add_reason(outcome.status)
                        continue

                    pairs = _candidate_practice_items(outcome, doc_prefix="docs_", index=found + 1)
                    for item, doc in pairs:
                        found += 1
                        report.found = found
                        if not _has_full_requisites(item):
                            report.rejected += 1
                            report.add_reason("missing_requisites")
                            continue
                        if not _article_match(item, refs):
                            # Причина фиксируется в отчёте, но не в тексте результата.
                            report.rejected += 1
                            report.add_reason("no_article_match")
                            continue
                        key = _dedupe_key(item)
                        if key in seen:
                            report.rejected += 1
                            report.add_reason("duplicate")
                            continue
                        seen.add(key)
                        accepted.append(item)
                        if doc is not None:
                            accepted_docs[item.doc_ref] = doc
                        report.accepted = len(accepted)
                        if len(accepted) >= limit:
                            break
                if len(accepted) >= limit:
                    break
            if len(accepted) >= limit:
                break

        if not accepted:
            # Если были только отключённые адаптеры/ошибки - всё равно валидный пустой результат.
            reason = "no_public_acts_found"
            if report.reasons.get("adapter_disabled") and report.found == 0:
                reason = _DISABLED_REASON
            elif report.reasons.get("adapter_error") and report.found == 0:
                reason = "adapter_error"
            result = _empty_result(task, summary=_EMPTY_SUMMARY, reason=reason)
            stats = make_stats(
                fetched=found,
                new=0,
                duplicates=report.reasons.get("duplicate", 0),
                rejected=report.rejected,
            )
            state["last_stats"] = stats
            _attach_bundle(result, None)
            return result

        bundle = _build_bundle_safe(task=task, practice=accepted, docs=accepted_docs)
        stats = make_stats(
            fetched=found,
            new=len(accepted),
            duplicates=report.reasons.get("duplicate", 0),
            rejected=report.rejected,
        )
        state["last_stats"] = stats
        state["last_bundle"] = bundle

        result = ResultItem(
            task_id=task.task_id,
            norms=[],
            practice=accepted,
            misses=[],
            captcha_blocked=[],
            judge_key=task.judge.judge_key if task.judge is not None else None,
        )
        _attach_bundle(result, bundle)
        return result

    # Удобные атрибуты для тестов/отчёта.
    handler.last_report = state  # type: ignore[attr-defined]
    handler.config = cfg  # type: ignore[attr-defined]

    def _get_last_report() -> PracticeRunReport | None:
        report = state.get("last_report")
        return report if isinstance(report, PracticeRunReport) else None

    def _get_last_bundle() -> KnowledgeBundle | None:
        bundle = state.get("last_bundle")
        return bundle if isinstance(bundle, KnowledgeBundle) else None

    def _get_last_stats() -> Stats | None:
        stats = state.get("last_stats")
        return stats if isinstance(stats, Stats) else None

    handler.get_last_report = _get_last_report  # type: ignore[attr-defined]
    handler.get_last_bundle = _get_last_bundle  # type: ignore[attr-defined]
    handler.get_last_stats = _get_last_stats  # type: ignore[attr-defined]
    return handler


def _attach_bundle(result: ResultItem, bundle: KnowledgeBundle | None) -> None:
    # ResultItem не имеет поля bundle; атрибут используется nightly для публикации.
    try:
        object.__setattr__(result, "knowledge_bundle", bundle)
    except Exception:
        with contextlib.suppress(Exception):
            result.__dict__["knowledge_bundle"] = bundle