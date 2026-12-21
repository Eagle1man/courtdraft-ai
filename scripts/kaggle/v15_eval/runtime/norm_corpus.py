"""Локальный корпус НПА как документы дела для агентного цикла.

Зачем: описание инструмента `search` обещает поиск и по корпусу НПА,
но окружение eval собиралось только из документов дела. Из-за этого
norm-задачи были недоказуемы: модель называла норму, не имея её текста
в наблюдениях. Здесь норма превращается в обычный документ с doc_id
`law-<КОД>-<статья>`, чтобы её можно было найти через `search` и
прочитать через `webterminal browse`.

Правило п.16 ТЗ: редакция нормы подтверждается только полем `edition`
корпуса. Нет поля — так и пишем в документе, домысливать нельзя.
"""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any

CODE_PREFIX = {"ГК РФ": "GKRF", "ГПК РФ": "GPKRF", "АПК РФ": "APKRF"}
CODE_RE = re.compile(r"(ГК|ГПК|АПК)\s*РФ[^0-9]{0,30}(\d+(?:\.\d+)?)")
# Обратный порядок встречается в текстах документов: «ст. 167 ГПК РФ».
ARTICLE_FIRST_RE = re.compile(r"(?:ст\.?|статья|статьи)\s*(\d+(?:\.\d+)?)\s*(ГК|ГПК|АПК)\s*РФ")
CODE_NAMES = {"ГК": "ГК РФ", "ГПК": "ГПК РФ", "АПК": "АПК РФ"}


def resolve_norms_path(cases_dir: str | Path | None = None) -> Path | None:
    """Ищет norms.jsonl рядом с делами, в репозитории или по env."""
    candidates: list[Path] = []
    env = os.environ.get("COURTDRAFT_NORMS")
    if env:
        candidates.append(Path(env))
    if cases_dir:
        candidates.append(Path(cases_dir).resolve().parent / "norms" / "norms.jsonl")
    candidates.append(Path(__file__).resolve().parent.parent / "pilot" / "norms" / "norms.jsonl")
    for path in candidates:
        if path.exists():
            return path
    return None


@functools.lru_cache(maxsize=4)
def _load(path_str: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
    path = Path(path_str)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            code = str(row.get("code") or "").strip()
            article = str(row.get("article") or "").strip()
            if code and article:
                grouped.setdefault((code, article), []).append(row)
    return grouped


def load_norms(cases_dir: str | Path | None = None) -> dict[tuple[str, str], list[dict[str, Any]]]:
    path = resolve_norms_path(cases_dir)
    return _load(str(path)) if path else {}


def parse_norm_refs(text: str) -> list[tuple[str, str]]:
    """Код и статья, явно названные в тексте. Порядок сохраняется."""
    found: list[tuple[int, str, str]] = []
    for match in CODE_RE.finditer(text or ""):
        found.append((match.start(), CODE_NAMES[match.group(1)], match.group(2)))
    for match in ARTICLE_FIRST_RE.finditer(text or ""):
        found.append((match.start(), CODE_NAMES[match.group(2)], match.group(1)))
    found.sort(key=lambda item: item[0])
    seen: list[tuple[str, str]] = []
    for _, code, article in found:
        key = (code, article)
        if key not in seen:
            seen.append(key)
    return seen


def _pick_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Одна каноническая редакция: самая полная.

    Выбор не должен зависеть от ответа — иначе eval выберет другую запись,
    чем сборщик траекторий, и наблюдения разойдутся.
    """
    return max(rows, key=lambda item: len(str(item.get("text") or "")))


def norm_document(code: str, article: str, row: dict[str, Any]) -> dict[str, Any]:
    title = str(row.get("title") or "").strip()
    part = str(row.get("part") or "").strip()
    edition = str(row.get("edition") or "").strip()
    effective_from = str(row.get("effective_from") or "").strip()
    header = f"{code}, статья {article}."
    if title:
        header += f" «{title}»."
    if part:
        header += f" {part}."
    if edition:
        header += f" Редакция: {edition}."
        if effective_from:
            header += f" Действует с {effective_from}."
    else:
        header += " Редакция: локальным корпусом не подтверждена."
    body = str(row.get("text") or "").strip()
    return {
        "doc_id": f"law-{CODE_PREFIX.get(code, code)}-{article}",
        "filename": f"{CODE_PREFIX.get(code, code)}-{article}.txt",
        "doc_type": "norm",
        "text": header + "\n" + body,
    }


def norm_docs_for_question(
    text: str,
    *,
    cases_dir: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Документы НПА для норм, названных в вопросе. Пусто — если корпуса нет."""
    norms = load_norms(cases_dir)
    if not norms:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for code, article in parse_norm_refs(text):
        rows = norms.get((code, article))
        if not rows:
            continue
        doc = norm_document(code, article, _pick_row(rows))
        out[doc["doc_id"]] = doc
    return out


def norm_quote_supported(
    code: str,
    article: str,
    quote: str,
    *,
    cases_dir: str | Path | None = None,
) -> bool:
    """Есть ли цитата дословно в корпусе (по нормализованному тексту)."""
    rows = load_norms(cases_dir).get((code, article)) or []
    needle = re.sub(r"\s+", " ", quote or "").strip()
    if not needle:
        return False
    return any(needle in re.sub(r"\s+", " ", str(r.get("text") or "")) for r in rows)
