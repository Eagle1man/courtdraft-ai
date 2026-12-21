"""Статические тесты-стражи правил проекта (быстрые, без тяжёлых зависимостей).

Цель: поймать регрессии правил из AGENTS.md, которые легко нарушить случайно
(BOM в PowerShell-скриптах, забытый TODO/NotImplementedError/FakeLLM в
продуктовом коде, сломанная конфигурация pytest, повреждённый реестр редакций).

Тесты читают только файлы репозитория и не требуют БД/моделей/сети.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

# backend/tests/test_project_guardrails.py -> parents[2] == корень репозитория
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"

# Каталоги, которые никогда не являются исходниками проекта (сгенерированные/внешние).
_EXCLUDED_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    ".build-venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}


def _is_excluded(path: Path) -> bool:
    return any(part in _EXCLUDED_DIR_NAMES for part in path.parts)


def _iter_ps1_files() -> list[Path]:
    """Все .ps1 проекта из scripts/ и installer/ (кроме venv/node_modules/.git)."""
    files: list[Path] = []
    for dirname in ("scripts", "installer"):
        base = REPO_ROOT / dirname
        if not base.exists():
            continue
        for path in base.rglob("*.ps1"):
            if not _is_excluded(path):
                files.append(path)
    return sorted(files)


def _read_text_utf8(path: Path) -> str:
    # utf-8-sig снимает BOM, если он есть — удобно для текстовых проверок.
    return path.read_text(encoding="utf-8-sig")


def test_powershell_scripts_have_utf8_bom() -> None:
    """AGENTS.md: все .ps1 сохраняются в UTF-8 с BOM (PowerShell 5.1 читает без BOM как ANSI)."""
    ps1_files = _iter_ps1_files()
    assert ps1_files, "Не найдено ни одного .ps1 в scripts/ или installer/ — проверка бессмысленна"

    missing_bom: list[str] = []
    for path in ps1_files:
        head = path.read_bytes()[:3]
        if head != b"\xef\xbb\xbf":
            missing_bom.append(str(path.relative_to(REPO_ROOT)))

    assert not missing_bom, (
        "Найдены .ps1 без UTF-8 BOM (EF BB BF). "
        "PowerShell 5.1 прочитает их как ANSI, что ломает кириллицу/парсинг. "
        "Файлы: " + ", ".join(missing_bom)
    )


def test_powershell_scripts_do_not_assign_readonly_pid() -> None:
    """AGENTS.md: $pid — встроенная read-only переменная PowerShell, присваивание падает."""
    ps1_files = _iter_ps1_files()
    assert ps1_files, "Не найдено ни одного .ps1 в scripts/ или installer/ — проверка бессмысленна"

    # Ловим присваивание вида $pid = ... (без буквы/цифры/_ перед pid, чтобы не ловить $pidFile).
    assignment = re.compile(r"(?i)(?<![\w-])\$pid\s*=")
    violations: list[str] = []
    for path in ps1_files:
        text = _read_text_utf8(path)
        for lineno, line in enumerate(text.splitlines(), start=1):
            if assignment.search(line):
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}:{lineno}: {line.strip()}")

    assert not violations, (
        "Найдены присваивания $pid (read-only в PowerShell). Используйте $processId. "
        "Нарушения:\n" + "\n".join(violations)
    )


def _iter_product_python_files() -> list[Path]:
    """Продуктовый Python-код backend/app (без тестов/миграций/venv)."""
    app_root = BACKEND_ROOT / "app"
    assert app_root.exists(), f"Не найден каталог продуктового кода: {app_root}"
    return sorted(path for path in app_root.rglob("*.py") if not _is_excluded(path))


def test_product_code_has_no_todo_fixme_or_not_implemented() -> None:
    """AGENTS.md: не оставлять TODO/FIXME/NotImplementedError в продуктовом коде."""
    forbidden = {
        "TODO": re.compile(r"\bTODO\b"),
        "FIXME": re.compile(r"\bFIXME\b"),
        "NotImplementedError": re.compile(r"\bNotImplementedError\b"),
    }
    violations: list[str] = []
    for path in _iter_product_python_files():
        text = _read_text_utf8(path)
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pattern in forbidden.items():
                if pattern.search(line):
                    rel = path.relative_to(REPO_ROOT)
                    violations.append(f"{rel}:{lineno}: [{label}] {line.strip()}")
                    break

    assert not violations, (
        "В backend/app найден запрещённый маркер (TODO/FIXME/NotImplementedError). "
        "По AGENTS.md незавершённый код не оставляют: либо работает, либо его нет.\n"
        + "\n".join(violations)
    )


def test_no_fakellm_in_passport_product_code() -> None:
    """FakeLLM допустим только в тестах/моках, не в продуктовых passport-модулях."""
    targets = [
        BACKEND_ROOT / "app" / "passport_ai",
        BACKEND_ROOT / "app" / "api" / "routes" / "passport.py",
    ]
    missing_targets: list[str] = []
    files_to_scan: list[Path] = []
    for target in targets:
        if not target.exists():
            missing_targets.append(str(target.relative_to(REPO_ROOT)))
            continue
        if target.is_dir():
            files_to_scan.extend(sorted(p for p in target.rglob("*.py") if not _is_excluded(p)))
        else:
            files_to_scan.append(target)

    # Если целевые пути отсутствуют, это само по себе подозрительно — лучше явный сигнал.
    assert not missing_targets, (
        "Ожидаемые продуктовые пути для проверки FakeLLM не найдены: " + ", ".join(missing_targets)
    )

    pattern = re.compile(r"\bFakeLLM\b")
    violations: list[str] = []
    for path in files_to_scan:
        text = _read_text_utf8(path)
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}:{lineno}: {line.strip()}")

    assert not violations, (
        "FakeLLM найден в продуктовом passport-коде (допустим только в тестах/мок-инфраструктуре):\n"
        + "\n".join(violations)
    )


def test_pyproject_pytest_config_is_strict_and_has_markers() -> None:
    """Базовая конфигурация pytest не должна отключать проверки и должна объявлять маркеры."""
    pyproject = BACKEND_ROOT / "pyproject.toml"
    assert pyproject.exists(), f"Не найден {pyproject}"
    content = _read_text_utf8(pyproject)

    # Проверяем ключевые опции как подстроки/паттерны, не привязываясь к форматированию TOML.
    assert re.search(r'(?m)^\s*asyncio_mode\s*=\s*"auto"\s*$', content), (
        "pyproject.toml: ожидается asyncio_mode = \"auto\" в [tool.pytest.ini_options]"
    )

    addopts_match = re.search(r'(?m)^\s*addopts\s*=\s*"([^"]*)"', content)
    assert addopts_match, "pyproject.toml: не найден addopts в [tool.pytest.ini_options]"
    addopts = addopts_match.group(1)
    assert "--strict-markers" in addopts, f"addopts должен содержать --strict-markers, сейчас: {addopts!r}"

    # Защита от случайного отключения проверок.
    lowered = addopts.lower()
    forbidden_addopts = ["--runxfail", "--no-strict", "--continue-on-collection-errors"]
    found_forbidden = [opt for opt in forbidden_addopts if opt in lowered]
    assert not found_forbidden, (
        "addopts содержит опции, ослабляющие проверку тестов: "
        + ", ".join(found_forbidden)
        + f" (addopts={addopts!r})"
    )

    for marker in ("integration", "e2e", "mock"):
        assert re.search(rf'(?m)^\s*"{re.escape(marker)}\s*:', content), (
            f"pyproject.toml: не объявлен маркер pytest '{marker}'"
        )


def test_law_editions_registry_is_valid_and_non_empty() -> None:
    """Реестр редакций норм — обязательный локальный артефакт; он должен быть валидным."""
    registry_path = BACKEND_ROOT / "data" / "law_editions" / "registry.json"
    assert registry_path.exists(), (
        f"Не найден реестр редакций норм: {registry_path}. "
        "Он нужен для проверки effective_from/effective_to (п.16 ТЗ)."
    )

    raw = registry_path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        pytest.fail(f"registry.json не является валидным JSON: {exc}")

    assert isinstance(data, dict), "registry.json должен содержать JSON-объект на верхнем уровне"
    assert data.get("schema_version") == 1, (
        f"registry.json: ожидается schema_version == 1, получено: {data.get('schema_version')!r}"
    )

    entries = data.get("entries")
    assert isinstance(entries, list), "registry.json: поле entries должно быть списком"
    assert len(entries) >= 1, "registry.json: entries не должен быть пустым"

    bad_entries: list[str] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            bad_entries.append(f"[{index}] запись не объект")
            continue
        source = entry.get("source")
        if not isinstance(source, dict):
            bad_entries.append(f"[{index}] отсутствует объект source")
            continue
        url_or_id = source.get("url_or_id")
        if not isinstance(url_or_id, str) or not url_or_id.strip():
            bad_entries.append(f"[{index}] source.url_or_id отсутствует/пустой")
        # Не останавливаемся на первой ошибке, но ограничиваем объём отчёта.
        if len(bad_entries) >= 20:
            bad_entries.append("... (обрезано, есть и другие ошибки)")
            break

    assert not bad_entries, (
        "registry.json: записи реестра должны иметь source.url_or_id (подтверждённый источник). "
        "Проблемы:\n" + "\n".join(bad_entries)
    )
