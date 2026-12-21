"""Якорный диф публикаций: реестр версий норм (раздел 7 спецификации).

Идея: хешируем не файл кодекса, а **фрагмент статьи** от маркера «Статья N» до
следующего маркера. Переиздание кодекса, смена вёрстки и колонтитулов не
порождают версий; изменившаяся статья — порождает. Это и есть ответ на вопрос
«редакция на дату»: реестр подтверждает «не менялась после edition_as_of» либо
«менялась DD.MM.YYYY — сверьте применимость».

Дата вступления в силу разбирается тремя правилами из текста поправки. Если
правило не распознано — версия создаётся с ``effective_unknown``: не догадываться.

Каждый прогон пишется в ``diff_log`` с hash-цепочкой
``run_hash = sha256(prev_run_hash + canonical_record)``. Правка реестра задним
числом рвёт цепочку и ловится ``verify_chain`` при старте контура А.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import db as database
from models import CurrentEdition, NormResult, article_sort_key, code_to_id, id_to_code

# Маркер статьи в начале строки. Ссылки вида «в статье 75» не считаются заголовком,
# иначе оглавление и перекрёстные ссылки ломали бы границы фрагментов.
_ARTICLE_RE = re.compile(r"^Статья\s+(\d+(?:\.\d+)?)(?!\d)", re.IGNORECASE | re.MULTILINE)

_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}

# Публичный синоним: русские месяцы нужны и адаптеру публикаций, и разбору дат.
RU_MONTHS = _MONTHS

_DAYS_NUMERALS: dict[str, int] = {
    "один": 1,
    "одного": 1,
    "два": 2,
    "двух": 2,
    "три": 3,
    "трёх": 3,
    "трех": 3,
    "четыре": 4,
    "четырёх": 4,
    "четырех": 4,
    "пять": 5,
    "пяти": 5,
    "шесть": 6,
    "шести": 6,
    "семь": 7,
    "семи": 7,
    "восемь": 8,
    "восьми": 8,
    "девять": 9,
    "девяти": 9,
    "десять": 10,
    "десяти": 10,
    "одиннадцати": 11,
    "двенадцати": 12,
    "пятнадцати": 15,
    "двадцати": 20,
    "тридцати": 30,
    "сорока": 40,
    "шестидесяти": 60,
    "девяноста": 90,
    "ста": 100,
    "ста восьмидесяти": 180,
}

_RE_DAYS = re.compile(
    r"вступа\w*\s+в\s+силу\s+по\s+истечении\s+([а-яё\d\s-]{1,24}?)\s+"
    r"(?:дн(?:я|ей)|день)\s+(?:после|со)\s+дня\s+(?:его\s+|их\s+)?официального\s+опубликования",
    re.IGNORECASE,
)
_RE_FIXED_DATE = re.compile(
    r"вступа\w*\s+в\s+силу\s+с\s+(\d{1,2})\s+"
    r"(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+"
    r"(\d{4})",
    re.IGNORECASE,
)
_RE_PUBLICATION_DAY = re.compile(
    r"вступа\w*\s+в\s+силу\s+со\s+дня\s+(?:его\s+)?официального\s+опубликования",
    re.IGNORECASE,
)

_MENTIONED_ARTICLE = re.compile(
    r"стать\w*(?:\s+[а-яё]+){0,2}?\s+(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


class EffectiveDate(BaseModel):
    """Результат разбора даты вступления в силу."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    in_force_from: date | None = None
    rule: Literal["days_after_publication", "fixed_date", "publication_day", "unknown"] = "unknown"


class ChangedNorm(BaseModel):
    """Изменившаяся норма: новая редакция в реестре."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ref: str
    article: str
    anchor_hash: str
    previous_anchor_hash: str | None = None
    published_date: date
    in_force_from: date | None = None
    effective_unknown: bool = False


class DiffResult(BaseModel):
    """Итог одного прогона дифа."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    code: str
    changed: list[ChangedNorm] = Field(default_factory=list)
    unchanged: list[str] = Field(default_factory=list)
    revoked: list[str] = Field(default_factory=list)
    pending_check: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    prev_run_hash: str = ""
    run_hash: str = ""


class ChainReport(BaseModel):
    """Состояние hash-цепочки прогонов."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    checked_runs: int
    broken_run_id: str | None = None


def normalize(text: str) -> str:
    """Детерминированная нормализация перед хешированием (раздел 7.2).

    Один и тот же смысл текста → один и тот же хеш: снимаются различия вёрстки
    (CRLF, NBSP, двойные пробелы, разные тире), но не текст.
    """
    result = text.replace("\r\n", "\n").replace("\r", "\n")
    result = result.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2009", " ")
    result = result.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    result = result.replace("\u2010", "-").replace("\u2011", "-")
    result = re.sub(r"[ \t]+", " ", result)
    lines = [line.strip() for line in result.split("\n")]
    result = "\n".join(lines)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def article_fragments(full_text: str) -> Iterator[tuple[str, str]]:
    """Пары «номер статьи, фрагмент» от маркера до следующего маркера."""
    text = normalize(full_text)
    markers = [(match.start(), match.group(1)) for match in _ARTICLE_RE.finditer(text)]
    for index, (position, number) in enumerate(markers):
        end = markers[index + 1][0] if index + 1 < len(markers) else len(text)
        yield number, text[position:end].rstrip()


def collect_fragments(full_text: str) -> dict[str, str]:
    """Канонический фрагмент каждой статьи.

    В реальном кодексе номер встречается и в оглавлении, и в теле. Берём самый
    длинный фрагмент: тело статьи всегда длиннее строки оглавления. Правило
    эвристическое, поэтому оно явно названо и покрыто тестом.
    """
    best: dict[str, str] = {}
    for number, fragment in article_fragments(full_text):
        if number not in best or len(fragment) > len(best[number]):
            best[number] = fragment
    return best


def anchor_hash(fragment: str) -> str:
    """sha256 от нормализованного фрагмента статьи."""
    return hashlib.sha256(normalize(fragment).encode("utf-8")).hexdigest()


def _parse_days(raw: str) -> int | None:
    token = " ".join(raw.split()).lower()
    if token.isdigit():
        days = int(token)
        return days if 0 <= days <= 3650 else None
    return _DAYS_NUMERALS.get(token)


def parse_effective_date(text: str, published_date: date) -> EffectiveDate:
    """Три правила разбора даты вступления в силу (раздел 7.4).

    Порядок важен: «по истечении N дней после дня официального опубликования»
    содержит слова «официального опубликования» и без приоритета была бы
    ошибочно распознана как правило «со дня опубликования».
    """
    flat = normalize(text)

    days_match = _RE_DAYS.search(flat)
    if days_match is not None:
        days = _parse_days(days_match.group(1))
        if days is None:
            return EffectiveDate(rule="unknown")
        return EffectiveDate(
            in_force_from=published_date + timedelta(days=days),
            rule="days_after_publication",
        )

    fixed_match = _RE_FIXED_DATE.search(flat)
    if fixed_match is not None:
        day = int(fixed_match.group(1))
        month = _MONTHS[fixed_match.group(2).lower()]
        year = int(fixed_match.group(3))
        try:
            moment = date(year, month, day)
        except ValueError:
            return EffectiveDate(rule="unknown")
        return EffectiveDate(in_force_from=moment, rule="fixed_date")

    if _RE_PUBLICATION_DAY.search(flat):
        return EffectiveDate(in_force_from=published_date, rule="publication_day")

    return EffectiveDate(rule="unknown")


def make_ref(article: str, code: str) -> str:
    """Собрать реквизит нормы: («75», «УПК») → «ст. 75 УПК»."""
    canonical = id_to_code(code) or code.strip().upper()
    return f"ст. {article} {canonical}"


def extract_mentioned_articles(text: str, *, code: str) -> list[str]:
    """Упомянутые в поправке статьи (раздел 7.6): «дополнить статьёй 199.1».

    Возвращает реквизиты в формате реестра, а не голые номера: дальше их
    сопоставляют с реестром без догадок о кодексе.
    """
    found: set[str] = set()
    for match in _MENTIONED_ARTICLE.finditer(normalize(text)):
        found.add(make_ref(match.group(1), code))
    return sorted(found, key=lambda ref: article_sort_key(ref.split()[1]))


def seed_norm(
    db_path: str | Path,
    *,
    article: str,
    code: str,
    fragment: str,
    published_date: date,
    in_force_from: date | None = None,
    source_url: str = "",
    now: datetime | None = None,
) -> str:
    """Bootstrap реестра (раздел 21): занести известную редакцию вручную.

    Используется и при первичном наполнении, и в тестах. Предыдущая текущая
    редакция переводится в ``superseded``.
    """
    ref = make_ref(article, code)
    code_id = code_to_id(code) or code.strip().upper()
    moment = now or datetime.now(UTC)
    with database.connect(db_path) as connection:
        row = connection.execute("SELECT norm_id FROM norms WHERE ref = ?", (ref,)).fetchone()
        if row is None:
            cursor = connection.execute(
                "INSERT INTO norms (ref, code, status) VALUES (?, ?, 'active')",
                (ref, code_id),
            )
            norm_id = int(cursor.lastrowid or 0)
        else:
            norm_id = int(row["norm_id"])
            connection.execute("UPDATE norms SET status = 'active' WHERE norm_id = ?", (norm_id,))
        connection.execute(
            "UPDATE norm_editions SET status = 'superseded' "
            "WHERE norm_id = ? AND status = 'current'",
            (norm_id,),
        )
        connection.execute(
            "INSERT INTO norm_editions "
            "(norm_id, in_force_from, published_date, anchor_hash, source_url, "
            "captured_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'current')",
            (
                norm_id,
                in_force_from.isoformat() if in_force_from is not None else None,
                published_date.isoformat(),
                anchor_hash(fragment),
                source_url,
                database.to_iso(moment),
            ),
        )
    return ref


def norm_status(db_path: str | Path, ref: str) -> str | None:
    """Текущий статус нормы в реестре либо ``None``, если нормы нет."""
    with database.connect(db_path) as connection:
        row = connection.execute("SELECT status FROM norms WHERE ref = ?", (ref,)).fetchone()
    return str(row["status"]) if row is not None else None


def _previous_run_hash(connection: sqlite3.Connection) -> str:
    row = connection.execute(
        "SELECT run_hash FROM diff_log ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return ""
    return str(row["run_hash"] or "")


def _record_hash(previous: str, record_json: str) -> str:
    return hashlib.sha256((previous + record_json).encode("utf-8")).hexdigest()


def diff_run(
    db_path: str | Path,
    new_full_text: str,
    published_date: date,
    source_url: str,
    run_id: str,
    *,
    code: str,
    amendment_text: str | None = None,
    coverage_floor: float = 0.5,
    now: datetime | None = None,
) -> DiffResult:
    """Сравнить новую публикацию с реестром и записать прогон в hash-цепочку.

    Три исхода (раздел 7.3): изменённая статья получает новую редакцию,
    неизменная — ничего, исчезнувшая — ``norm_revoked``.

    Защита от массовой ложной отмены: если в документе нашлось меньше
    ``coverage_floor`` наблюдаемых статей, отмена не применяется. Иначе
    обрезанная страница обнулила бы реестр.
    """
    started = (now or datetime.now(UTC)).astimezone(UTC)
    finished = (now or started).astimezone(UTC)
    fragments = collect_fragments(new_full_text)
    code_id = code_to_id(code) or code.strip().upper()
    effective = parse_effective_date(amendment_text or new_full_text, published_date)

    errors: list[str] = []
    changed: list[ChangedNorm] = []
    unchanged: list[str] = []
    revoked: list[str] = []
    pending: list[str] = []

    with database.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT n.norm_id, n.ref, n.status AS norm_status, "
            "e.edition_id, e.anchor_hash "
            "FROM norms n "
            "LEFT JOIN norm_editions e ON e.norm_id = n.norm_id AND e.status = 'current' "
            "WHERE n.code = ?",
            (code_id,),
        ).fetchall()
        registry = {str(row["ref"]): row for row in rows}
        monitored = {
            ref
            for ref, row in registry.items()
            if str(row["norm_status"]) in ("active", "pending_check")
        }

        seen: set[str] = set()
        for article in sorted(fragments, key=article_sort_key):
            ref = make_ref(article, code)
            row = registry.get(ref)
            if row is None:
                # Норма не в наблюдаемом списке — фиксируем только наблюдаемые.
                continue
            seen.add(ref)
            fragment_hash = anchor_hash(fragments[article])
            current_hash = row["anchor_hash"]
            norm_id = int(row["norm_id"])

            if current_hash is not None and str(current_hash) == fragment_hash:
                unchanged.append(ref)
                if str(row["norm_status"]) == "pending_check":
                    connection.execute(
                        "UPDATE norms SET status = 'active' WHERE norm_id = ?", (norm_id,)
                    )
                continue

            in_force = effective.in_force_from
            if in_force is not None and in_force < published_date:
                # Дата «до публикации» — почти наверняка ошибка разбора, а не норма.
                errors.append(f"{ref}: дата вступления раньше публикации")
                in_force = None

            connection.execute(
                "UPDATE norm_editions SET status = 'superseded' "
                "WHERE norm_id = ? AND status = 'current'",
                (norm_id,),
            )
            connection.execute(
                "INSERT INTO norm_editions "
                "(norm_id, in_force_from, published_date, anchor_hash, source_url, captured_at, "
                "status) VALUES (?, ?, ?, ?, ?, ?, 'current')",
                (
                    norm_id,
                    in_force.isoformat() if in_force is not None else None,
                    published_date.isoformat(),
                    fragment_hash,
                    source_url,
                    database.to_iso(finished),
                ),
            )
            connection.execute("UPDATE norms SET status = 'active' WHERE norm_id = ?", (norm_id,))
            changed.append(
                ChangedNorm(
                    ref=ref,
                    article=article,
                    anchor_hash=fragment_hash,
                    previous_anchor_hash=(
                        str(current_hash) if current_hash is not None else None
                    ),
                    published_date=published_date,
                    in_force_from=in_force,
                    effective_unknown=in_force is None,
                )
            )

        if monitored:
            coverage = len(seen & monitored) / len(monitored)
            if coverage < coverage_floor:
                errors.append(f"покрытие документа {coverage:.2f} ниже порога {coverage_floor:.2f}")
            else:
                revoked = sorted(monitored - seen, key=lambda ref: article_sort_key(ref.split()[1]))
                for ref in revoked:
                    row = registry[ref]
                    norm_id = int(row["norm_id"])
                    connection.execute(
                        "UPDATE norms SET status = 'norm_revoked' WHERE norm_id = ?", (norm_id,)
                    )
                    connection.execute(
                        "UPDATE norm_editions SET status = 'revoked' "
                        "WHERE norm_id = ? AND status = 'current'",
                        (norm_id,),
                    )

        if amendment_text is not None:
            # Раздел 7.6: упомянутые статьи попадают в проверку без участия адвоката.
            for ref in extract_mentioned_articles(amendment_text, code=code):
                row = registry.get(ref)
                if row is None:
                    continue
                connection.execute(
                    "UPDATE norms SET status = 'pending_check' WHERE norm_id = ?",
                    (int(row["norm_id"]),),
                )
                pending.append(ref)

        record: dict[str, object] = {
            "run_id": run_id,
            "code": code_id,
            "published_date": published_date.isoformat(),
            "source_url": source_url,
            "started_at": database.to_iso(started),
            "finished_at": database.to_iso(finished),
            "changed": [item.ref for item in changed],
            "unchanged": sorted(unchanged),
            "revoked": revoked,
            "pending_check": pending,
            "errors": errors,
            "effective_rules": {
                item.ref: (
                    "unknown"
                    if item.in_force_from is None
                    else effective.rule
                )
                for item in changed
            },
        }
        record_json = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        previous = _previous_run_hash(connection)
        run_hash = _record_hash(previous, record_json)
        connection.execute(
            "INSERT INTO diff_log "
            "(run_id, prev_run_hash, run_hash, started_at, finished_at, changed_norms_json, "
            "errors_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                previous,
                run_hash,
                database.to_iso(started),
                database.to_iso(finished),
                record_json,
                json.dumps(errors, ensure_ascii=False),
            ),
        )
        connection.execute(
            "INSERT INTO events (run_id, ts, kind, detail_json) VALUES (?, ?, 'diff_run', ?)",
            (run_id, database.to_iso(finished), record_json),
        )

    return DiffResult(
        run_id=run_id,
        code=code,
        changed=changed,
        unchanged=sorted(unchanged, key=lambda ref: article_sort_key(ref.split()[1])),
        revoked=revoked,
        pending_check=pending,
        errors=errors,
        prev_run_hash=previous,
        run_hash=run_hash,
    )


def compare_norm(db_path: str | Path, ref: str, edition_as_of: date) -> NormResult:
    """Сверить норму с реестром на дату ``edition_as_of`` (раздел 7.1, 14).

    Это и есть ответ на вопрос «редакция на дату»: реестр знает, когда вступила
    в силу текущая редакция. Если дата вступления неизвестна — не догадываемся,
    возвращаем ``unknown`` с флагом ``effective_unknown``.
    """
    with database.connect(db_path) as connection:
        norm = connection.execute(
            "SELECT norm_id, status FROM norms WHERE ref = ?", (ref,)
        ).fetchone()
        if norm is None:
            return NormResult(
                ref=ref,
                status="no_registry_entry",
                comment="норма отсутствует в реестре — заполнить вручную",
            )
        if str(norm["status"]) == "norm_revoked":
            return NormResult(ref=ref, status="revoked", comment="статья исключена из кодекса")
        edition = connection.execute(
            "SELECT anchor_hash, in_force_from FROM norm_editions "
            "WHERE norm_id = ? AND status = 'current'",
            (int(norm["norm_id"]),),
        ).fetchone()

    if edition is None:
        return NormResult(ref=ref, status="unknown", comment="нет текущей редакции в реестре")

    anchor = str(edition["anchor_hash"])
    raw_in_force = edition["in_force_from"]
    if raw_in_force is None:
        return NormResult(
            ref=ref,
            status="unknown",
            flag="effective_unknown",
            comment="дата вступления не определена, сверьте вручную",
            current_edition=CurrentEdition(in_force_from=None, anchor_hash=anchor),
        )

    in_force = date.fromisoformat(str(raw_in_force))
    current = CurrentEdition(in_force_from=in_force, anchor_hash=anchor)
    if in_force <= edition_as_of:
        return NormResult(
            ref=ref,
            status=f"unchanged_since_{edition_as_of.isoformat()}",
            current_edition=current,
        )
    return NormResult(
        ref=ref,
        status=f"changed_after_{edition_as_of.isoformat()}",
        change_date=in_force,
        current_edition=current,
    )


def verify_chain(db_path: str | Path) -> ChainReport:
    """Проверить hash-цепочку. Разрыв — сигнал тихой порчи реестра (раздел 18)."""
    with database.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT run_id, prev_run_hash, run_hash, changed_norms_json "
            "FROM diff_log ORDER BY rowid"
        ).fetchall()

    previous = ""
    for index, row in enumerate(rows):
        stored_previous = str(row["prev_run_hash"] or "")
        record_json = str(row["changed_norms_json"] or "")
        expected = _record_hash(stored_previous, record_json)
        if stored_previous != previous or expected != str(row["run_hash"]):
            return ChainReport(ok=False, checked_runs=index, broken_run_id=str(row["run_id"]))
        previous = expected
    return ChainReport(ok=True, checked_runs=len(rows), broken_run_id=None)
