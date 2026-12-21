"""Пуш Kaggle-ядра ``wemm-09b-ru-criminal-lora`` через внутренний JSON API.

Почему не CLI: пакет ``kaggle`` не установлен в проектных окружениях, а
добавлять зависимость ради одного пуша не нужно. CLI с версии 1.7 отправляет
не multipart, а JSON-RPC ``kernels.KernelsService/SaveKernel`` (см.
``kaggle_api_extended.kernels_push``), поэтому здесь повторён тот же запрос.

Токен берётся из ``~/.kaggle/access_token`` (одна строка) либо
``KAGGLE_KEY``/``KAGGLE_USERNAME``+``KAGGLE_KEY``.

Запуск::

    python scripts/kaggle/wemm_criminal_text/push_kernel.py --dry-run
    python scripts/kaggle/wemm_criminal_text/push_kernel.py --no-run
    python scripts/kaggle/wemm_criminal_text/push_kernel.py
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KERNEL_DIR = Path(__file__).resolve().parent / "kaggle_kernel"
TOKEN_PATH = Path.home() / ".kaggle" / "access_token"
JSON_PATH = Path.home() / ".kaggle" / "kaggle.json"
# Сервисные RPC живут на api.kaggle.com (см. kagglesdk.kaggle_http_client:
# prod-путь = ``{endpoint}/v1/{service}/{request}``).
ENDPOINTS = (
    "https://api.kaggle.com/v1/kernels.KernelsApiService/SaveKernel",
    "https://www.kaggle.com/api/v1/kernels.KernelsApiService/SaveKernel",
)
QUICK_SAVE = "QUICK_SAVE"


def _auth_headers() -> list[dict[str, str]]:
    """Варианты авторизации: bearer-токен и классический basic из kaggle.json."""
    headers: list[dict[str, str]] = []
    if TOKEN_PATH.exists():
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if token:
            headers.append({"Authorization": f"Bearer {token}"})
    if JSON_PATH.exists():
        try:
            creds = json.loads(JSON_PATH.read_text(encoding="utf-8"))
            raw = f"{creds['username']}:{creds['key']}".encode()
            headers.append({"Authorization": "Basic " + base64.b64encode(raw).decode()})
        except (KeyError, ValueError):
            pass
    if not headers:
        raise SystemExit(f"нет токена Kaggle: ожидался {TOKEN_PATH} или {JSON_PATH}")
    return headers


def _build_request(meta: dict[str, object], script_body: str, *, no_run: bool) -> dict[str, object]:
    request: dict[str, object] = {
        "slug": meta["id"],
        "newTitle": meta.get("title"),
        "text": script_body,
        "language": meta.get("language", "python"),
        "kernelType": meta.get("kernel_type", "script"),
        "isPrivate": bool(meta.get("is_private", True)),
        "enableGpu": bool(meta.get("enable_gpu", False)),
        "enableTpu": bool(meta.get("enable_tpu", False)),
        "enableInternet": bool(meta.get("enable_internet", True)),
        "datasetDataSources": meta.get("dataset_sources", []),
        "competitionDataSources": meta.get("competition_sources", []),
        "kernelDataSources": meta.get("kernel_sources", []),
        "modelDataSources": meta.get("model_sources", []),
        "categoryIds": meta.get("keywords", []),
    }
    if meta.get("machine_shape"):
        request["machineShape"] = meta["machine_shape"]
    if no_run:
        request["kernelExecutionType"] = QUICK_SAVE
    return request


def _post(url: str, headers: dict[str, str], payload: dict[str, object], timeout: int) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            **headers,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "kaggle-api/v1.7.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001 - тело ошибки может отсутствовать
            body = ""
        return exc.code, body
    except (urllib.error.URLError, TimeoutError) as exc:
        # Соединение с Kaggle рвётся (WinError 10060); один повтор часто проходит.
        return 0, f"{type(exc).__name__}: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-run", action="store_true", help="сохранить версию без запуска (Quick Save)")
    parser.add_argument("--dry-run", action="store_true", help="только показать, что будет отправлено")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()

    meta_path = KERNEL_DIR / "kernel-metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    code_file = KERNEL_DIR / str(meta["code_file"])
    script_body = code_file.read_text(encoding="utf-8")
    payload = _build_request(meta, script_body, no_run=args.no_run)

    print(f"kernel: {meta['id']}")
    print(f"code: {code_file.name} ({len(script_body)} символов)")
    print(f"режим: {'quick-save' if args.no_run else 'save+run'}")
    if args.dry_run:
        print("dry-run: запрос не отправлен")
        return 0

    last_error = ""
    for headers in _auth_headers():
        for url in ENDPOINTS:
            for attempt in range(1, 4):
                status, body = _post(url, headers, payload, args.timeout)
                if status != 0:
                    break
                print(f"сеть недоступна (попытка {attempt}/3): {body[:120]}")
                time.sleep(5)
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = body
            if status == 200 and not (isinstance(parsed, dict) and parsed.get("error")):
                print(f"push ok: {url}")
                print(json.dumps(parsed, ensure_ascii=False)[:800])
                return 0
            flat = json.dumps(parsed, ensure_ascii=False) if not isinstance(parsed, str) else parsed
            last_error = f"{status} {flat[:400]}"
            print(f"push failed: {url} ({headers['Authorization'][:12]}...) -> {last_error}")
            if status in (401, 403):
                break  # другой способ авторизации может помочь, другой хост — нет

    print("все эндпоинты отказали")
    print(last_error)
    return 1


if __name__ == "__main__":
    sys.exit(main())
