#!/usr/bin/env python3
"""Перенос локальных исправлений CourtDraft на ВМ (без секретов).

По умолчанию dry-run: только печатает план. Для реального копирования
нужен флаг --apply и env-переменные доступа к ВМ.

Секреты НЕ передаются аргументами и НЕ печатаются. Скрипт читает только
имена env-переменных и факт их наличия.

Ограничение из AGENTS.md: engine.py и draft_agent.py целиком не заливать.
Скрипт отказывается копировать Tier C.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VM_PROJECT = "/home/orlov/courtdraft-profiles"


@dataclass(frozen=True)
class TransferFile:
    local: str  # путь относительно корня репо (POSIX-стиль)
    remote_rel: str  # путь относительно VM project root
    reason: str


# Tier A: безопасно копировать целиком (точечные модули/статика/доки/тесты).
TIER_A: list[TransferFile] = [
    TransferFile("backend/app/drafting/requirements.py", "backend/app/drafting/requirements.py",
                 "876de38 цена иска: подтверждённые требования"),
    TransferFile("backend/app/services/contradiction_detector.py", "backend/app/services/contradiction_detector.py",
                 "b1704c7 восстановление кодировки"),
    TransferFile("backend/scripts/e2e_http.py", "backend/scripts/e2e_http.py",
                 "b1704c7 восстановление кодировки"),
    TransferFile("backend/scripts/rebuild_laws_index.py", "backend/scripts/rebuild_laws_index.py",
                 "b2f0978 переиндексация норм"),
    TransferFile("correspondent/cli.py", "correspondent/cli.py",
                 "8ef7bc9 ротация exchange"),
    TransferFile("correspondent/nightly.py", "correspondent/nightly.py",
                 "8ef7bc9 ротация exchange"),
    # Frontend / gold-site
    TransferFile("frontend/cards.js", "frontend/cards.js", "ea97f65 карточки UI"),
    TransferFile("frontend/pipeline.html", "frontend/pipeline.html", "ea97f65 карточки UI"),
    TransferFile("frontend/pipeline.js", "frontend/pipeline.js", "ea97f65 карточки UI"),
    TransferFile("frontend/practice.js", "frontend/practice.js", "1cb4d35 практика POST"),
    TransferFile("docs/gold-site/app.js", "docs/gold-site/app.js", "5838da8 gold-site эргономика"),
    TransferFile("docs/gold-site/index.html", "docs/gold-site/index.html", "5838da8 gold-site эргономика"),
    TransferFile("docs/gold-site/styles.css", "docs/gold-site/styles.css", "5838da8 gold-site эргономика"),
    # Документация
    TransferFile("docs/VM_E2E_STATUS.md", "docs/VM_E2E_STATUS.md", "статус стенда"),
    TransferFile("docs/API_CONTRACTS.md", "docs/API_CONTRACTS.md", "контракты API"),
    TransferFile("docs/CORRESPONDENT_OPERATIONS.md", "docs/CORRESPONDENT_OPERATIONS.md", "операции correspondent"),
    TransferFile("docs/CRIMINAL_API_MOCK.md", "docs/CRIMINAL_API_MOCK.md", "уголовный API"),
    TransferFile("docs/CRIMINAL_TEMPLATES.md", "docs/CRIMINAL_TEMPLATES.md", "уголовные шаблоны"),
    TransferFile("docs/LAW_INDEX_REBUILD.md", "docs/LAW_INDEX_REBUILD.md", "переиндексация норм"),
    TransferFile("docs/architecture.md", "docs/architecture.md", "карта архитектуры"),
]

# Tier A tests: опционально, копируются с --include-tests.
TIER_A_TESTS: list[TransferFile] = [
    TransferFile("backend/tests/test_claim_total.py", "backend/tests/test_claim_total.py", "876de38"),
    TransferFile("backend/tests/test_requirements.py", "backend/tests/test_requirements.py", "876de38"),
    TransferFile("backend/tests/test_passport_confirm.py", "backend/tests/test_passport_confirm.py", "b4e495d"),
    TransferFile("backend/tests/test_criminal_api_mock.py", "backend/tests/test_criminal_api_mock.py", "47d6065"),
    TransferFile("backend/tests/test_criminal_templates_preflight.py", "backend/tests/test_criminal_templates_preflight.py", "c29fe8e"),
    TransferFile("backend/tests/test_practice_post.py", "backend/tests/test_practice_post.py", "1cb4d35"),
    TransferFile("backend/tests/test_rebuild_laws_index.py", "backend/tests/test_rebuild_laws_index.py", "b2f0978"),
    TransferFile("backend/tests/test_ckb_gap_contract.py", "backend/tests/test_ckb_gap_contract.py", "b1704c7"),
    TransferFile("backend/tests/test_eval_stats.py", "backend/tests/test_eval_stats.py", "b1704c7"),
    TransferFile("backend/tests/test_eval_v15_report.py", "backend/tests/test_eval_v15_report.py", "b1704c7"),
    TransferFile("backend/tests/test_event_identity_integration.py", "backend/tests/test_event_identity_integration.py", "b1704c7"),
    TransferFile("backend/tests/test_fav_approval.py", "backend/tests/test_fav_approval.py", "b1704c7"),
    TransferFile("backend/tests/test_llm_json_schema.py", "backend/tests/test_llm_json_schema.py", "b1704c7"),
    TransferFile("backend/tests/test_norm_chain_verifier.py", "backend/tests/test_norm_chain_verifier.py", "b1704c7"),
    TransferFile("backend/tests/data/encoding_debt.json", "backend/tests/data/encoding_debt.json", "b1704c7"),
    TransferFile("correspondent/tests/test_nightly_retention.py", "correspondent/tests/test_nightly_retention.py", "8ef7bc9"),
    TransferFile("docs/gold-site/tests/gold_ui_smoke.js", "docs/gold-site/tests/gold_ui_smoke.js", "5838da8"),
    TransferFile("frontend/tests/cards_smoke.js", "frontend/tests/cards_smoke.js", "ea97f65"),
    TransferFile("frontend/tests/practice_smoke.js", "frontend/tests/practice_smoke.js", "1cb4d35"),
]

# Tier B: связанный набор, требует проверки импортов на ВМ перед копированием.
TIER_B: list[TransferFile] = [
    TransferFile("backend/app/drafting/claim_draft.py", "backend/app/drafting/claim_draft.py", "b4e495d passport confirm"),
    TransferFile("backend/app/drafting/passport_from_claim.py", "backend/app/drafting/passport_from_claim.py", "b4e495d passport confirm"),
    TransferFile("backend/app/schemas/draft.py", "backend/app/schemas/draft.py", "b4e495d"),
    TransferFile("backend/app/schemas/passport.py", "backend/app/schemas/passport.py", "b4e495d"),
    TransferFile("backend/app/api/routes/passport.py", "backend/app/api/routes/passport.py", "b4e495d"),
    TransferFile("backend/app/api/routes/hitl.py", "backend/app/api/routes/hitl.py", "b4e495d"),
    TransferFile("backend/app/api/routes/drafts.py", "backend/app/api/routes/drafts.py",
                 "b4e495d; РИСК: импортирует app.model_routing/app.answer_contract"),
    TransferFile("backend/app/services/draft_service.py", "backend/app/services/draft_service.py", "b4e495d"),
    TransferFile("backend/app/api/routes/criminal.py", "backend/app/api/routes/criminal.py", "47d6065 PII/404"),
    TransferFile("backend/app/api/routes/practice.py", "backend/app/api/routes/practice.py", "1cb4d35 POST"),
    TransferFile("backend/app/schemas/practice.py", "backend/app/schemas/practice.py", "1cb4d35"),
    TransferFile("backend/app/main.py", "backend/app/main.py",
                 "47d6065/1cb4d35; РИСК: точка сборки, на ВМ могла расходиться"),
]

# Tier C: запрещено копировать целиком.
TIER_C_BLOCKED: list[TransferFile] = [
    TransferFile("backend/app/verification/engine.py", "backend/app/verification/engine.py",
                 "БЛОК: на ВМ своя версия; только точечный патч (см. docs/vm_transfer/876de38-engine-point.patch)"),
    TransferFile("backend/app/agents/draft_agent.py", "backend/app/agents/draft_agent.py",
                 "БЛОК: несовместимая merged-версия на ВМ; только ручной точечный патч"),
]


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def _require_vm_env() -> dict[str, str]:
    host = _env("COURTDRAFT_VM_HOST")
    user = _env("COURTDRAFT_VM_USER")
    missing = [n for n, v in [("COURTDRAFT_VM_HOST", host), ("COURTDRAFT_VM_USER", user)] if not v]
    if missing:
        raise SystemExit(
            "Отсутствуют обязательные env-переменные: " + ", ".join(missing) + ". "
            "Секреты в аргументы не передавать."
        )
    assert host and user
    return {
        "host": host,
        "user": user,
        "port": _env("COURTDRAFT_VM_PORT") or "22",
        "key": _env("COURTDRAFT_VM_KEY") or "",
        "project": _env("COURTDRAFT_VM_PROJECT") or DEFAULT_VM_PROJECT,
    }


def _ssh_base(vm: dict[str, str]) -> list[str]:
    cmd = ["ssh", "-p", vm["port"], "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
    if vm["key"]:
        cmd.extend(["-i", vm["key"]])
    cmd.append(f"{vm['user']}@{vm['host']}")
    return cmd


def _scp_base(vm: dict[str, str]) -> list[str]:
    cmd = ["scp", "-P", vm["port"], "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
    if vm["key"]:
        cmd.extend(["-i", vm["key"]])
    return cmd


def _run(cmd: list[str], *, dry_run: bool) -> int:
    printable = " ".join(shlex.quote(c) for c in cmd)
    print(f"$ {printable}")
    if dry_run:
        return 0
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def _remote(vm: dict[str, str], script: str, *, dry_run: bool) -> int:
    return _run(_ssh_base(vm) + ["bash", "-lc", script], dry_run=dry_run)


def _copy_one(vm: dict[str, str], item: TransferFile, *, dry_run: bool) -> None:
    local = REPO_ROOT / item.local
    if not local.is_file():
        raise SystemExit(f"Локальный файл не найден: {item.local}")
    remote = f"{vm['user']}@{vm['host']}:{vm['project']}/{item.remote_rel}"
    remote_dir = str(Path(item.remote_rel).parent).replace("\\", "/")
    # Создаём каталог на ВМ (безопасно, без секретов).
    mkdir_script = f"mkdir -p {shlex.quote(vm['project'] + '/' + remote_dir)}"
    rc = _remote(vm, mkdir_script, dry_run=dry_run)
    if rc != 0:
        raise SystemExit(f"Не удалось создать каталог на ВМ для {item.remote_rel} (код {rc})")
    rc = _run(_scp_base(vm) + [str(local), remote], dry_run=dry_run)
    if rc != 0:
        raise SystemExit(f"scp не удался для {item.local} (код {rc})")


def _print_plan(items: list[TransferFile], title: str) -> None:
    print(f"\n== {title} ({len(items)} файлов) ==")
    for it in items:
        exists = "OK" if (REPO_ROOT / it.local).is_file() else "НЕТ ЛОКАЛЬНО"
        print(f" - [{exists}] {it.local} -> {it.remote_rel}  # {it.reason}")


def _verification_commands(vm_project: str) -> str:
    # Команды проверки на ВМ. Без секретов/без вывода env.
    py = "../.venv/bin/python"
    return " && ".join(
        [
            f"cd {shlex.quote(vm_project)}",
            "set -a && . ./.env.e2e-civil && set +a",
            "cd backend",
            f"{py} -m py_compile app/main.py app/verification/engine.py app/drafting/requirements.py",
            f"{py} -c \"import app.main; print('import-ok')\"",
            "curl -sS http://127.0.0.1:8086/api/health",
        ]
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Перенос локальных фиксов на ВМ (dry-run по умолчанию)")
    parser.add_argument("--tier", choices=["A", "B"], default="A", help="Какой набор копировать (C запрещён)")
    parser.add_argument("--include-tests", action="store_true", help="Включить тесты Tier A")
    parser.add_argument("--apply", action="store_true", help="Реально копировать (иначе dry-run)")
    parser.add_argument("--skip-checks", action="store_true", help="Не запускать удалённые проверки после копирования")
    args = parser.parse_args(argv)

    dry_run = not args.apply
    print("CourtDraft VM transfer")
    print(f"mode: {'DRY-RUN' if dry_run else 'APPLY'}")
    print(f"repo: {REPO_ROOT}")
    print("secrets: не печатаются (используются только имена COURTDRAFT_VM_*)")

    items: list[TransferFile] = list(TIER_A)
    if args.tier == "A" and args.include_tests:
        items.extend(TIER_A_TESTS)
    if args.tier == "B":
        # Tier B копируем осознанно и отдельно; тесты не тащим автоматически.
        items = list(TIER_B)
        if args.include_tests:
            print("NOTE: --include-tests игнорируется для Tier B (копируйте тесты вручную при необходимости).")

    _print_plan(items, f"Tier {args.tier} к копированию")
    _print_plan(TIER_C_BLOCKED, "Tier C (ЗАПРЕЩЕНО копировать целиком)")

    # Показываем, какие env заданы (без значений).
    env_names = [
        "COURTDRAFT_VM_HOST",
        "COURTDRAFT_VM_USER",
        "COURTDRAFT_VM_PORT",
        "COURTDRAFT_VM_KEY",
        "COURTDRAFT_VM_PROJECT",
    ]
    present = [name for name in env_names if _env(name)]
    missing = [name for name in env_names if not _env(name)]
    print(f"\nEnv присутствуют: {', '.join(present) if present else '(нет)'}")
    print(f"Env отсутствуют: {', '.join(missing) if missing else '(нет)'}")

    if dry_run:
        print("\nDry-run: копирование не выполнялось.")
        print("Для применения: задайте COURTDRAFT_VM_HOST/USER (+KEY при необходимости) и запустите с --apply.")
        print("Перед Tier B проверьте на ВМ: import app.model_routing, app.answer_contract.draft_preflight")
        print("После применения обязательны: py_compile, import app.main, health, сценарная проверка.")
        return 0

    vm = _require_vm_env()
    # Не печатаем host/user/key/project значения — только факт.
    print("\nVM env: заданы (значения скрыты)")

    # Резервная копия на ВМ перед копированием.
    backup_dir = "~/courtdraft-vm-backups/manual-transfer-$(date +%Y%m%d-%H%M%S)"
    backup_script = (
        f"set -euo pipefail; BDIR={backup_dir}; mkdir -p \"$BDIR\"; "
        f"cd {shlex.quote(vm['project'])}; echo \"$BDIR\""
    )
    print("\n== Резервная копия на ВМ ==")
    rc = _remote(vm, backup_script, dry_run=False)
    if rc != 0:
        raise SystemExit(f"Не удалось подготовить каталог бэкапа на ВМ (код {rc})")

    print("\n== Копирование ==")
    for item in items:
        # Бэкапим существующий файл на ВМ (если есть), затем копируем.
        remote_path = f"{vm['project']}/{item.remote_rel}"
        backup_one = (
            f"set -euo pipefail; "
            f"if [ -f {shlex.quote(remote_path)} ]; then "
            f"mkdir -p \"$HOME/courtdraft-vm-backups/latest\" && "
            f"cp -a {shlex.quote(remote_path)} \"$HOME/courtdraft-vm-backups/latest/$(basename {shlex.quote(remote_path)}).bak\"; "
            f"fi"
        )
        rc = _remote(vm, backup_one, dry_run=False)
        if rc != 0:
            raise SystemExit(f"Не удалось сделать бэкап для {item.remote_rel} (код {rc})")
        _copy_one(vm, item, dry_run=False)
        print(f"  OK: {item.local}")

    if args.skip_checks:
        print("\nПроверки пропущены (--skip-checks). ОБЯЗАТЕЛЬНО выполните их вручную.")
        return 0

    print("\n== Проверки на ВМ (обязательные) ==")
    check_script = _verification_commands(vm["project"])
    rc = _remote(vm, check_script, dry_run=False)
    if rc != 0:
        print("\nОШИБКА: проверки не прошли. Не считать перенос завершённым.")
        print("Проверьте логи, при необходимости восстановите файлы из ~/courtdraft-vm-backups/latest/.")
        return rc

    print("\nБазовые проверки пройдены (py_compile/import/health).")
    print("Ещё обязательно: сценарная проверка кейса 2-115/2026 (цена иска 312 500, не 512 500).")
    print("Tier C (engine.py/draft_agent.py) не переносились — только ручной точечный патч.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
