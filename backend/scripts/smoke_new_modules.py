r"""Локальный MOCK-смоук новых модулей CourtDraft (без ВМ и без сети).

Проверяет, что новые модули отвечают и связаны между собой:
- health не ERROR по обязательным компонентам;
- создание дела работает;
- карточки конвейера (/api/cards) отвечают;
- практика по судье (/api/practice/judge) отдаёт валидный пустой ответ;
- уголовный маршрут даёт корректный отказ/ответ без 500;
- correspondent_bridge build-task/status работает на временном exchange.

Запуск (из backend):
    .venv\Scripts\python.exe scripts\smoke_new_modules.py
    .venv\Scripts\python.exe scripts\smoke_new_modules.py --json ..\artifacts\smoke\new_modules.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402

from app.config import AppEnv, Settings  # noqa: E402
from app.db.bootstrap import ensure_schema  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.case_service import db  # noqa: E402


def make_settings(workdir: Path) -> Settings:
    """MOCK-настройки с временным SQLite и изолированным хранилищем."""
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        llm_provider="mock",  # type: ignore[arg-type]
        embedding_provider="mock",  # type: ignore[arg-type]
        ollama_enabled=False,
        criminal_enabled=False,
        database_url=f"sqlite+aiosqlite:///{(workdir / 'smoke.db').as_posix()}",
        storage_dir=workdir / "storage",
        documents_dir=workdir / "storage" / "documents",
        demo_dir=REPO / "data" / "demo",
        laws_dir=REPO / "data" / "laws",
        templates_dir=REPO / "data" / "templates",
    )


def _safe_json(value: Any) -> Any:
    """Привести значение к JSON-безопасному виду (без текстов документов)."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [_safe_json(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _safe_json(v) for k, v in value.items()}
    return str(value)


def record(
    report: dict[str, Any],
    name: str,
    passed: bool,
    *,
    status_code: int | None = None,
    detail: str = "",
    data: dict[str, Any] | None = None,
) -> None:
    step: dict[str, Any] = {
        "name": name,
        "passed": passed,
        "status_code": status_code,
        "detail": detail,
    }
    if data:
        step["data"] = _safe_json(data)
    report["steps"].append(step)
    marker = "PASS" if passed else "FAIL"
    code = f" [{status_code}]" if status_code is not None else ""
    print(f"  {marker}{code}  {name}: {detail}")


async def scenario_http(report: dict[str, Any]) -> None:
    """HTTP-сценарии через ASGITransport (без сети)."""
    workdir = Path(tempfile.mkdtemp(prefix="courtdraft-smoke-"))
    settings = make_settings(workdir)
    settings.ensure_dirs()

    connected = await db.connect(settings)
    record(
        report,
        "db_connect",
        connected,
        detail="временная SQLite подключена" if connected else "не удалось подключить БД",
        data={"database_url": settings.database_url},
    )
    if not connected:
        return

    try:
        await ensure_schema()
        app = create_app(settings)
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            await _http_steps(client, report)
    finally:
        await db.disconnect()


async def _http_steps(client: httpx.AsyncClient, report: dict[str, Any]) -> None:
    # 1) Health
    resp = await client.get("/api/health")
    content_type = resp.headers.get("content-type", "")
    body = resp.json() if content_type.startswith("application/json") else {}
    overall = body.get("status")
    components = body.get("components", [])
    required_errors = [
        c.get("name")
        for c in components
        if c.get("required") is True and c.get("state") == "ERROR"
    ]
    health_ok = resp.status_code == 200 and overall in {"OK", "DEGRADED"} and not required_errors
    record(
        report,
        "health",
        health_ok,
        status_code=resp.status_code,
        detail=(
            f"status={overall}, required_error_count={len(required_errors)}"
            if resp.status_code == 200
            else f"неожиданный ответ: {resp.text[:200]}"
        ),
        data={
            "overall": overall,
            "required_error_components": required_errors,
            "component_count": len(components),
        },
    )

    # 2) Create case
    case_payload = {
        "case_number": "2-0001/2026",
        "court_name": "Районный суд (smoke)",
        "case_type": "civil",
        "category": "test",
        "is_synthetic": True,
    }
    resp = await client.post("/api/cases", json=case_payload)
    case_id = None
    if resp.status_code == 201:
        case_id = resp.json().get("id")
    record(
        report,
        "create_case",
        resp.status_code == 201 and bool(case_id),
        status_code=resp.status_code,
        detail=(
            f"case_id={case_id}"
            if resp.status_code == 201
            else f"ошибка создания: {resp.text[:200]}"
        ),
        data={"case_id": case_id},
    )

    # 3) Cards list
    resp = await client.get("/api/cards")
    cards_body = resp.json() if resp.status_code == 200 else None
    cards_ok = resp.status_code == 200 and isinstance(cards_body, list)
    record(
        report,
        "cards_list",
        cards_ok,
        status_code=resp.status_code,
        detail=(
            f"items={len(cards_body)}"
            if isinstance(cards_body, list)
            else f"неожиданный ответ: {resp.text[:200]}"
        ),
        data={"item_count": len(cards_body) if isinstance(cards_body, list) else None},
    )

    # 4) Practice judge (actual params: court required, judge/article optional)
    resp = await client.get(
        "/api/practice/judge",
        params={
            "court": "Арбитражный суд города Москвы",
            "judge": "Иванов И.И.",
            "article": "ст. 333 ГК РФ",
        },
    )
    practice_body = resp.json() if resp.status_code == 200 else {}
    # Ожидаем валидный ответ без 500; пустая статистика допустима.
    practice_ok = (
        resp.status_code == 200
        and isinstance(practice_body, dict)
        and "total" in practice_body
        and "judge_matched" in practice_body
    )
    record(
        report,
        "practice_judge",
        practice_ok,
        status_code=resp.status_code,
        detail=(
            f"total={practice_body.get('total')}, "
            f"judge_matched={practice_body.get('judge_matched')}, "
            f"empty_reason={practice_body.get('empty_reason')}"
            if practice_ok
            else f"невалидный ответ: {resp.text[:200]}"
        ),
        data={
            "total": practice_body.get("total"),
            "judge_matched": practice_body.get("judge_matched"),
            "empty_reason": practice_body.get("empty_reason"),
            "note": "параметр в API называется judge (не judge_key), court обязателен",
        },
    )

    # 5) Criminal route - корректный отказ/ответ без 500.
    # При criminal_enabled=False маршрут возвращает 404 "модуль выключен".
    fake_id = "00000000-0000-0000-0000-000000000001"
    resp = await client.post(f"/api/criminal/cases/{fake_id}/analyze")
    criminal_ok = resp.status_code < 500
    record(
        report,
        "criminal_analyze_refusal",
        criminal_ok,
        status_code=resp.status_code,
        detail=(
            f"корректный отказ (status={resp.status_code}), без 500"
            if criminal_ok
            else f"неожиданная ошибка сервера: {resp.text[:200]}"
        ),
        data={"criminal_enabled": False, "expected": "404/409/4xx refusal"},
    )

def scenario_bridge(report: dict[str, Any], repo_root: Path) -> None:
    """Сценарии correspondent_bridge: build-task + status на временном exchange."""
    workdir = Path(tempfile.mkdtemp(prefix="courtdraft-smoke-bridge-"))
    exchange_dir = workdir / "exchange"
    exchange_dir.mkdir(parents=True, exist_ok=True)
    (exchange_dir / "tasks").mkdir(parents=True, exist_ok=True)
    (exchange_dir / "results").mkdir(parents=True, exist_ok=True)

    # 32 байта = 64 hex символа, как требует bridge.
    key_hex = "11" * 32
    task_path = workdir / "task.json"
    bridge_script = repo_root / "backend" / "scripts" / "correspondent_bridge.py"

    env = os.environ.copy()
    env["CORRESPONDENT_EXCHANGE_KEY"] = key_hex
    # Не даём утечь сетевых/реальных настроек в bridge (он и так локальный).
    env.setdefault("PYTHONIOENCODING", "utf-8")

    def run_bridge(args: list[str], name: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(bridge_script), *args]
        return subprocess.run(  # noqa: S603 - запускаем локальный скрипт репозитория
            cmd,
            cwd=str(repo_root / "backend"),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )

    # build-task
    build = run_bridge(
        [
            "build-task",
            "--norms",
            '["ст. 309 ГК РФ", "ст. 310 ГК РФ"]',
            "--focus",
            "Проверка смоук-сценария моста (тестовые данные).",
            "--out",
            str(task_path),
        ],
        "bridge_build_task",
    )
    build_ok = build.returncode == 0 and task_path.exists()
    build_detail = "task.json создан" if build_ok else f"rc={build.returncode}"
    if not build_ok:
        err = (build.stderr or build.stdout or "").strip()[:300]
        if err:
            build_detail += f"; {err}"
    # Проверяем, что файл подписан/не пустой, но не читаем PII (его нет).
    task_size = task_path.stat().st_size if task_path.exists() else 0
    record(
        report,
        "bridge_build_task",
        build_ok and task_size > 0,
        detail=f"{build_detail}, size={task_size}B",
        data={"task_exists": task_path.exists(), "task_size_bytes": task_size},
    )

    # status (на пустом/свежем exchange)
    status = run_bridge(
        ["status", "--exchange", str(exchange_dir)],
        "bridge_status",
    )
    status_ok = status.returncode == 0
    status_payload: dict[str, Any] | None = None
    if status_ok:
        try:
            status_payload = json.loads(status.stdout)
        except Exception:
            status_payload = None
    has_status = (
        status_payload.get("exchange_dir") is not None
        if isinstance(status_payload, dict)
        else False
    )
    tasks_count = (
        len(status_payload.get("tasks", [])) if isinstance(status_payload, dict) else None
    )
    record(
        report,
        "bridge_status",
        status_ok and isinstance(status_payload, dict),
        detail=(
            f"rc={status.returncode}, has_exchange_dir={has_status}"
            if status_ok
            else f"rc={status.returncode}; {(status.stderr or status.stdout or '').strip()[:300]}"
        ),
        data={
            "returncode": status.returncode,
            "has_json": isinstance(status_payload, dict),
            "tasks_count": tasks_count,
        },
    )


def build_report() -> dict[str, Any]:
    return {
        "smoke": "new_modules",
        "mode": "MOCK",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "steps": [],
        "summary": {},
    }


def finalize_report(report: dict[str, Any]) -> dict[str, Any]:
    steps = report["steps"]
    passed = sum(1 for s in steps if s.get("passed"))
    failed = sum(1 for s in steps if not s.get("passed"))
    report["summary"] = {
        "total": len(steps),
        "passed": passed,
        "failed": failed,
        "result": "PASS" if failed == 0 and steps else "FAIL",
    }
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return report


async def run_smoke(repo_root: Path) -> dict[str, Any]:
    report = build_report()
    print("== CourtDraft smoke: new modules (MOCK) ==")
    print(f"repo: {repo_root}")
    await scenario_http(report)
    scenario_bridge(report, repo_root)
    finalize_report(report)
    summary = report["summary"]
    print(f"== RESULT: {summary['result']} ({summary['passed']}/{summary['total']}) ==")
    return report


def _default_json_path(repo_root: Path) -> Path:
    return repo_root / "artifacts" / "smoke" / "new_modules.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MOCK-смоук новых модулей CourtDraft")
    parser.add_argument(
        "--json",
        dest="json_path",
        default=None,
        help="Путь для JSON-отчёта (по умолчанию artifacts/smoke/new_modules.json)",
    )
    parser.add_argument(
        "--no-json",
        action="store_true",
        help="Не записывать JSON-отчёт",
    )
    args = parser.parse_args(argv)

    report = asyncio.run(run_smoke(REPO))

    if not args.no_json:
        out = Path(args.json_path) if args.json_path else _default_json_path(REPO)
        if not out.is_absolute():
            out = (Path.cwd() / out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"report: {out}")

    return 0 if report["summary"]["result"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
