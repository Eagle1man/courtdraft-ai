"""Статус и лог Kaggle-ядра без установки kaggle CLI.

Токен — из ~/.kaggle/access_token (единственная строка) или kaggle.json.
Оба запроса идут в публичный web-API: он отдаёт статус сессии и лог.

Запуск: python scripts/kaggle/wemm_criminal_text/kernel_status.py [--log]
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

KERNEL = "orel1986/wemm-09b-ru-criminal-lora"
TOKEN_PATH = Path.home() / ".kaggle" / "access_token"
JSON_PATH = Path.home() / ".kaggle" / "kaggle.json"
BASE = "https://www.kaggle.com/api/v1"


def _auth() -> dict[str, str]:
    if TOKEN_PATH.exists():
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if token:
            return {"Authorization": f"Bearer {token}"}
    if JSON_PATH.exists():
        creds = json.loads(JSON_PATH.read_text(encoding="utf-8"))
        raw = f"{creds['username']}:{creds['key']}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode()}
    raise SystemExit(f"нет токена Kaggle: {TOKEN_PATH} или {JSON_PATH}")


def _get(path: str, attempts: int = 3) -> dict[str, object]:
    last: Exception | None = None
    for _ in range(attempts):
        request = urllib.request.Request(BASE + path, headers=_auth())
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode("utf-8", "ignore"))
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
    raise SystemExit(f"Kaggle API недоступен ({path}): {last}")


def _status() -> dict[str, object]:
    owner, slug = KERNEL.split("/")
    return _get(f"/kernels/status?userName={owner}&kernelSlug={slug}")


def _output() -> dict[str, object]:
    owner, slug = KERNEL.split("/")
    return _get(f"/kernels/output?userName={owner}&kernelSlug={slug}")


def _log_text(payload: dict[str, object]) -> str:
    raw = payload.get("logNullable") or ""
    if not raw:
        return ""
    try:
        entries = json.loads(str(raw))
    except json.JSONDecodeError:
        return str(raw)
    parts: list[str] = []
    for entry in entries:
        if isinstance(entry, dict):
            parts.append(str(entry.get("data", "")))
    return "".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", action="store_true", help="напечатать хвост лога")
    parser.add_argument("--tail", type=int, default=40)
    parser.add_argument("--save-log", default=None, help="сохранить полный лог в файл")
    args = parser.parse_args()

    # Kaggle-лог может содержать символы вне cp1251 (Windows-консоль по умолчанию).
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="replace")

    status = _status()
    print("status:", status.get("status"))
    if status.get("failureMessage"):
        print("failure:", status.get("failureMessage"))

    output: dict[str, object] = {}
    try:
        output = _output()
    except SystemExit as exc:
        # Лог не критичен: статус уже получен.
        print(f"log unavailable: {exc}")
    files = output.get("files") or []
    if files:
        print("files:", [f.get("name") if isinstance(f, dict) else f for f in files])

    text = _log_text(output)
    if args.save_log and text:
        Path(args.save_log).write_text(text, encoding="utf-8", newline="\n")
        print(f"saved log: {args.save_log} ({len(text)} chars)")
    if args.log and text:
        lines = text.splitlines()
        print("--- tail ---")
        for line in lines[-args.tail :]:
            print(line[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
