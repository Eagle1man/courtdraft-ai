"""Мост офлайн-контура А к модулю «Корреспондент» (контур Б).

Модуль ``correspondent/`` умеет принимать задание ``TaskV2``, сверять редакции
норм и практику и возвращать подписанный манифест и пакет текстов. Этот скрипт
связывает его с офлайн-программой: собирает задание из норм или карточек дела,
кладёт его в exchange-папку, читает результат и отдаёт тексты в Practice RAG.

Что важно и не обсуждается:

* в задание уходят только реквизиты норм (``ст. 75 УПК``), фильтры и
  терминологический ``focus``. ФИО, суммы, номера дел, «том/л.д.» остаются на
  контуре А;
* санитайзер ``correspondent.sanitizer`` работает fail-closed: найденное не
  вырезается, а задание отклоняется целиком;
* подпись HMAC-SHA256 проверяется **до** разбора JSON;
* тексты документов в журнал и вывод не пишутся — только счётчики.

Быстрый старт (PowerShell, из ``backend``)::

    # 1. Ключ обмена: строка >= 32 байт или 64 hex-символа.
    $env:CORRESPONDENT_EXCHANGE_KEY = '<ключ>'

    # 2. Задание по нормам (JSON-список строк или объектов ref/edition_as_of).
    python scripts/correspondent_bridge.py build-task `
        --norms '["ст. 158 ч.2 УК", "ст. 75 УПК"]' `
        --focus "квалификация кражи и допустимость доказательств" `
        --out task.json

    # В PowerShell вложенные кавычки JSON ломаются — надёжнее файл:
    python scripts/correspondent_bridge.py build-task --norms-file norms.json ...

    # 2a. Задание по карточкам дела (нормы и аргументы из case_cards).
    python scripts/correspondent_bridge.py build-task `
        --card-ids card_0001 card_0002 `
        --focus "квалификация кражи" --out task.json

    # 3. Отправить подписанное задание в exchange/tasks.
    python scripts/correspondent_bridge.py send --task task.json --exchange exchange

    # 4. Принять результат: подпись, валидация, сводка.
    python scripts/correspondent_bridge.py receive --exchange exchange
    python scripts/correspondent_bridge.py receive --exchange exchange --ingest

    # 5. Состояние обмена и «квитанций» (подписи каждого файла).
    python scripts/correspondent_bridge.py status --exchange exchange

``receive --ingest`` передаёт тексты в существующий RAG только когда хранилище
доступно офлайн (файловый/серверный Qdrant). Встроенный ``memory``-режим
пропускается: индекс живёт лишь в процессе скрипта и не переживает выход.
Тексты при этом не теряются — они остаются в проверенном пакете знаний.
"""

# ruff: noqa: E402, I001

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

BACKEND_ROOT = Path(__file__).resolve().parents[1]
CORRESPONDENT_DIR = BACKEND_ROOT.parent / "correspondent"

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
# Добавляем в конец, а не в начало: плоская раскладка модуля содержит
# `queue.py`, и stdlib-модуль с тем же именем должен выигрывать.
if str(CORRESPONDENT_DIR) not in sys.path:
    sys.path.append(str(CORRESPONDENT_DIR))

from app.models.entities import CaseCard
from exchange import (  # type: ignore[import-not-found]
    MIN_KEY_BYTES,
    ExchangeError,
    canonical_json,
    key_from_env,
    list_results,
    read_bundle,
    read_manifest,
    read_signed,
    write_signed,
    write_task,
)
from models import (  # type: ignore[import-not-found]
    NORM_REF_RE,
    TASK_MAX_LIFETIME,
    KnowledgeBundle,
    Manifest,
    TaskV2,
    generate_task_id,
    id_to_code,
)
from sanitizer import sanitize, write_journal  # type: ignore[import-not-found]

#: Отношения графа, которые делают карточку источником аргумента.
SUPPORT_RELS: frozenset[str] = frozenset({"supports", "based_on", "contradicts"})

_REF_KEYS: tuple[str, ...] = ("ref", "norm_ref", "reference", "article_ref", "law_ref")
_LIST_KEYS: tuple[str, ...] = (
    "articles",
    "norms",
    "norm_refs",
    "references",
    "refs",
    "law_refs",
)
_DATE_KEYS: tuple[str, ...] = ("edition_as_of", "as_of", "effective_on", "event_date", "date")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")

# Поиск реквизита внутри свободного текста заголовка карточки. Отдельный
# шаблон, потому что NORM_REF_RE требует полного совпадения строки.
_NORM_SEARCH = re.compile(
    r"(?:ст\.|статья|статьи)\s*\d+(?:\.\d+)?"
    r"(?:\s*ч\.\s*\d+(?:\.\d+)?)?"
    r"(?:\s*п\.\s*[а-яё0-9]+)?"
    r"\s*(?:УК|УПК|ГК|ГПК|АПК|КоАП|ТК|СК|ЖК|НК|УИК)"
    r"(?:\s*РФ)?",
    re.IGNORECASE,
)


class BridgeError(RuntimeError):
    """Мост не может выполнить операцию; сообщение безопасно для вывода."""


class SanitizerRejectedError(BridgeError):
    """Задание отклонено санитайзером (fail-closed)."""

    def __init__(self, report: Any) -> None:
        reasons = ", ".join(str(item) for item in report.reasons())
        if not reasons:
            reasons = f"pass2={report.pass2}"
        super().__init__("задание отклонено санитайзером: " + reasons)
        self.report: Any = report


# ── Даты, реквизиты, карточки ─────────────────────────────────────────────


def _coerce_date(value: object) -> date | None:
    """Дата из JSON-значения: ISO, «ДД.ММ.ГГГГ», date/datetime. Иначе None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            try:
                return datetime.strptime(text, "%d.%m.%Y").date()
            except ValueError:
                return None
    return None


def _card_edition(data: Mapping[str, Any], fallback: date) -> date:
    """Дата, на которую нужна редакция: поле карточки либо общая ``--as-of``."""
    for key in _DATE_KEYS:
        parsed = _coerce_date(data.get(key))
        if parsed is not None:
            return parsed
    return fallback


def norm_ref_from_text(text: str) -> str | None:
    """Вытащить реквизит нормы из строки, если он там есть целиком.

    Возвращает нормализованную строку («ст. 75 ч.1 УПК») либо ``None``.
    Свободный текст без кодека не принимается: неполный реквизит станет
    поводом для догадки, а догадка в задании недопустима.
    """
    match = _NORM_SEARCH.search(text or "")
    if match is None:
        return None
    candidate = " ".join(match.group(0).split())
    if NORM_REF_RE.match(candidate) is None:
        return None
    return candidate


def _compose_ref(data: Mapping[str, Any]) -> str | None:
    """Собрать реквизит из компонентов карточки: статья + кодекс (+ часть)."""
    article = data.get("article", data.get("article_no"))
    code = data.get("code", data.get("code_id"))
    if article is None or code is None:
        return None
    article_text = str(article).strip()
    code_text = str(code).strip()
    if not article_text or not code_text:
        return None
    letter = id_to_code(code_text) or code_text
    ref = f"ст. {article_text}"
    part = data.get("part")
    if part is not None and str(part).strip():
        ref += f" ч. {str(part).strip()}"
    point = data.get("point", data.get("paragraph"))
    if point is not None and str(point).strip():
        ref += f" п. {str(point).strip()}"
    ref += f" {letter}"
    return norm_ref_from_text(ref)


def _candidate_strings(data: Mapping[str, Any]) -> list[str]:
    """Все строковые кандидаты в реквизиты из данных карточки."""
    candidates: list[str] = []
    for key in (*_REF_KEYS, *_LIST_KEYS):
        value = data.get(key)
        if isinstance(value, str):
            candidates.append(value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str):
                    candidates.append(item)
                elif isinstance(item, Mapping):
                    nested = item.get("ref", item.get("norm_ref", item.get("reference")))
                    if isinstance(nested, str):
                        candidates.append(nested)
                    else:
                        composed = _compose_ref(item)
                        if composed is not None:
                            candidates.append(composed)
    return candidates


def refs_from_card(card: CaseCard, *, as_of: date) -> list[tuple[str, date]]:
    """Реквизиты норм из карточки ``norm`` или ``argument``.

    Для карточки нормы дополнительно смотрится заголовок: в графе дела он
    часто и есть реквизит («ст. 158 ч.2 УК»). Для аргумента заголовок не
    сканируется — там рассуждение, и случайное число выглядело бы нормой.
    """
    data: Mapping[str, Any] = card.data if isinstance(card.data, dict) else {}
    edition = _card_edition(data, as_of)
    texts: list[str] = list(_candidate_strings(data))
    composed = _compose_ref(data)
    if composed is not None:
        texts.append(composed)
    if card.type == "norm" and card.title:
        texts.append(card.title)

    found: dict[str, date] = {}
    for text in texts:
        ref = norm_ref_from_text(text)
        if ref is not None:
            found.setdefault(ref, edition)
    return list(found.items())


async def collect_norms_from_cards(
    session: AsyncSession,
    card_ids: Sequence[str],
    *,
    as_of: date | None = None,
) -> list[tuple[str, date]]:
    """Нормы из карточек ``case_cards`` по явному списку id.

    Аргумент тянет за собой нормы, на которые ссылается рёбрами
    ``supports`` / ``based_on`` / ``contradicts``: иначе задание по
    аргументу осталось бы без единой нормы. Отсутствующий id — ошибка, а не
    тихий пропуск: оператор должен знать, что карточка не найдена.
    """
    ordered_ids: list[str] = []
    for card_id in card_ids:
        cleaned = str(card_id).strip()
        if cleaned and cleaned not in ordered_ids:
            ordered_ids.append(cleaned)
    if not ordered_ids:
        raise BridgeError("--card-ids пуст: нечего читать из case_cards")

    rows = list(
        (
            await session.execute(select(CaseCard).where(CaseCard.id.in_(ordered_ids)))
        )
        .scalars()
        .all()
    )
    by_id = {card.id: card for card in rows}
    missing = [card_id for card_id in ordered_ids if card_id not in by_id]
    if missing:
        raise BridgeError("карточки не найдены: " + ", ".join(missing))

    moment = as_of or date.today()
    result: dict[str, date] = {}
    linked_ids: list[str] = []
    for card_id in ordered_ids:
        card = by_id[card_id]
        for ref, edition in refs_from_card(card, as_of=moment):
            result.setdefault(ref, edition)
        if card.type != "argument":
            continue
        for link in card.links or []:
            rel = str(link.get("rel", "")).strip()
            target = str(link.get("to", "")).strip()
            if rel in SUPPORT_RELS and target and target not in by_id:
                linked_ids.append(target)

    if linked_ids:
        linked_rows = list(
            (
                await session.execute(
                    select(CaseCard).where(CaseCard.id.in_(linked_ids))
                )
            )
            .scalars()
            .all()
        )
        for card in linked_rows:
            if card.type != "norm":
                continue
            for ref, edition in refs_from_card(card, as_of=moment):
                result.setdefault(ref, edition)

    if not result:
        raise BridgeError(
            "в карточках не найдено ни одного реквизита нормы "
            "(нужен ref/article+code или ссылка на карточку нормы)"
        )
    return list(result.items())


# ── Сборка задания ────────────────────────────────────────────────────────


def _normalize_norm_items(
    norms: Sequence[object], as_of: date
) -> list[dict[str, object]]:
    """Привести входные нормы к виду ``[{"ref", "edition_as_of"}]``."""
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for raw in norms:
        edition = as_of
        if isinstance(raw, str):
            ref = raw
        elif isinstance(raw, Mapping):
            value = raw.get("ref")
            if not isinstance(value, str):
                raise BridgeError("элемент нормы должен содержать строковое поле ref")
            ref = value
            parsed = _coerce_date(raw.get("edition_as_of"))
            if parsed is not None:
                edition = parsed
        else:
            raise BridgeError(f"неподдерживаемый элемент нормы: {type(raw).__name__}")
        cleaned = " ".join(ref.split())
        if not cleaned:
            raise BridgeError("пустой реквизит нормы")
        if cleaned in seen:
            continue
        seen.add(cleaned)
        items.append({"ref": cleaned, "edition_as_of": edition.isoformat()})
    if not items:
        raise BridgeError(
            "не передано ни одной нормы: нужен --norms, --card-ids или --article"
        )
    return items


def build_task(
    norms: Sequence[object],
    *,
    focus: str,
    as_of: date | None = None,
    mode: str = "case",
    package_id: str | None = None,
    judge_key: str | None = None,
    court: str | None = None,
    judge_profile_url: str | None = None,
    judge_region: str | None = None,
    judge_instance: str | None = None,
    person_names: Sequence[str] = (),
    journal_path: str | Path | None = None,
    task_id: str | None = None,
    now: datetime | None = None,
) -> Any:
    """Собрать ``TaskV2`` и прогнать его через санитайзер.

    Режим по умолчанию — ``case`` («по делу»). ``package`` требует
    ``package_id``: без него задания не сгруппировать. Блок судьи передаёт
    только суррогатный ключ, код суда и публичный профиль — ФИО остаётся на
    контуре А.
    """
    if mode not in {"case", "package"}:
        raise BridgeError("--mode должен быть case или package")
    if mode == "package" and not package_id:
        raise BridgeError("режим package требует --package-id")

    judge_supplied = any(
        value is not None
        for value in (judge_key, court, judge_profile_url, judge_region, judge_instance)
    )
    judge: dict[str, object] | None = None
    if judge_supplied:
        if not (judge_key and court and judge_profile_url):
            raise BridgeError(
                "блок судьи требует --judge-key, --court и --judge-profile-url"
            )
        judge = {
            "judge_key": judge_key,
            "court_code": court,
            "profile_url": judge_profile_url,
        }
        if judge_region is not None:
            judge["region"] = judge_region
        if judge_instance is not None:
            judge["instance"] = judge_instance

    moment = now or datetime.now(UTC)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise BridgeError("--now должен содержать часовой пояс")
    edition_as_of = as_of or date.today()

    payload: dict[str, object] = {
        "task_id": task_id or str(generate_task_id(moment.date())),
        "mode": mode,
        "created_at": moment.isoformat(),
        "expires_at": (moment + TASK_MAX_LIFETIME).isoformat(),
        "package_id": package_id,
        "norms": _normalize_norm_items(norms, edition_as_of),
        "focus": focus,
    }
    if judge is not None:
        payload["judge"] = judge

    try:
        task = TaskV2.model_validate(payload)
    except ValidationError as exc:
        raise BridgeError("задание не прошло валидацию: " + _format_validation(exc)) from exc

    report = sanitize(task, person_names=tuple(person_names))
    if journal_path is not None:
        write_journal(journal_path, report, task_id=str(task.task_id))
    if not report.allowed:
        raise SanitizerRejectedError(report)
    return task


# ── Отправка и приём ──────────────────────────────────────────────────────


def send_task(
    exchange_dir: str | Path,
    task: Any,
    key: bytes,
    *,
    overwrite: bool = False,
) -> Path:
    """Подписать HMAC-SHA256 и положить задание в ``<exchange>/tasks``."""
    result: Path = write_task(exchange_dir, task, key, overwrite=overwrite)
    return result


def _manifest_paths(exchange_dir: str | Path) -> list[Path]:
    """Манифесты в ``results``: пакеты знаний (``*.knowledge.json``) не в счёт."""
    return [
        path
        for path in list_results(exchange_dir)
        if not path.name.endswith(".knowledge.json")
    ]


def _norm_bucket(status: str) -> str:
    """Классификация статуса сверки нормы для сводки."""
    if status.startswith("changed_after_"):
        return "changed"
    if status.startswith("unchanged_since_"):
        return "unchanged"
    if status == "revoked":
        return "revoked"
    if status in {"no_registry_entry", "not_found"}:
        return "no_entry"
    return "unknown"


@dataclass
class IngestReport:
    """Итог передачи текстов в RAG. Тексты документов здесь не хранятся."""

    status: str
    reason: str = ""
    norms: int = 0
    practice: int = 0
    documents: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reason": self.reason,
            "norms": self.norms,
            "practice": self.practice,
            "documents": self.documents,
        }


@dataclass
class BundleEntry:
    """Проверенный пакет знаний из манифеста."""

    path: str
    package_id: str
    norms: int
    practice: int
    templates: int

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "package_id": self.package_id,
            "norms": self.norms,
            "practice": self.practice,
            "templates": self.templates,
        }


@dataclass
class ReceiveReport:
    """Сводка принятого результата контура Б."""

    manifests: list[str] = field(default_factory=list)
    tasks: list[str] = field(default_factory=list)
    norms_total: int = 0
    norms_changed: int = 0
    norms_unchanged: int = 0
    norms_revoked: int = 0
    norms_no_entry: int = 0
    norms_unknown: int = 0
    practice_total: int = 0
    practice_official: int = 0
    misses_total: int = 0
    misses: list[dict[str, str]] = field(default_factory=list)
    blocked_total: int = 0
    blocked: list[dict[str, str]] = field(default_factory=list)
    bundles: list[BundleEntry] = field(default_factory=list)
    ingest: list[IngestReport] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "manifests": self.manifests,
            "tasks": self.tasks,
            "norms_total": self.norms_total,
            "norms_changed": self.norms_changed,
            "norms_unchanged": self.norms_unchanged,
            "norms_revoked": self.norms_revoked,
            "norms_no_entry": self.norms_no_entry,
            "norms_unknown": self.norms_unknown,
            "practice_total": self.practice_total,
            "practice_official": self.practice_official,
            "misses_total": self.misses_total,
            "misses": self.misses,
            "blocked_total": self.blocked_total,
            "blocked": self.blocked,
            "bundles": [entry.as_dict() for entry in self.bundles],
            "ingest": [entry.as_dict() for entry in self.ingest],
        }


def _accumulate_manifest(report: ReceiveReport, manifest: Any) -> None:
    """Добавить результат задания в сводку. Тексты не копируются."""
    report.manifests.append(str(manifest.package_id))
    for result in manifest.results:
        task_id = str(result.task_id)
        if task_id not in report.tasks:
            report.tasks.append(task_id)
        for norm in result.norms:
            report.norms_total += 1
            bucket = _norm_bucket(str(norm.status))
            if bucket == "changed":
                report.norms_changed += 1
            elif bucket == "unchanged":
                report.norms_unchanged += 1
            elif bucket == "revoked":
                report.norms_revoked += 1
            elif bucket == "no_entry":
                report.norms_no_entry += 1
            else:
                report.norms_unknown += 1
        report.practice_total += len(result.practice)
        report.practice_official += sum(
            1 for item in result.practice if item.trust == "official"
        )
        for miss in result.misses:
            report.misses_total += 1
            report.misses.append(
                {
                    "what": str(miss.what),
                    "reason": str(miss.reason),
                    "suggestion": str(miss.suggestion or ""),
                }
            )
        for blocked in result.captcha_blocked:
            report.blocked_total += 1
            report.blocked.append(
                {"domain": str(blocked.domain), "until": str(blocked.until)}
            )


async def receive(
    exchange_dir: str | Path,
    key: bytes,
    *,
    ingest: bool = False,
    manifest_paths: Sequence[str | Path] | None = None,
    store: Any = None,
    embedder: Any = None,
) -> ReceiveReport:
    """Принять результат: подпись → валидация → сводка → (опционально) RAG.

    Любая ошибка подписи или схемы прерывает приём: недоподписанный пакет не
    должен попасть в индекс. Пустой ``results`` — тоже ошибка, а не «ноль».
    """
    paths = (
        [Path(item) for item in manifest_paths]
        if manifest_paths is not None
        else _manifest_paths(exchange_dir)
    )
    if not paths:
        raise BridgeError(
            f"в {Path(exchange_dir) / 'results'} нет манифестов результатов"
        )

    report = ReceiveReport()
    ingested_bundles: set[Path] = set()
    results_dir = Path(exchange_dir) / "results"

    for path in paths:
        manifest = read_manifest(path, key)
        _accumulate_manifest(report, manifest)
        if manifest.content_ref is None:
            continue
        bundle_path = results_dir / str(manifest.content_ref)
        bundle = read_bundle(bundle_path, key)
        report.bundles.append(
            BundleEntry(
                path=str(bundle_path.name),
                package_id=str(bundle.package_id),
                norms=len(bundle.norms),
                practice=len(bundle.practice),
                templates=len(bundle.templates),
            )
        )
        if not ingest or bundle_path in ingested_bundles:
            continue
        ingested_bundles.add(bundle_path)
        report.ingest.append(
            await ingest_bundle(bundle, store=store, embedder=embedder)
        )

    if ingest and not report.ingest:
        report.ingest.append(
            IngestReport(
                status="skipped",
                reason="в манифестах нет content_ref: передавать в RAG нечего",
            )
        )
    return report


# ── Передача текстов в RAG ────────────────────────────────────────────────


def _slug(value: str) -> str:
    """Безопасный детерминированный суффикс chunk_id."""
    return re.sub(r"[^0-9A-Za-zА-Яа-яЁё_.-]+", "_", value).strip("_") or "item"


def _resolve_ingest_backends() -> tuple[Any, Any, str]:
    """Подобрать хранилище и эмбеддер. Пусто — деградация, а не падение."""
    try:
        from app.config import QdrantMode, get_settings
        from app.embeddings import build_embedding_provider
        from app.rag.shared import get_store

        cfg = get_settings()
        if cfg.qdrant_mode is QdrantMode.MEMORY:
            return (
                None,
                None,
                "qdrant_mode=memory: встроенный индекс живёт только в процессе",
            )
        store = get_store(cfg)
        if not store.health():
            return None, None, "Qdrant недоступен"
        return store, build_embedding_provider(cfg), ""
    except Exception as exc:  # noqa: BLE001 - деградация не должна ронять приём
        return None, None, f"RAG недоступен: {type(exc).__name__}"


def _norm_ingest_items(bundle: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for norm in bundle.norms:
        ref = str(norm.ref)
        items.append(
            {
                "chunk_id": f"corr_norm_{_slug(ref)}",
                "document_id": ref,
                "filename": f"{_slug(ref)}.txt",
                "document_type": "NORM",
                "text": str(norm.text),
                "court": None,
                "category": None,
                "metadata": {
                    "ref": ref,
                    "anchor_hash": str(norm.anchor_hash),
                    "source_url": str(norm.source_url),
                    "edition_as_of": (
                        norm.edition_as_of.isoformat()
                        if norm.edition_as_of is not None
                        else None
                    ),
                    "in_force_from": (
                        norm.in_force_from.isoformat()
                        if norm.in_force_from is not None
                        else None
                    ),
                    "correspondent_package": str(bundle.package_id),
                },
            }
        )
    return items


def _practice_ingest_items(bundle: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for practice in bundle.practice:
        doc_ref = str(practice.doc_ref)
        items.append(
            {
                "chunk_id": f"corr_practice_{_slug(doc_ref)}",
                "document_id": doc_ref,
                "filename": f"{_slug(doc_ref)}.txt",
                "document_type": "PRACTICE",
                "text": str(practice.text),
                "court": str(practice.court),
                "category": None,
                "metadata": {
                    "doc_ref": doc_ref,
                    "content_hash": str(practice.content_hash),
                    "source_url": str(practice.source_url),
                    "court": str(practice.court),
                    "instance": str(practice.instance),
                    "date": practice.date.isoformat(),
                    "level": str(practice.level),
                    "trust": str(practice.trust),
                    "articles": list(practice.articles),
                    "region": practice.region,
                    "judge_key": practice.judge_key,
                    "correspondent_package": str(bundle.package_id),
                },
            }
        )
    return items


async def ingest_bundle(
    bundle: Any,
    *,
    store: Any = None,
    embedder: Any = None,
) -> IngestReport:
    """Передать тексты пакета в Practice RAG (нормы — в ``legal_laws``).

    Если хранилища нет, возвращается ``skipped``: пакет уже сохранён и
    проверен, поэтому потерять его нельзя. Ошибка записи — ``failed``, а не
    исключение: приём результата важнее индексации.
    """
    if store is None or embedder is None:
        default_store, default_embedder, reason = _resolve_ingest_backends()
        if store is None:
            store = default_store
        if embedder is None:
            embedder = default_embedder
        if store is None or embedder is None:
            return IngestReport(
                status="skipped",
                reason=reason or "хранилище или эмбеддер недоступны",
            )

    try:
        from app.embeddings.base import Embedding
        from app.rag.practice import PRACTICE_COLLECTION
        from app.rag.store import CollectionName
    except Exception as exc:  # noqa: BLE001
        return IngestReport(
            status="skipped",
            reason=f"backend RAG недоступен: {type(exc).__name__}",
        )

    norm_items = _norm_ingest_items(bundle)
    practice_items = _practice_ingest_items(bundle)
    items = norm_items + practice_items
    if not items:
        return IngestReport(status="skipped", reason="пакет пуст: текстов нет")

    try:
        vectors = await embedder.embed([item["text"] for item in items])
        if len(vectors) != len(items):
            return IngestReport(
                status="failed",
                reason=f"эмбеддер вернул {len(vectors)} векторов на {len(items)} текстов",
            )
        embeddings = [
            Embedding(
                vector=vector,
                chunk_id=item["chunk_id"],
                document_id=item["document_id"],
                filename=item["filename"],
                document_type=item["document_type"],
                text=item["text"][:4000],
                court=item["court"],
                category=item["category"],
                metadata=item["metadata"],
            )
            for item, vector in zip(items, vectors, strict=True)
        ]
    except Exception as exc:  # noqa: BLE001
        return IngestReport(
            status="failed", reason=f"эмбеддинги не построены: {type(exc).__name__}"
        )

    written = 0
    try:
        if norm_items:
            written += int(store.upsert(CollectionName.LAWS.value, embeddings[: len(norm_items)]))
        if practice_items:
            written += int(store.upsert(PRACTICE_COLLECTION, embeddings[len(norm_items) :]))
    except Exception as exc:  # noqa: BLE001
        return IngestReport(
            status="failed", reason=f"запись в хранилище не удалась: {type(exc).__name__}"
        )

    if written != len(items):
        return IngestReport(
            status="failed",
            reason=f"записано {written} из {len(items)} текстов",
            norms=0,
            practice=0,
            documents=written,
        )
    return IngestReport(
        status="ingested",
        norms=len(norm_items),
        practice=len(practice_items),
        documents=written,
    )


# ── Состояние обмена ──────────────────────────────────────────────────────


@dataclass
class FileCheck:
    """Проверка одного файла обмена: подпись и схема."""

    path: str
    kind: str
    ok: bool
    subject: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "kind": self.kind,
            "ok": self.ok,
            "subject": self.subject,
            "detail": self.detail,
        }


@dataclass
class ExchangeStatus:
    """Сводка exchange-папки: задания, манифесты, пакеты знаний."""

    exchange_dir: str
    tasks: list[FileCheck] = field(default_factory=list)
    results: list[FileCheck] = field(default_factory=list)
    bundles: list[FileCheck] = field(default_factory=list)

    @property
    def verified(self) -> int:
        return sum(1 for item in (*self.tasks, *self.results, *self.bundles) if item.ok)

    @property
    def broken(self) -> int:
        return sum(1 for item in (*self.tasks, *self.results, *self.bundles) if not item.ok)

    def as_dict(self) -> dict[str, object]:
        return {
            "exchange_dir": self.exchange_dir,
            "verified": self.verified,
            "broken": self.broken,
            "tasks": [item.as_dict() for item in self.tasks],
            "results": [item.as_dict() for item in self.results],
            "bundles": [item.as_dict() for item in self.bundles],
        }


def _inspect_task(payload: bytes) -> tuple[str, str]:
    task = TaskV2.model_validate_json(payload)
    detail = (
        f"mode={task.mode}; норм={len(task.norms)}; "
        f"истекает={task.expires_at.isoformat()}"
    )
    return str(task.task_id), detail


def _inspect_manifest_payload(payload: bytes) -> tuple[str, str]:
    manifest = Manifest.model_validate_json(payload)
    detail = f"задач={manifest.tasks_done}; content_ref={manifest.content_ref or '—'}"
    return str(manifest.package_id), detail


def _inspect_bundle_payload(payload: bytes) -> tuple[str, str]:
    bundle = KnowledgeBundle.model_validate_json(payload)
    detail = (
        f"норм={len(bundle.norms)}; практики={len(bundle.practice)}; "
        f"шаблонов={len(bundle.templates)}"
    )
    return str(bundle.package_id), detail


def _check_file(path: Path, key: bytes, kind: str, inspector: Any) -> FileCheck:
    """Проверить подпись и схему, не бросая исключение наружу."""
    try:
        payload = read_signed(path, key)
        subject, detail = inspector(payload)
    except ValidationError as exc:
        return FileCheck(
            path=path.name, kind=kind, ok=False, detail=_format_validation(exc)
        )
    except ExchangeError as exc:
        return FileCheck(path=path.name, kind=kind, ok=False, detail=str(exc))
    except OSError as exc:
        return FileCheck(path=path.name, kind=kind, ok=False, detail=str(exc))
    return FileCheck(path=path.name, kind=kind, ok=True, subject=subject, detail=detail)


def status(exchange_dir: str | Path, key: bytes) -> ExchangeStatus:
    """Проверить каждый файл обмена: задание, манифест, пакет знаний."""
    root = Path(exchange_dir)
    report = ExchangeStatus(exchange_dir=str(root))

    tasks_dir = root / "tasks"
    if tasks_dir.is_dir():
        for path in sorted(
            item for item in tasks_dir.glob("*.json") if not item.name.endswith(".sig")
        ):
            report.tasks.append(_check_file(path, key, "task", _inspect_task))

    for path in _manifest_paths(root):
        report.results.append(
            _check_file(path, key, "manifest", _inspect_manifest_payload)
        )

    results_dir = root / "results"
    if results_dir.is_dir():
        for path in sorted(results_dir.glob("*.knowledge.json")):
            report.bundles.append(
                _check_file(path, key, "bundle", _inspect_bundle_payload)
            )
    return report


# ── CLI ───────────────────────────────────────────────────────────────────


def _format_validation(exc: ValidationError) -> str:
    """Короткое описание ошибок схемы без значений полей."""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts) or "неизвестная ошибка схемы"


def _parse_norms_json(raw: str) -> list[object]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BridgeError(f"--norms: некорректный JSON ({exc.msg})") from exc
    if not isinstance(data, list):
        raise BridgeError("--norms ожидает JSON-список строк или объектов")
    return list(data)


def _key_from_args(args: argparse.Namespace) -> bytes:
    key_file = args.key_file
    if key_file:
        raw = Path(key_file).read_text(encoding="utf-8").strip()
        key = bytes.fromhex(raw) if _HEX64_RE.match(raw) else raw.encode("utf-8")
        if len(key) < MIN_KEY_BYTES:
            raise BridgeError(f"ключ из файла короче {MIN_KEY_BYTES} байт")
        return key
    try:
        env_key: bytes = key_from_env()
        return env_key
    except Exception as exc:  # noqa: BLE001 - сообщение ключа не содержит
        raise BridgeError(
            "ключ обмена не задан: CORRESPONDENT_EXCHANGE_KEY или --key-file"
        ) from exc


def _emit(payload: Mapping[str, object]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    with contextlib.suppress(AttributeError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print(text)


async def load_card_norms(
    card_ids: Sequence[str],
    *,
    db_url: str | None = None,
    as_of: date | None = None,
) -> list[tuple[str, date]]:
    """Прочитать нормы из карточек дела через штатное подключение backend."""
    from app.config import get_settings
    from app.db.session import create_engine_and_session

    settings = get_settings()
    if db_url:
        settings = settings.model_copy(update={"database_url": db_url})
    async with create_engine_and_session(settings) as (
        _engine,
        factory,
    ), factory() as session:
        return await collect_norms_from_cards(session, card_ids, as_of=as_of)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="correspondent_bridge",
        description="Мост контура А к модулю «Корреспондент» (контур Б).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build-task", help="собрать TaskV2 и проверить санитайзером")
    build.add_argument("--norms", default=None, help='JSON: ["ст. 75 УПК", ...]')
    build.add_argument("--norms-file", default=None, help="файл с тем же JSON-списком")
    build.add_argument("--card-ids", nargs="+", default=None)
    build.add_argument("--article", action="append", default=[])
    build.add_argument("--focus", required=True)
    build.add_argument("--mode", choices=("case", "package"), default="case")
    build.add_argument("--package-id", default=None)
    build.add_argument("--judge-key", default=None)
    build.add_argument("--court", default=None, help="код суда (не название с пробелами)")
    build.add_argument("--judge-profile-url", default=None)
    build.add_argument("--judge-region", default=None)
    build.add_argument("--judge-instance", default=None)
    build.add_argument("--as-of", default=None, help="дата редакции YYYY-MM-DD")
    build.add_argument("--person", action="append", default=[])
    build.add_argument("--journal", default=None)
    build.add_argument("--task-id", default=None)
    build.add_argument("--out", default=None)
    build.add_argument("--db-url", default=None)

    send = sub.add_parser("send", help="подписать и положить задание в exchange")
    send.add_argument("--task", required=True)
    send.add_argument("--exchange", required=True)
    send.add_argument("--overwrite", action="store_true")
    send.add_argument("--key-file", default=None)

    recv = sub.add_parser("receive", help="принять манифест и пакет знаний")
    recv.add_argument("--exchange", required=True)
    recv.add_argument("--manifest", action="append", default=None)
    recv.add_argument("--ingest", action="store_true")
    recv.add_argument("--key-file", default=None)

    stat = sub.add_parser("status", help="сводка exchange и проверка подписей")
    stat.add_argument("--exchange", required=True)
    stat.add_argument("--key-file", default=None)
    return parser


def _cmd_build_task(args: argparse.Namespace) -> int:
    as_of = _coerce_date(args.as_of)
    if args.as_of is not None and as_of is None:
        raise BridgeError("--as-of ожидает дату YYYY-MM-DD")

    raw_norms: list[object] = []
    if args.norms:
        raw_norms.extend(_parse_norms_json(args.norms))
    if args.norms_file:
        text = Path(args.norms_file).read_text(encoding="utf-8-sig")
        raw_norms.extend(_parse_norms_json(text))
    if args.card_ids:
        card_norms = asyncio.run(
            load_card_norms(args.card_ids, db_url=args.db_url, as_of=as_of)
        )
        raw_norms.extend(
            {"ref": ref, "edition_as_of": edition.isoformat()}
            for ref, edition in card_norms
        )
    raw_norms.extend(args.article)

    task = build_task(
        raw_norms,
        focus=args.focus,
        as_of=as_of,
        mode=args.mode,
        package_id=args.package_id,
        judge_key=args.judge_key,
        court=args.court,
        judge_profile_url=args.judge_profile_url,
        judge_region=args.judge_region,
        judge_instance=args.judge_instance,
        person_names=args.person,
        journal_path=args.journal,
        task_id=args.task_id,
    )
    out = Path(args.out) if args.out else Path.cwd() / f"{task.task_id}.task.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(canonical_json(task), encoding="utf-8", newline="\n")
    _emit(
        {
            "task_id": str(task.task_id),
            "path": str(out),
            "mode": str(task.mode),
            "norms": len(task.norms),
        }
    )
    return 0


def _cmd_send(args: argparse.Namespace) -> int:
    key = _key_from_args(args)
    payload = json.loads(Path(args.task).read_text(encoding="utf-8-sig"))
    try:
        task = TaskV2.model_validate(payload)
    except ValidationError as exc:
        raise BridgeError("задание не прошло валидацию: " + _format_validation(exc)) from exc
    path = send_task(args.exchange, task, key, overwrite=args.overwrite)
    _emit({"sent": str(path), "task_id": str(task.task_id)})
    return 0


def _cmd_receive(args: argparse.Namespace) -> int:
    key = _key_from_args(args)
    report = asyncio.run(
        receive(
            args.exchange,
            key,
            ingest=args.ingest,
            manifest_paths=args.manifest,
        )
    )
    _emit(report.as_dict())
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    key = _key_from_args(args)
    _emit(status(args.exchange, key).as_dict())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI. Возвращает код процесса."""
    args = _build_parser().parse_args(argv)
    handlers = {
        "build-task": _cmd_build_task,
        "send": _cmd_send,
        "receive": _cmd_receive,
        "status": _cmd_status,
    }
    try:
        return handlers[str(args.command)](args)
    except BridgeError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI не должен показывать traceback с данными
        print(f"ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def write_signed_payload(path: str | Path, payload: bytes, key: bytes) -> Path:
    """Подписать произвольный payload. Нужен для тестов и симуляции контура Б."""
    target: Path = write_signed(path, payload, key)
    return target


__all__ = [
    "BridgeError",
    "BundleEntry",
    "CORRESPONDENT_DIR",
    "ExchangeStatus",
    "FileCheck",
    "IngestReport",
    "ReceiveReport",
    "SanitizerRejectedError",
    "build_task",
    "collect_norms_from_cards",
    "ingest_bundle",
    "load_card_norms",
    "main",
    "norm_ref_from_text",
    "receive",
    "refs_from_card",
    "send_task",
    "status",
    "write_signed_payload",
]


if __name__ == "__main__":
    raise SystemExit(main())
