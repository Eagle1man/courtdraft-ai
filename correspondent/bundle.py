"""Пакет текстов для эмбеддингов контура А (расширение раздела 15).

Зачем отдельный модуль. Манифест отвечает на вопрос «менялась ли редакция и
какая практика найдена», но для RAG нужен **текст**: одна статья — один чанк,
один судебный акт — один чанк. Парсер этот текст уже держит в
``DocCandidate.text``; здесь он превращается в проверяемый пакет, который
контур А ингестирует в Qdrant и отдаёт офлайн-модели.

Границы те же: тексты норм и публичных актов. Материалы дела, ФИО сторон
адвоката и номера его дел сюда не попадают — их нет ни в задании, ни в
источниках.

Дедупликация по ``content_hash`` выполняется до сборки пакета (уровни раздела
12): пакет лишь не допускает повторов ``ref`` и ``doc_ref``, чтобы не терять
связь «карточка манифеста ↔ текст».
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import db as database
from models import (
    JUDGE_KEY_RE,
    DecisionTemplate,
    DocCandidate,
    KnowledgeBundle,
    NormText,
    PracticeText,
    id_to_code,
    norm_article,
    norm_code,
)
from pravo_diff import anchor_hash, collect_fragments, make_ref, normalize

# Тексты пакета, а не скачанные файлы: лимит раздела 13 (50 МБ) относится к
# источнику, здесь ограничение на сам пакет обмена.
BUNDLE_MAX_BYTES = 32 * 1024 * 1024


class BundleError(RuntimeError):
    """Пакет знаний собрать нельзя: не тот документ или некорректный реквизит."""


class BundleTooLarge(BundleError):
    """Тексты пакета превысили лимит обмена."""


def _registry_edition(db_path: str | Path, ref: str) -> tuple[int | None, date | None]:
    """Текущая редакция в реестре: (edition_id, in_force_from) либо (None, None)."""
    with database.connect(db_path) as connection:
        row = connection.execute(
            "SELECT e.edition_id, e.in_force_from "
            "FROM norm_editions e JOIN norms n ON n.norm_id = e.norm_id "
            "WHERE n.ref = ? AND e.status = 'current'",
            (ref,),
        ).fetchone()
    if row is None:
        return None, None
    raw = row["in_force_from"]
    in_force = date.fromisoformat(str(raw)) if raw is not None else None
    return int(row["edition_id"]), in_force


def norms_from_document(
    db_path: str | Path,
    document: DocCandidate,
    refs: Sequence[str],
    *,
    edition_as_of: date | None = None,
) -> list[NormText]:
    """Вырезать запрошенные статьи из разобранной публикации.

    Отсутствующая в документе статья пропускается: это не ошибка разбора, а
    сигнал для ``misses`` на уровне задания.
    """
    if document.kind != "norm":
        raise BundleError(f"ожидался документ нормы, получен {document.kind!r}")

    fragments = collect_fragments(document.text)
    texts: list[NormText] = []

    for ref in refs:
        article = norm_article(ref)
        code_id = norm_code(ref)
        letter = id_to_code(code_id) if code_id is not None else None
        if article is None or letter is None:
            raise BundleError(f"некорректный реквизит нормы: {ref!r}")

        fragment = fragments.get(article)
        if fragment is None:
            continue

        canonical = make_ref(article, letter)
        edition_id, in_force = _registry_edition(db_path, canonical)
        texts.append(
            NormText(
                ref=canonical,
                article=article,
                text=fragment,
                anchor_hash=anchor_hash(fragment),
                source_url=document.url,
                edition_id=edition_id,
                in_force_from=in_force,
                edition_as_of=edition_as_of,
            )
        )

    return texts


def _as_text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _as_articles(value: object) -> tuple[str, ...]:
    items: tuple[str, ...]
    if isinstance(value, str):
        items = (value,)
    elif isinstance(value, (list, tuple)):
        items = tuple(str(item) for item in value)
    else:
        return ()
    return tuple(item.strip() for item in items if item.strip())


def practice_text_from_document(
    document: DocCandidate,
    doc_ref: str,
    *,
    judge_key: str | None = None,
    case_no: str | None = None,
) -> PracticeText | None:
    """Текст акта → чанк практики. Неполные реквизиты — ``None`` (уйдёт в misses)."""
    if document.kind not in {"practice", "plenum", "review"}:
        raise BundleError(f"ожидался документ практики, получен {document.kind!r}")

    requisites = document.requisites
    court = _as_text(requisites.get("court"))
    instance = _as_text(requisites.get("instance"))
    level = _as_text(requisites.get("level"))
    title = _as_text(requisites.get("title"))
    moment = _as_date(requisites.get("date"))
    articles = _as_articles(requisites.get("articles"))
    trust = _as_text(requisites.get("trust")) or document.trust
    region = _as_text(requisites.get("region"))
    effective_key = judge_key or _as_text(requisites.get("judge_key"))
    if effective_key is not None and JUDGE_KEY_RE.match(effective_key) is None:
        raise BundleError("некорректный judge_key в реквизитах акта")
    effective_case_no = case_no or _as_text(requisites.get("case_no")) or _as_text(
        requisites.get("case_ref")
    )

    if title is None:
        title = next((line.strip() for line in document.text.splitlines() if line.strip()), "")

    if (
        court is None
        or instance is None
        or level is None
        or moment is None
        or not articles
        or len(title) < 10
    ):
        return None

    trust_value: Literal["official", "aggregator"]
    if trust == "official":
        trust_value = "official"
    elif trust == "aggregator":
        trust_value = "aggregator"
    else:
        return None

    return PracticeText(
        doc_ref=doc_ref,
        content_hash=hashlib.sha256(normalize(document.text).encode("utf-8")).hexdigest(),
        title=title[:500],
        text=document.text,
        source_url=document.url,
        court=court,
        instance=instance,
        date=moment,
        level=level,
        trust=trust_value,
        articles=articles,
        case_no=effective_case_no,
        region=region,
        judge_key=effective_key,
    )


def build_bundle(
    *,
    package_id: str,
    generated_at: datetime,
    norms: Sequence[NormText] = (),
    practice: Sequence[PracticeText] = (),
    templates: Sequence[DecisionTemplate] = (),
    max_bytes: int = BUNDLE_MAX_BYTES,
) -> KnowledgeBundle:
    """Собрать пакет и проверить его размер до выгрузки."""
    bundle = KnowledgeBundle(
        package_id=package_id,
        generated_at=generated_at,
        norms=list(norms),
        practice=list(practice),
        templates=list(templates),
    )
    total = sum(len(item.text.encode("utf-8")) for item in bundle.norms)
    total += sum(len(item.text.encode("utf-8")) for item in bundle.practice)
    if total > max_bytes:
        raise BundleTooLarge(f"тексты пакета {total} байт больше лимита {max_bytes}")
    return bundle
