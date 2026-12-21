"""Общий bootstrap для pytest: единый корень импорта ``app.*``."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Для локальных E2E/mTLS-smoke тестов разрешаем localhost и приватные CA.
# Устанавливаем только дефолты, чтобы явные значения из окружения не затирать.
os.environ.setdefault("ALLOW_HTTP_HOSTS", "localhost,127.0.0.1,::1,testserver")
os.environ.setdefault("ALLOW_LOCALHOST_LLM", "true")
os.environ.setdefault("ALLOW_PRIVATE_CA_ROOT", "true")

# Лицензия в тестах по умолчанию не требуется.
os.environ.setdefault("LICENSE_REQUIRED", "false")

# Тесты импортируют модули из scripts/kaggle/v15_eval/runtime. Если pytest
# оставляет там __pycache__, ломается проверка «runtime совпадает с манифестом»,
# поэтому байткод за весь прогон не пишем.
sys.dont_write_bytecode = True

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_ROOT.parent


def _same_path(entry: str, target: Path) -> bool:
    try:
        return Path(entry).resolve() == target.resolve()
    except OSError:
        return False


def _normalize_import_root() -> None:
    """Оставляет один корень импорта для пакета ``app``.

    Если в ``sys.path`` одновременно есть корень репозитория и ``backend/``,
    пакет ``app`` можно импортировать и как ``app.*``, и как ``backend.app.*``.
    Это регистрирует ORM-модели SQLAlchemy дважды и ломает сборку/тесты.
    """
    backend_str = str(_BACKEND_ROOT)

    # Гарантируем наличие backend-корня (нужно для импорта ``app.*``).
    if not any(p and _same_path(p, _BACKEND_ROOT) for p in sys.path):
        sys.path.insert(0, backend_str)

    # Убираем корень репозитория, чтобы не появился импорт ``backend.app.*``.
    # Элементы "" и "." не трогаем: их семантику использует сам Python/pytest.
    sys.path[:] = [
        entry
        for entry in sys.path
        if entry in ("", ".") or not _same_path(entry, _REPO_ROOT)
    ]


_normalize_import_root()
