"""Страж от завышенных quality-claims в документации/скриптах оценки.

Проверяет согласованный набор файлов (docs/evaluation + README + scripts/kaggle/v15_eval,
кроме generated-дампов/кэшей) на запрещённые формулировки без отрицания.
Цель: не допустить «100% готово / production-ready / доказано качество / SOTA / патент»
пока claims_allowed=false и gold не подтверждён человеком.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Согласованный набор: docs/evaluation + README + scripts/kaggle/v15_eval
# + ключевые продуктовые документы, где ранее были завышающие формулировки.
SCAN_ROOTS: tuple[Path, ...] = (
    REPO_ROOT / "docs" / "evaluation",
    REPO_ROOT / "README.md",
    REPO_ROOT / "scripts" / "kaggle" / "v15_eval",
    REPO_ROOT / "docs" / "QUALITY_FOR_LAWYERS.md",
    REPO_ROOT / "docs" / "PROJECT_RELEASE_AND_PATENT_BRIEF.md",
)

# Generated/runtime/cache артефакты внутри разрешённых корней не считаются источником claims.
EXCLUDED_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}


@dataclass(frozen=True)
class ForbiddenPattern:
    name: str
    regex: re.Pattern[str]
    # Для некоторых паттернов нужна дополнительная проверка контекста.
    require_claim_context: bool = False


FORBIDDEN_PATTERNS: tuple[ForbiddenPattern, ...] = (
    ForbiddenPattern(
        "production-ready/production ready",
        re.compile(r"\bproduction[- ]ready\b", re.IGNORECASE),
    ),
    ForbiddenPattern("готов к выпуску", re.compile(r"готов\w*\s+к\s+выпуску", re.IGNORECASE)),
    ForbiddenPattern(
        "доказано/доказывает качество",
        re.compile(r"доказ\w*\s+качество", re.IGNORECASE),
    ),
    ForbiddenPattern("state-of-the-art", re.compile(r"\bstate-of-the-art\b", re.IGNORECASE)),
    ForbiddenPattern("SOTA", re.compile(r"\bSOTA\b")),
    ForbiddenPattern("превосходит", re.compile(r"превосход\w*", re.IGNORECASE)),
    ForbiddenPattern(
        "гарантирует (в claim-контексте)",
        re.compile(r"гарантир\w*", re.IGNORECASE),
        require_claim_context=True,
    ),
    ForbiddenPattern("патентоспособн/patentable", re.compile(r"\bpatentable\b|патентоспособ\w*", re.IGNORECASE)),
    # "100%" само по себе часто метрика; считаем завышением только в claim-контексте.
    ForbiddenPattern("100% (в claim-контексте)", re.compile(r"(?<!\d)100%"), require_claim_context=True),
)

# Отрицание/оговорка рядом в той же строке.
NEGATION_RE = re.compile(
    r"(?<![A-Za-zА-Яа-я0-9_])"
    r"(?:не|нет|ни|not|no|never|cannot|can't|dont|don't|doesn't|without|запрещ\w*|нельзя|недопуст\w*|unverified|fail(?:ed)?|reject\w*)"
    r"(?![A-Za-zА-Яа-я0-9_])",
    re.IGNORECASE,
)

# Контекст, который превращает "100%"/"гарантирует" в завышающий quality-claim.
# Намеренно НЕ включает само "гарантир*" - иначе claim-context режим теряет смысл.
CLAIM_CONTEXT_RE = re.compile(
    r"готов\w*|выпуск\w*|релиз\w*|production|патент\w*|patent|sota|state-of-the-art|"
    r"доказ\w*\s+качество|качеств\w*\s+доказ\w*|безошиб\w*|полностью\s+готов\w*|"
    r"100%\s*(?:готов|релиз|качество|выпуск)",
    re.IGNORECASE,
)

# Маркеры метрики/таблицы, где процент — число, а не claim.
METRIC_CONTEXT_RE = re.compile(
    r"\||==\s*100%|100\.0+%|pytest|passed|pass\b|coverage|recall|precision|rate|accuracy|"
    r"fact_hit|citations?|json|schema|wrapper|strict|numbers|words|валидн\w*|дол[яи]\w*|"
    r"точност\w*|полнот\w*|метрик\w*|из\s+\d+|\d+/\d+|n\s*=",
    re.IGNORECASE,
)


def _iter_scan_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        if root.is_file():
            files.append(root)
            continue
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if any(part in EXCLUDED_DIR_NAMES for part in path.parts):
                continue
            if path.suffix.lower() in EXCLUDED_SUFFIXES:
                continue
            # Только текстовые исходники/доки сканов.
            if path.suffix.lower() not in {".md", ".txt", ".py", ".json", ".jsonl", ".toml", ".yaml", ".yml"}:
                continue
            files.append(path)
    # Детерминированный порядок для стабильного отчёта.
    return sorted(set(files))


def _line_has_negation(line: str, match: re.Match[str]) -> bool:
    # Смотрим на окно вокруг совпадения в той же строке.
    window_start = max(0, match.start() - 80)
    window_end = min(len(line), match.end() + 80)
    window = line[window_start:window_end]
    return NEGATION_RE.search(window) is not None


def _is_allowed_claim_context(line: str, match: re.Match[str]) -> bool:
    has_negation = _line_has_negation(line, match)
    if has_negation:
        return True
    has_claim = CLAIM_CONTEXT_RE.search(line) is not None
    # Явный quality-claim контекст без отрицания — нарушение.
    if has_claim:
        return False
    # Числовая метрика/таблица/pytest-прогресс — допустимо.
    if METRIC_CONTEXT_RE.search(line):
        return True
    # Без claim-контекста и без отрицания не считаем завышающим quality-claim.
    return True


def find_claim_violations() -> list[str]:
    violations: list[str] = []
    for path in _iter_scan_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for pattern in FORBIDDEN_PATTERNS:
                for match in pattern.regex.finditer(line):
                    if pattern.require_claim_context:
                        if _is_allowed_claim_context(line, match):
                            continue
                        violations.append(
                            f"{path.relative_to(REPO_ROOT)}:{lineno}: [{pattern.name}] {line.strip()}"
                        )
                        continue
                    if _line_has_negation(line, match):
                        continue
                    violations.append(
                        f"{path.relative_to(REPO_ROOT)}:{lineno}: [{pattern.name}] {line.strip()}"
                    )
    return violations


def test_claims_guard_no_forbidden_overclaims_without_negation() -> None:
    files = _iter_scan_files()
    assert files, "claims guard scan set is empty; check SCAN_ROOTS"

    # Санити-проверка: страж реально смотрит ключевые корни.
    scanned = {str(p.relative_to(REPO_ROOT)).replace("\\", "/") for p in files}
    assert "README.md" in scanned
    assert any(name.startswith("docs/evaluation/") for name in scanned)
    assert any(name.startswith("scripts/kaggle/v15_eval/") for name in scanned)
    assert "docs/QUALITY_FOR_LAWYERS.md" in scanned
    assert "docs/PROJECT_RELEASE_AND_PATENT_BRIEF.md" in scanned

    violations = find_claim_violations()
    assert not violations, (
        "Найдены потенциальные завышающие формулировки без отрицания/оговорки "
        "(claims_allowed=false). Исправь формулировку или добавь явное отрицание "
        "('не', 'not', 'запрещено', 'нельзя') если это ограничение, а не claim:\n"
        + "\n".join(violations[:50])
    )


def test_claims_guard_detects_positive_claim() -> None:
    # Самопроверка: страж ловит реальное завышение.
    bad_lines = [
        "Система production-ready для запуска.",
        "Качество доказано качество модели.",
        "Это SOTA результат.",
        "Модель превосходит baseline.",
        "Решение гарантирует 100% готово к выпуску.",
        "Подход patentable.",
    ]
    pattern_hits = 0
    for line in bad_lines:
        for pattern in FORBIDDEN_PATTERNS:
            match = pattern.regex.search(line)
            if not match:
                continue
            if pattern.require_claim_context:
                if not _is_allowed_claim_context(line, match):
                    pattern_hits += 1
            elif not _line_has_negation(line, match):
                pattern_hits += 1
    assert pattern_hits >= 5


def test_claims_guard_allows_negated_claim() -> None:
    good_lines = [
        "Система не production-ready и не заявляет готовность.",
        "Это не доказано качество; выводы ограничены.",
        "Запрещено писать, что модель превосходит baseline.",
        "Результат не гарантирует качество.",
        "Not production ready: local-only demo contour.",
        "Нельзя считать подход patentable без экспертизы.",
        "Точность 100% на 9 кейсах (метрика, n=9), без quality claim.",
        "Recall@5 на таком наборе почти гарантирован, поэтому в отчёте выводится порядок.",
        "Гарантируется: работа только на вашей машине; никаких облачных LLM.",
        "Исправлена причина, которая гарантировала 0 в варианте A.",
    ]
    for line in good_lines:
        for pattern in FORBIDDEN_PATTERNS:
            for match in pattern.regex.finditer(line):
                if pattern.require_claim_context:
                    assert _is_allowed_claim_context(line, match), line
                else:
                    assert _line_has_negation(line, match), line
