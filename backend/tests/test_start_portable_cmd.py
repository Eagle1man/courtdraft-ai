"""Static checks for installer/runtime/start-portable.cmd."""

from __future__ import annotations

import base64
from pathlib import Path


def _cmd_path() -> Path:
    # tests/ -> backend/ -> repo root
    return Path(__file__).resolve().parents[2] / "installer" / "runtime" / "start-portable.cmd"


def _read_bytes() -> bytes:
    return _cmd_path().read_bytes()


def _read_text() -> str:
    return _read_bytes().decode("ascii")


def _decoded_powershell_messages(text: str) -> list[str]:
    """Decode -EncodedCommand payloads (UTF-16LE base64) from the script."""
    messages: list[str] = []
    marker = "-EncodedCommand "
    for line in text.splitlines():
        if marker not in line:
            continue
        payload = line.split(marker, 1)[1].strip()
        messages.append(base64.b64decode(payload).decode("utf-16-le"))
    return messages


def test_start_portable_cmd_has_no_bom_and_is_ascii() -> None:
    data = _read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    data.decode("ascii")


def test_start_portable_cmd_missing_env_message_is_russian_and_safe() -> None:
    text = _read_text()
    assert "Missing .env" not in text

    messages = _decoded_powershell_messages(text)
    assert len(messages) == 1
    message = messages[0]
    assert "Не найден файл .env." in message
    assert 'Сначала запустите "Setup models".' in message

    # Printed via PowerShell so cmd codepage/BOM cannot break Cyrillic.
    assert "powershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand" in text
    assert "chcp" not in text.lower()


def test_start_portable_cmd_keeps_env_gate_and_start_flow() -> None:
    text = _read_text()
    assert 'if not exist "%ROOT%\\.env" (' in text
    assert "pause" in text
    assert "exit /b 2" in text
    assert 'start "" http://127.0.0.1:8080/app' in text
    assert (
        '"%ROOT%\\runtime\\python\\python.exe" -m uvicorn app.main:app '
        "--host 127.0.0.1 --port 8080"
    ) in text
