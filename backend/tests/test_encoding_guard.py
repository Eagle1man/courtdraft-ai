"""Тест-страж: новая потеря кириллицы не должна проходить незамеченной.

История: несколько раз файлы записывались через PowerShell, и русский текст
превращался в серии вопросительных знаков. Ошибка обнаруживалась только при
чтении, а часть файлов успевала попасть в коммиты.

Правило здесь намеренно узкое, чтобы не шуметь на легитимных примерах:

* U+FFFD (replacement character) — признак порчи в любом месте файла;
* серия из пяти и более '?' подряд — признак потерянного фрагмента.

Исторические повреждения перечислены в baseline-файле и не мешают ловить
новые. Baseline можно только сокращать: если файл починили, запись из него
удаляется отдельным коммитом. Если файл стал хуже baseline — тест падает.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).parent / "data" / "encoding_debt.json"

# Расширения, где встречается русский текст.
SUFFIXES = {".py", ".md", ".json", ".jsonl", ".js", ".html", ".css", ".txt"}

# Производные дампы и каталоги артефактов не являются первичным текстом.
EXCLUDED_PREFIXES = ("artifacts/", "data/cases/", "data/runs/", "exchange/")
EXCLUDED_FILES = {"docs/FULL_SOURCE_CODE.md"}

_QUESTION_RUN = re.compile(r"\?{5,}")
_REPLACEMENT = "\ufffd"


def _tracked_files() -> list[str]:
    """Отслеживаемые git-файлы: проверяем именно то, что попадёт в репозиторий."""
    result = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        pytest.skip("git недоступен: список отслеживаемых файлов не получить")
    return result.stdout.splitlines()


def _should_scan(rel: str) -> bool:
    if Path(rel).suffix not in SUFFIXES:
        return False
    if rel in EXCLUDED_FILES:
        return False
    return not rel.startswith(EXCLUDED_PREFIXES)


def _counts(text: str) -> tuple[int, int]:
    return len(_QUESTION_RUN.findall(text)), text.count(_REPLACEMENT)


def _scan() -> dict[str, dict[str, int]]:
    found: dict[str, dict[str, int]] = {}
    for rel in _tracked_files():
        if not _should_scan(rel):
            continue
        path = ROOT / rel
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            # Не-UTF8 файл — отдельный дефект, но не предмет этого стража.
            continue
        q3, fffd = _counts(text)
        if q3 or fffd:
            found[rel] = {"q3": q3, "fffd": fffd}
    return found


def _baseline() -> dict[str, dict[str, int]]:
    if not BASELINE.is_file():
        return {}
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    return {str(key): dict(value) for key, value in data.get("files", {}).items()}


def test_no_new_cyrillic_corruption() -> None:
    baseline = _baseline()
    current = _scan()
    regressions: list[str] = []
    for rel, counts in sorted(current.items()):
        allowed = baseline.get(rel)
        if allowed is None:
            regressions.append(
                f"{rel}: q3={counts['q3']} fffd={counts['fffd']} (нет в baseline)"
            )
            continue
        if counts["q3"] > allowed.get("q3", 0) or counts["fffd"] > allowed.get("fffd", 0):
            regressions.append(
                f"{rel}: было q3={allowed.get('q3', 0)} fffd={allowed.get('fffd', 0)}, "
                f"стало q3={counts['q3']} fffd={counts['fffd']}"
            )
    assert not regressions, (
        "Появилась или усилилась потеря кириллицы. "
        "Записывайте файлы через Python с encoding='utf-8', newline='\\n'.\n"
        + "\n".join(regressions)
    )


def test_baseline_only_shrinks_or_stays() -> None:
    """Baseline не должен расти: новые повреждения нельзя «легализовать»."""
    baseline = _baseline()
    current = _scan()
    assert len(current) <= len(baseline), (
        f"Файлов с повреждениями стало больше ({len(current)} > {len(baseline)}). "
        "Новые повреждения не добавляются в baseline — их исправляют."
    )
