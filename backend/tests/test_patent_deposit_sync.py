"""Тесты синхронизации DEPOSIT патентного пакета.

Проверяет механику на временной копии (не зависит от параллельных правок
в репозитории) и отдельно фиксирует формат/количество записей реального
patent_content.py.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "patent" / "sync_deposit.py"
REAL_CONTENT = REPO_ROOT / "scripts" / "patent" / "patent_content.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("sync_deposit", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_text(path: Path, text: str) -> None:
    # Фиксируем \n, чтобы тест не зависел от платформенного перевода строк.
    path.write_bytes(text.encode("utf-8"))


def _write_fake_repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    (root / "backend" / "app").mkdir(parents=True)
    (root / "scripts" / "patent").mkdir(parents=True)

    _write_text(root / "backend" / "app" / "a.py", "print('a')\n")
    _write_text(root / "backend" / "app" / "b.py", "x = 1\nx = 2\n")

    content = """# header
from __future__ import annotations

DEPOSIT = [
    ("backend/app/a.py", "1", "11", "00000000"),
    ("backend/app/b.py", "2", "12", "11111111"),
]

LICENSES = [
    ["X", "Y", "Z"],
]


def _appendix():
    return []
"""
    content_path = root / "scripts" / "patent" / "patent_content.py"
    _write_text(content_path, content)
    return root, content_path


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT_PATH), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd) if cwd is not None else None,
        env=env,
    )


def test_parse_and_format_number_roundtrip() -> None:
    mod = _load_module()
    assert mod.format_number(0) == "0"
    assert mod.format_number(999) == "999"
    assert mod.format_number(2362) == "2 362"
    assert mod.format_number(123931) == "123 931"
    assert mod.parse_number("2 362") == 2362
    assert mod.parse_number("407") == 407


def test_check_detects_mismatch_on_tmp_copy(tmp_path: Path) -> None:
    mod = _load_module()
    root, content_path = _write_fake_repo(tmp_path)

    ok, mismatches, total = mod.check_deposit(root, content_path)
    assert total == 2
    assert ok is False
    paths = {item["path"] for item in mismatches}
    assert "backend/app/a.py" in paths
    assert "backend/app/b.py" in paths

    # После update расхождений быть не должно.
    changed, mismatches_after, total_after = mod.update_deposit(root, content_path)
    assert changed is True
    assert total_after == 2
    assert mismatches_after  # до обновления были расхождения

    ok2, mismatches2, _ = mod.check_deposit(root, content_path)
    assert ok2 is True
    assert mismatches2 == []


def test_update_preserves_rest_of_file(tmp_path: Path) -> None:
    mod = _load_module()
    root, content_path = _write_fake_repo(tmp_path)
    before = content_path.read_text(encoding="utf-8")

    mod.update_deposit(root, content_path)
    after = content_path.read_text(encoding="utf-8")

    # Хвост и шапка файла не должны теряться.
    assert "# header" in after
    assert "from __future__ import annotations" in after
    assert "LICENSES = [" in after
    assert '["X", "Y", "Z"],' in after
    assert "def _appendix():" in after
    # Блок DEPOSIT заменён на актуальные значения (байты/sha считаются по факту).
    a_entry = mod.compute_entry(root, "backend/app/a.py")
    b_entry = mod.compute_entry(root, "backend/app/b.py")
    assert f'("{a_entry[0]}", "{a_entry[1]}", "{a_entry[2]}", "{a_entry[3]}")' in after
    assert f'("{b_entry[0]}", "{b_entry[1]}", "{b_entry[2]}", "{b_entry[3]}")' in after
    # До обновления там были фейковые sha.
    assert '"00000000"' not in after
    assert '"11111111"' not in after
    # Размер изменился только за счёт DEPOSIT.
    assert before != after


def test_update_then_file_change_is_detected(tmp_path: Path) -> None:
    mod = _load_module()
    root, content_path = _write_fake_repo(tmp_path)
    mod.update_deposit(root, content_path)

    # Меняем файл после синхронизации — check должен поймать.
    target = root / "backend" / "app" / "a.py"
    _write_text(target, "print('a')\nprint('changed')\n")

    ok, mismatches, _ = mod.check_deposit(root, content_path)
    assert ok is False
    assert len(mismatches) == 1
    assert mismatches[0]["path"] == "backend/app/a.py"
    assert "строки:" in mismatches[0]["diff"]
    assert "байты:" in mismatches[0]["diff"]
    assert "sha8:" in mismatches[0]["diff"]


def test_cli_check_exit_code_on_tmp_copy(tmp_path: Path) -> None:
    root, content_path = _write_fake_repo(tmp_path)
    common = ["--root", str(root), "--content", str(content_path)]

    proc = _run_cli("--check", *common)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Найдено расхождений" in proc.stdout

    proc_update = _run_cli("--update", *common)
    assert proc_update.returncode == 0, proc_update.stdout + proc_update.stderr
    assert "Следующий шаг: python scripts/patent/build_patent_answers.py" in proc_update.stdout

    proc2 = _run_cli("--check", *common)
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    assert "Расхождений нет" in proc2.stdout


def test_real_repo_deposit_has_23_entries_and_check_runs() -> None:
    """Мягкая проверка реального репозитория.

    Не фиксирует ok/not-ok, потому что параллельные агенты могут менять
    файлы из DEPOSIT во время прогона. Проверяем механику и формат.
    """
    mod = _load_module()
    content = REAL_CONTENT.read_text(encoding="utf-8")
    entries = mod.parse_deposit(content)
    assert len(entries) == 23

    seen = set()
    for path, lines, size, sha8 in entries:
        assert path not in seen, f"дубликат пути в DEPOSIT: {path}"
        seen.add(path)
        assert mod.parse_number(lines) >= 0
        assert mod.parse_number(size) > 0
        assert len(sha8) == 8
        assert all(ch in "0123456789abcdef" for ch in sha8)

    proc = _run_cli("--check", cwd=REPO_ROOT)
    # 0 = всё совпало, 1 = есть расхождения (допустимо при параллельных правках),
    # 2 = ошибка использования/парсинга (не должно быть).
    assert proc.returncode in (0, 1), proc.stdout + proc.stderr
    assert "Записей в DEPOSIT: 23" in proc.stdout
    assert ("Расхождений нет" in proc.stdout) or ("Найдено расхождений" in proc.stdout)
