"""Проверка синтаксиса PowerShell-скриптов проекта через Parser API."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SEARCH_ROOTS = [REPO_ROOT / "scripts", REPO_ROOT / "installer"]
# Исключаем служебные/вендорные каталоги и stage (копии скриптов установщика).
EXCLUDED_PARTS = {".venv", "venv", ".build-venv", "node_modules", ".git", "stage"}


def _find_powershell() -> str | None:
    for name in ("powershell.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _collect_ps1_files() -> list[Path]:
    files: list[Path] = []
    for root in SEARCH_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.ps1"):
            rel = path.relative_to(REPO_ROOT)
            if any(part in EXCLUDED_PARTS for part in rel.parts):
                continue
            files.append(path)
    return sorted(set(files))


CHECKER_SCRIPT = r"""
param([string]$ListPath)
$paths = Get-Content -LiteralPath $ListPath -Encoding UTF8
$hadError = $false
foreach ($p in $paths) {
  if ([string]::IsNullOrWhiteSpace($p)) { continue }
  $tokens = $null
  $errors = $null
  try {
    $null = [System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$tokens, [ref]$errors)
  } catch {
    $hadError = $true
    $msg = $_.Exception.Message -replace "`r"," " -replace "`n"," "
    Write-Output ("ERROR " + $p + ": " + $msg)
    continue
  }
  if ($errors.Count -gt 0) {
    $hadError = $true
    foreach ($e in $errors) {
      $msg = $e.Message -replace "`r"," " -replace "`n"," "
      Write-Output ("ERROR " + $p + ": " + $msg)
    }
  } else {
    Write-Output ("OK " + $p)
  }
}
if ($hadError) { exit 1 }
exit 0
""".lstrip()


def _write_bom_text(path: Path, content: str) -> None:
    # PowerShell 5.1 читает .ps1 без BOM как ANSI, поэтому проверяющий скрипт пишем с BOM.
    path.write_text(content, encoding="utf-8-sig")


def test_powershell_scripts_syntax(tmp_path: Path) -> None:
    shell = _find_powershell()
    if shell is None:
        pytest.skip("PowerShell (powershell.exe/pwsh) не найден в PATH")

    files = _collect_ps1_files()
    assert files, "Не найдено ни одного .ps1 для проверки в scripts/ и installer/"

    # Список путей — отдельный файл, чтобы не упереться в лимит командной строки.
    list_file = tmp_path / "ps1-files.txt"
    list_file.write_text("\n".join(str(p) for p in files), encoding="utf-8")

    checker = tmp_path / "check_syntax.ps1"
    _write_bom_text(checker, CHECKER_SCRIPT)

    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(checker),
            str(list_file),
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )

    def _decode_output(data: bytes) -> str:
        # PowerShell 5.1 пишет в OEM/консольной кодировке; pwsh обычно в UTF-8.
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        for enc in ("cp866", "cp1251", "mbcs"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    stdout = _decode_output(result.stdout)
    stderr = _decode_output(result.stderr)

    lines = [line for line in stdout.splitlines() if line.strip()]
    ok_lines = [line for line in lines if line.startswith("OK ")]
    error_lines = [line for line in lines if line.startswith("ERROR ")]

    # Количество выводим явно: по заданию нужно убедиться, что проверены все файлы.
    print(f"Проверено .ps1 файлов: {len(files)}")
    print(f"OK: {len(ok_lines)}, ERROR: {len(error_lines)}")
    for line in error_lines:
        print(line)
    if stderr.strip():
        print("STDERR:")
        print(stderr.strip())

    assert len(ok_lines) + len(error_lines) == len(files), (
        "Проверены не все файлы: "
        f"ожидалось {len(files)}, получено OK={len(ok_lines)} ERROR={len(error_lines)}. "
        f"Код возврата: {result.returncode}. Вывод: {stdout[:2000]}"
    )
    assert result.returncode == 0, (
        "Синтаксические ошибки в PowerShell-скриптах:\n" + "\n".join(error_lines)
    )
    assert not error_lines
