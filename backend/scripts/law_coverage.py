"""Отчёт о покрытии корпуса норм (без сети).

Зачем: verification помечает норму как неподтверждённую, если её нет в
локальном корпусе. Это честное поведение, но оно не помогает, пока
пробел в корпусе не виден явно. Скрипт считает покрытие по парам
«кодекс + статья» и сообщает, каких критичных норм не хватает.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

# Критичные нормы для текущих шаблонов и E2E-сценариев.
# Группировка по отраслям; коды — канонические (как в шаблонах/реестрах).
# При отсутствии нормы в корпусе отчёт покажет пробел (exit code 3), а не
# замаскирует его: это сигнал пополнить корпус, а не повод ослабить проверку.
CRITICAL_NORMS: dict[str, list[str]] = {
    # Гражданский кодекс РФ: неосновательное обогащение, проценты, заём.
    "ГК РФ": ["333", "395", "807", "809", "810"],
    # Гражданский процессуальный кодекс РФ: расходы, форма/приложения иска, решение.
    "ГПК РФ": ["98", "131", "132", "194", "195", "196", "197", "198", "199"],
    # Уголовный кодекс РФ: составы из реестра/типовых сценариев.
    "УК РФ": ["111", "158", "159"],
    # Уголовно-процессуальный кодекс РФ: приговор (norm_basis шаблона).
    "УПК РФ": ["297", "299", "302", "304", "305", "307", "308", "309", "310"],
}


def _normalize_code(code: str) -> str:
    """Нормализовать кодекс для сопоставления (УК/УПК/ГК/ГПК, с/без «РФ»)."""
    cleaned = " ".join(code.strip().upper().replace("Ё", "Е").split())
    if not cleaned:
        return ""
    if cleaned.endswith(" РФ"):
        cleaned = cleaned[:-3].strip()
    # В корпусе/реестрах встречается короткая форма (УК, УПК).
    return cleaned


def _normalize_article(article: str) -> str:
    """Нормализовать номер статьи (пробелы, лишние точки)."""
    return " ".join(str(article).strip().split()).rstrip(".")


def _norm_key(code: str, article: str) -> tuple[str, str]:
    return (_normalize_code(code), _normalize_article(article))


def _default_corpus_path() -> Path:
    # backend/scripts/law_coverage.py -> parents[2] == корень проекта
    root = Path(__file__).resolve().parents[2]
    return root / "artifacts" / "corpus" / "official-unverified" / "rag" / "laws.jsonl"


def load_corpus(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Прочитать JSONL корпуса. Битые строки пропускаются с предупреждением."""
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError as exc:
                msg = f"пропущена битая строка JSONL: {path}:{line_no}: {exc.msg}"
                warnings.append(msg)
                print(f"WARNING: {msg}", file=sys.stderr)
                continue
            if not isinstance(obj, dict):
                msg = f"пропущена строка не-объект: {path}:{line_no}"
                warnings.append(msg)
                print(f"WARNING: {msg}", file=sys.stderr)
                continue
            rows.append(obj)
    return rows, warnings


def build_index(rows: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Индекс по паре (кодекс, статья) -> список записей (редакции/части)."""
    index: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        code = str(row.get("code", ""))
        article = str(row.get("article", ""))
        key = _norm_key(code, article)
        if not key[0] or not key[1]:
            continue
        index[key].append(row)
    return index


def _edition_info(row: dict[str, Any]) -> dict[str, Any]:
    """Метаданные редакции без текста нормы."""
    return {
        "effective_from": row.get("effective_from"),
        "effective_to": row.get("effective_to"),
        "edition": row.get("edition"),
        "source_url": row.get("source_url"),
        "id": row.get("id"),
    }


def norm_status(
    index: dict[tuple[str, str], list[dict[str, Any]]], code: str, article: str
) -> dict[str, Any]:
    """Статус одной нормы: наличие, редакции, число частей, наличие текста."""
    key = _norm_key(code, article)
    matches = index.get(key, [])
    editions: list[dict[str, Any]] = []
    seen_editions: set[tuple[Any, Any, Any]] = set()
    for row in matches:
        marker = (row.get("effective_from"), row.get("effective_to"), row.get("edition"))
        if marker in seen_editions:
            continue
        seen_editions.add(marker)
        editions.append(_edition_info(row))
    has_text = any(bool(str(row.get("text", "")).strip()) for row in matches)
    return {
        "code": code,
        "article": article,
        "present": len(matches) > 0,
        "editions": editions,
        "part_count": len(matches),
        "has_text": has_text,
    }


def corpus_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Сводка по корпусу без текстов норм."""
    by_code: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("code", "")).strip() or "(пусто)"
        article = str(row.get("article", "")).strip()
        entry = by_code.setdefault(code, {"rows": 0, "articles": set()})
        entry["rows"] += 1
        if article:
            entry["articles"].add(article)
    codes_out: dict[str, dict[str, int]] = {}
    for code in sorted(by_code):
        articles = by_code[code]["articles"]
        codes_out[code] = {
            "rows": int(by_code[code]["rows"]),
            "unique_articles": len(articles),
        }
    return {
        "total_rows": len(rows),
        "codes": codes_out,
    }


def build_report(
    rows: list[dict[str, Any]], warnings: list[str], corpus_path: Path
) -> dict[str, Any]:
    """Собрать отчёт о покрытии."""
    index = build_index(rows)
    summary = corpus_summary(rows)

    critical: dict[str, list[dict[str, Any]]] = {}
    gaps: list[dict[str, str]] = []
    covered_count = 0
    critical_total = 0
    for branch, articles in CRITICAL_NORMS.items():
        branch_status: list[dict[str, Any]] = []
        for article in articles:
            status = norm_status(index, branch, article)
            branch_status.append(status)
            critical_total += 1
            if status["present"]:
                covered_count += 1
            else:
                gaps.append({"code": branch, "article": article})
        critical[branch] = branch_status

    return {
        "corpus": str(corpus_path),
        "total_rows": summary["total_rows"],
        "codes": summary["codes"],
        "critical": critical,
        "gaps": gaps,
        "gaps_count": len(gaps),
        "covered_count": covered_count,
        "critical_total": critical_total,
        "warnings": warnings,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Проверка покрытия корпуса норм по критичным статьям (без сети)."
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=_default_corpus_path(),
        help=(
            "Путь к laws.jsonl "
            "(по умолчанию artifacts/corpus/official-unverified/rag/laws.jsonl)."
        ),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Путь для записи JSON-отчёта (без текстов норм).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Печатать отчёт в stdout как JSON.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    corpus_path: Path = args.corpus
    if not corpus_path.exists():
        print(f"ERROR: корпус не найден: {corpus_path}", file=sys.stderr)
        return 2
    if not corpus_path.is_file():
        print(f"ERROR: путь корпуса не является файлом: {corpus_path}", file=sys.stderr)
        return 2

    rows, warnings = load_corpus(corpus_path)
    report = build_report(rows, warnings, corpus_path)

    payload = json.dumps(report, ensure_ascii=False, indent=2)

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(payload + "\n", encoding="utf-8", newline="\n")

    if args.json_output:
        print(payload)
    else:
        # Короткий человекочитаемый вывод.
        print(f"Корпус: {report['corpus']}")
        print(f"Строк в корпусе: {report['total_rows']}")
        for code, info in report["codes"].items():
            print(f"  - {code}: строк={info['rows']}, уникальных статей={info['unique_articles']}")
        print(
            f"Критичные нормы: покрыто {report['covered_count']}/{report['critical_total']}, "
            f"пробелов {report['gaps_count']}"
        )
        if report["gaps"]:
            print("Пробелы:")
            for gap in report["gaps"]:
                print(f"  - {gap['code']} ст. {gap['article']}")
        if warnings:
            print(f"Предупреждения: {len(warnings)}")

    return 3 if report["gaps_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
