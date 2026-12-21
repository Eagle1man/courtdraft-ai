#!/usr/bin/env python3
"""Smoke-проверка Alembic-миграций CourtDraft AI (Phase 1A hardening).

Зачем
-----
Быстро убедиться, что миграционный граф применим на чистой БД: это ловит
сломанные revision-ссылки, забытые таблицы/колонки в миграциях и drift между
ORM и Alembic до того, как проблема попадёт в runtime. Проверка намеренно
изолирована от реальной БД проекта.

Как запускать
-------------
Из корня репозитория (рекомендуется):

    python scripts/migration_smoke.py

Из каталога backend (тоже работает, скрипт сам находит корень по своему пути):

    ..\\..\\venv\\Scripts\\python.exe ..\\scripts\\migration_smoke.py

PowerShell (Windows), явно через venv проекта:

    .\\backend\\.venv\\Scripts\\python.exe .\\scripts\\migration_smoke.py

Опции:

    --keep    не удалять временный каталог/БД (путь будет напечатан) для отладки.

Что проверяет
-------------
1. ``alembic heads`` возвращает ровно один head.
2. ``alembic upgrade head`` проходит на чистой временной SQLite-БД.
3. ``alembic current`` после upgrade указывает на тот же единственный head.
4. ``alembic check`` завершается успешно и не сообщает о новых операциях.
5. ``alembic downgrade base`` проходит (обратимость baseline на чистой БД).
6. Временная БД/каталог удаляются после прогона (кроме режима ``--keep``).

Ограничения
-----------
- Покрывает только SQLite (временный файл в системном tempdir). Postgres не
  проверяется: для него нужен отдельный DSN/изолированная БД и он обязателен
  перед runtime-релизом (см. docs/design/SCHEMA_BASELINE_TEST_PLAN.md).
- Не трогает рабочую БД проекта: DATABASE_URL передаётся только дочерним
  процессам alembic.
- Использует текущий интерпретатор Python (``sys.executable``), поэтому
  запускать нужно из venv, где установлен alembic и зависимости backend.
- Не требует сети и LLM.
- Проверяет применимость миграций, но не семантику данных/backfill.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

EXPECTED_CHECK_MESSAGE = "No new upgrade operations detected"


@dataclass
class CommandResult:
    name: str
    args: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        parts = [self.stdout.rstrip(), self.stderr.rstrip()]
        return "\n".join(part for part in parts if part)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-проверка Alembic-миграций на временной SQLite-БД.",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Не удалять временный каталог/БД после прогона (для отладки).",
    )
    return parser.parse_args(argv)


def run_alembic(
    backend_dir: Path,
    database_url: str,
    *alembic_args: str,
) -> CommandResult:
    """Запускает ``python -m alembic ...`` в каталоге backend."""
    cmd = [sys.executable, "-m", "alembic", *alembic_args]
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    # На Windows консоль/перенаправление могут использовать не UTF-8.
    env.setdefault("PYTHONIOENCODING", "utf-8")

    completed = subprocess.run(
        cmd,
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    name = "alembic " + " ".join(alembic_args)
    return CommandResult(
        name=name,
        args=cmd,
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


def print_result(result: CommandResult) -> None:
    status = "OK" if result.ok else f"FAIL (exit {result.returncode})"
    print(f"[{status}] {result.name}")
    output = result.output.strip()
    if output:
        for line in output.splitlines():
            print(f"  | {line}")


def extract_revision_tokens(text: str) -> list[str]:
    """Достаёт токены ревизий из вывода alembic heads/current.

    Alembic обычно печатает строки вида ``<rev> (head)`` или ``<rev> -> <rev> ...``.
    Берём первый токен каждой непустой строки, похожий на revision id.
    """
    tokens: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Пропускаем служебные строки, если вдруг появятся.
        if line.lower().startswith(("info", "warn", "error")):
            # Но "INFO  [alembic..." не содержит ревизию в начале; просто игнор.
            continue
        first = line.split()[0]
        # revision id в проекте — hex/slug с подчёркиваниями; отсекаем мусор.
        if first and all(ch in "0123456789abcdef_" for ch in first.lower()):
            tokens.append(first)
    return tokens


def ensure_single_head(heads: CommandResult) -> str:
    if not heads.ok:
        raise RuntimeError("Команда `alembic heads` завершилась с ошибкой.")
    tokens = extract_revision_tokens(heads.output)
    unique = list(dict.fromkeys(tokens))
    if len(unique) != 1:
        raise RuntimeError(
            "Ожидался ровно один Alembic head, получено "
            f"{len(unique)}: {unique or ['<пусто>']}"
        )
    return unique[0]


def ensure_current_matches_head(current: CommandResult, head: str) -> None:
    if not current.ok:
        raise RuntimeError("Команда `alembic current` завершилась с ошибкой.")
    tokens = extract_revision_tokens(current.output)
    unique = list(dict.fromkeys(tokens))
    if unique != [head]:
        raise RuntimeError(
            "Текущая ревизия не совпадает с head после upgrade: "
            f"current={unique or ['<пусто>']}, head={head}"
        )


def ensure_check_clean(check: CommandResult) -> None:
    if not check.ok:
        raise RuntimeError("Команда `alembic check` завершилась с ошибкой.")
    output = check.output
    if EXPECTED_CHECK_MESSAGE not in output:
        raise RuntimeError(
            "alembic check не подтвердил отсутствие новых операций. "
            f"Ожидалась строка: {EXPECTED_CHECK_MESSAGE!r}"
        )


def ensure_removed(path: Path) -> None:
    if path.exists():
        raise RuntimeError(f"Временный файл БД не удалён: {path}")


def build_database_url(db_path: Path) -> str:
    # SQLAlchemy/aiosqlite ожидают прямые слэши; на Windows абсолютный путь
    # вида C:/... даёт URL sqlite+aiosqlite:///C:/...
    return f"sqlite+aiosqlite:///{db_path.as_posix()}"


def _configure_console() -> None:
    """Делает вывод читаемым в PowerShell/Windows-консолях с не-UTF8 codepage."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str]) -> int:
    _configure_console()
    args = parse_args(argv)

    script_path = Path(__file__).resolve()
    repo_root = script_path.parents[1]
    backend_dir = repo_root / "backend"

    if not backend_dir.is_dir():
        print(f"Ошибка: не найден каталог backend: {backend_dir}", file=sys.stderr)
        return 1

    alembic_ini = backend_dir / "alembic.ini"
    if not alembic_ini.is_file():
        print(f"Ошибка: не найден alembic.ini: {alembic_ini}", file=sys.stderr)
        return 1

    temp_dir: Path | None = None
    db_path: Path | None = None
    keep = bool(args.keep)
    exit_code = 0

    print("CourtDraft migration smoke")
    print(f"Python: {sys.executable}")
    print(f"Backend: {backend_dir}")

    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="courtdraft-migration-smoke-"))
        db_path = temp_dir / "smoke.db"
        database_url = build_database_url(db_path)
        print(f"Temp DB: {db_path}")
        print(f"DATABASE_URL: {database_url}")
        print()

        # 1) Один head до применения миграций.
        heads = run_alembic(backend_dir, database_url, "heads")
        print_result(heads)
        head = ensure_single_head(heads)
        print(f"  -> head: {head}")
        print()

        # 2) Накат на чистую БД.
        upgrade = run_alembic(backend_dir, database_url, "upgrade", "head")
        print_result(upgrade)
        if not upgrade.ok:
            raise RuntimeError("`alembic upgrade head` завершился с ошибкой.")
        print()

        # 3) Текущая ревизия совпадает с head.
        current = run_alembic(backend_dir, database_url, "current")
        print_result(current)
        ensure_current_matches_head(current, head)
        print(f"  -> current == head ({head})")
        print()

        # 4) Нет drift между ORM и миграциями.
        check = run_alembic(backend_dir, database_url, "check")
        print_result(check)
        ensure_check_clean(check)
        print(f"  -> {EXPECTED_CHECK_MESSAGE}")
        print()

        # 5) Downgrade до base на той же чистой тестовой БД.
        downgrade = run_alembic(backend_dir, database_url, "downgrade", "base")
        print_result(downgrade)
        if not downgrade.ok:
            raise RuntimeError("`alembic downgrade base` завершился с ошибкой.")
        print()

        print("SMOKE OK: миграции применяются, graph/head консистентны, drift не обнаружен.")

    except Exception as exc:  # noqa: BLE001 - CLI должен вернуть код 1, а не traceback шумом
        print()
        print(f"SMOKE FAILED: {exc}", file=sys.stderr)
        exit_code = 1

    finally:
        if temp_dir is not None:
            if keep:
                print()
                print(f"Временные файлы сохранены (--keep): {temp_dir}")
                if db_path is not None:
                    print(f"DB exists: {db_path.exists()}")
            else:
                # SQLAlchemy/aiosqlite может оставить служебные файлы SQLite рядом.
                shutil.rmtree(temp_dir, ignore_errors=False)
                # Явная проверка по требованию: основной файл БД удалён.
                if db_path is not None and db_path.exists():
                    print(
                        f"SMOKE FAILED: временная БД не удалена: {db_path}",
                        file=sys.stderr,
                    )
                    exit_code = 1

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
