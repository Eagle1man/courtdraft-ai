"""Сборка реестра норм УК/УПК из импортированных статей.

Реестр — не корпус для чтения, а список норм с границами действия,
который проверяет ссылки в проекте судебного акта. Поэтому здесь
действует отдельное правило: без названия статьи и даты вступления в
силу запись в реестр не попадает. Пустая дата в реестре означала бы
«действует всегда», и проверка редакции пропускала бы недействующую
норму — это хуже, чем отсутствие реестра.

Если в выгрузке несколько редакций одной статьи, реестр не собирается:
нужно явно выбрать редакцию. Иначе `LawRegistry` молча оставит
последнюю по порядку файла, и результат будет зависеть от сортировки.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .errors import RegistryError
from .models import NormRecord

#: Кодексы, для которых строится реестр, и имена файлов.
REGISTRY_FILES: dict[str, str] = {"УК": "uk.json", "УПК": "upk.json"}

_CODE_TITLES: dict[str, str] = {
    "УК": "Уголовный кодекс Российской Федерации",
    "УПК": "Уголовно-процессуальный кодекс Российской Федерации",
}


@dataclass(frozen=True, slots=True)
class RegistryBuild:
    """Готовые файлы реестра (имя → JSON-текст)."""

    files: Mapping[str, str]
    articles: Mapping[str, int]
    warnings: tuple[str, ...] = ()


def article_sort_key(article: str) -> tuple[int, ...]:
    """Ключ сортировки статей: «105.1» после «105», а не после «11»."""
    numbers = re.findall(r"\d+", article)
    return tuple(int(number) for number in numbers) or (0,)


def build_registry(
    norms: Iterable[NormRecord],
    *,
    codes: tuple[str, ...] = ("УК", "УПК"),
    edition: str = "",
    generated_at: str = "",
) -> RegistryBuild:
    """Собрать JSON-файлы реестра по нормам.

    ``edition`` — необязательный фильтр: если в выгрузке несколько
    редакций, человек указывает нужную явно.
    """
    selected = [record for record in norms if record.code in codes]
    if edition:
        selected = [record for record in selected if record.edition == edition]
        if not selected:
            raise RegistryError(
                f"в выгрузке нет статей с редакцией {edition!r}; "
                f"доступные редакции: {_editions(norms)}"
            )

    by_code: dict[str, list[NormRecord]] = {}
    for record in selected:
        by_code.setdefault(record.code, []).append(record)

    problems: list[str] = []
    files: dict[str, str] = {}
    counts: dict[str, int] = {}

    for code in codes:
        records = by_code.get(code, [])
        if not records:
            continue
        by_article: dict[str, list[NormRecord]] = {}
        for record in records:
            by_article.setdefault(record.article, []).append(record)

        articles: list[dict[str, object]] = []
        for article in sorted(by_article, key=article_sort_key):
            versions = by_article[article]
            if len(versions) > 1:
                dates = ", ".join(
                    f"{item.effective_from or '—'}…{item.effective_to or '—'}"
                    for item in versions
                )
                problems.append(
                    f"{code} ст. {article}: несколько редакций ({dates}). "
                    "Укажите --registry-edition."
                )
                continue
            record = versions[0]
            if not record.title.strip():
                problems.append(f"{code} ст. {article}: нет названия статьи")
            if record.effective_from is None:
                problems.append(
                    f"{code} ст. {article}: нет даты вступления в силу "
                    "(effective_from). Реестр без даты опасен: норма "
                    "выглядела бы действующей всегда."
                )
            if not record.text.strip():
                problems.append(f"{code} ст. {article}: пустой текст статьи")
            if not record.title.strip() or record.effective_from is None:
                continue
            articles.append(
                {
                    "article": record.article,
                    "title": record.title,
                    "part": record.part,
                    "valid_from": record.effective_from.isoformat(),
                    "valid_to": record.effective_to.isoformat()
                    if record.effective_to
                    else None,
                    "edition": record.edition,
                    "source": record.provenance.source_name,
                    "source_sha256": record.provenance.source_sha256,
                    "locator": record.provenance.locator,
                    "text_sha256": _text_sha(record.text),
                }
            )

        if problems:
            continue

        payload = {
            "code": code,
            "name": _CODE_TITLES.get(code, code),
            "edition": edition,
            "generated_at": generated_at,
            "source_format": "courtdraft-corpus-import/v1",
            "articles": articles,
        }
        files[REGISTRY_FILES[code]] = json.dumps(payload, ensure_ascii=False, indent=2)
        counts[code] = len(articles)

    if problems:
        shown = problems[:20]
        suffix = "" if len(problems) <= 20 else f"\n… ещё {len(problems) - 20}"
        raise RegistryError(
            "реестр норм не собран:\n- " + "\n- ".join(shown) + suffix
        )

    warnings: list[str] = []
    missing = [code for code in codes if code not in counts]
    if missing:
        warnings.append(
            "в выгрузке нет норм для реестра: " + ", ".join(missing)
        )
    return RegistryBuild(files=files, articles=counts, warnings=tuple(warnings))


def _editions(norms: Iterable[NormRecord]) -> str:
    values = sorted({record.edition for record in norms if record.edition})
    return ", ".join(values) or "не указаны"


def _text_sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()
