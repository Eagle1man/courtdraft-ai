"""CLI и runner протокола обмена «Корреспондент» v1 (контур Б, онлайн).

Офлайн-программа (контур А) готовит задание и кладёт его в папку обмена; этот
модуль — вход контура Б: забрать задание, проверить подпись и срок, провести
обработку, опубликовать результат и оставить квитанцию.

Сеть здесь не используется вовсе. ``run-once`` принимает обработчик как
функцию (``TaskHandler``); по умолчанию стоит заглушка, которая не выдумывает
практику, а честно пишет ``misses``. Реальные адаптеры подключаются снаружи,
чтобы CLI оставался запускаемым на машине без источников.

Папка обмена::

    <exchange>/
      tasks/<task_id>.json(+.sig)          задания контура А
      results/<task_id>.result.json(+.sig) манифесты контура Б
      results/<task_id>.knowledge.json     пакеты текстов (если есть)
      receipts/<task_id>.json              квитанции состояний

Квитанция — служебная запись внутри шифрованной папки, поэтому не подписана.
Пакеты задания, манифеста и пакета знаний подписаны HMAC-SHA256.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

import exchange
from exchange import ENV_KEY, ExchangeError, key_from_env
from manifest import build_manifest, make_stats
from models import (
    PROTOCOL_VERSION,
    KnowledgeBundle,
    Manifest,
    Miss,
    Receipt,
    ResultItem,
    Stats,
    TaskV2,
)

# Состояния, из которых задание ещё можно взять в работу. ``running`` сюда не
# входит: его мог взять другой процесс, и повторный запуск сделал бы дубль.
OPEN_RECEIPT_STATES = frozenset({"accepted"})
# Состояния, после которых задание не переобрабатывается.
TERMINAL_RECEIPT_STATES = frozenset({"done", "failed", "expired"})

MANIFEST_NAME_SUFFIX = ".result.json"
BUNDLE_NAME_SUFFIX = ".knowledge.json"


class CliError(RuntimeError):
    """Ошибка протокола обмена, которую нужно показать оператору."""


class TaskHandler(Protocol):
    """Обработчик одного задания. Сеть и адаптеры — внутри реализации."""

    def __call__(self, task: TaskV2, /) -> ResultItem: ...


def stub_handler(task: TaskV2) -> ResultItem:
    """Заглушка без сети: не придумывает практику, а фиксирует пропуск.

    Такой результат — корректный: манифест сообщает контуру А, что сбор не
    выполнялся, и адвокат видит ``misses``, а не пустую уверенность.
    """
    return ResultItem(
        task_id=task.task_id,
        misses=[
            Miss(
                what="сбор редакций норм и судебной практики",
                reason="обработчик контура Б не подключён: источники не вызывались",
                suggestion="подключить обработчик и повторить прогон",
            )
        ],
        judge_key=task.judge.judge_key if task.judge is not None else None,
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _write_text(path: Path, text: str) -> None:
    """Атомарная запись UTF-8: половина JSON не должна попасть в --out."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{secrets.token_hex(4)}")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _read_task_json(path: Path) -> TaskV2:
    if not path.is_file():
        raise CliError(f"файл задания не найден: {path}")
    return TaskV2.model_validate_json(path.read_bytes())


def _read_manifest_json(path: Path, key: bytes) -> Manifest:
    if not path.is_file():
        raise CliError(f"файл манифеста не найден: {path}")
    if path.with_name(path.name + exchange.SIGNATURE_SUFFIX).is_file():
        return exchange.read_manifest(path, key)
    return Manifest.model_validate_json(path.read_bytes())


def _read_bundle_json(path: Path, key: bytes) -> KnowledgeBundle:
    if not path.is_file():
        raise CliError(f"файл пакета знаний не найден: {path}")
    if path.with_name(path.name + exchange.SIGNATURE_SUFFIX).is_file():
        return exchange.read_bundle(path, key)
    return KnowledgeBundle.model_validate_json(path.read_bytes())


def _load_verified_task(folder: Path, task_path: Path, key: bytes) -> TaskV2:
    """Найти подписанный оригинал задания по пути ``--task``.

    ``receive-task --out`` пишет копию без подписи, поэтому путь не обязан быть
    подписанным файлом. Но публикуется только оригинал из ``tasks/``: копия
    сверяется с ним, и расхождение — отказ.
    """
    candidate = _read_task_json(task_path)
    signature = task_path.with_name(task_path.name + exchange.SIGNATURE_SUFFIX)
    if signature.is_file():
        return exchange.read_task(task_path, key)

    original = folder / exchange.TASKS_DIR / f"{candidate.task_id}.json"
    if not original.is_file():
        raise CliError(f"подписанный оригинал задания не найден: {original}")
    verified = exchange.read_task(original, key)
    if verified != candidate:
        raise CliError("содержимое --task расходится с подписанным оригиналом задания")
    return verified


def _expire_stale(folder: Path, key: bytes, moment: datetime) -> list[str]:
    """Пометить просроченные задания и вернуть их task_id.

    Просроченное задание не исполняется никогда. Терминальные квитанции не
    перезаписываются: ``done`` важнее срока.
    """
    expired: list[str] = []
    for path in exchange.list_tasks(folder):
        task = exchange.read_task(path, key)
        if task.expires_at > moment:
            continue
        receipt = exchange.read_receipt(folder, task.task_id)
        if receipt is not None and receipt.state in TERMINAL_RECEIPT_STATES:
            continue
        exchange.write_receipt(
            folder,
            Receipt(task_id=task.task_id, state="expired", ts=moment),
        )
        expired.append(task.task_id)
    return expired


def _package_id(task: TaskV2) -> str:
    """Номер пакета результата: пакет задания либо суррогатный по task_id."""
    return task.package_id or f"pkg_task_{task.task_id}"


def _manifest_name(task: TaskV2) -> str:
    return f"{task.task_id}{MANIFEST_NAME_SUFFIX}"


def _bundle_name(task: TaskV2) -> str:
    return f"{task.task_id}{BUNDLE_NAME_SUFFIX}"


def _result_stats(result: ResultItem) -> Stats:
    """Счётчики из результата: без догадок о том, что не измеряли."""
    return make_stats(
        fetched=len(result.norms) + len(result.practice),
        new=len(result.practice),
        duplicates=0,
        rejected=len(result.misses),
    )


def _error_text(error: Exception) -> str:
    """Короткая причина отказа. Обработчик не должен класть сюда текст дела."""
    return f"{type(error).__name__}: {error}"[:1000]


def send_task(folder: Path, task_path: Path, key: bytes) -> dict[str, object]:
    """Подписать задание и положить в ``tasks/`` (контур А → контур Б)."""
    task = _read_task_json(task_path)
    target = exchange.write_task(folder, task, key)
    return {
        "protocol": PROTOCOL_VERSION,
        "status": "sent",
        "task_id": task.task_id,
        "path": str(target),
    }


def receive_task(
    folder: Path,
    key: bytes,
    out: Path,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Забрать следующее необработанное задание и отметить квитанцию ``accepted``."""
    moment = now or _utc_now()
    expired = _expire_stale(folder, key, moment)

    for path in exchange.list_tasks(folder):
        task = exchange.read_task(path, key)
        if task.expires_at <= moment:
            continue
        if exchange.read_receipt(folder, task.task_id) is not None:
            continue
        _write_text(out, exchange.canonical_json(task))
        exchange.write_receipt(
            folder,
            Receipt(task_id=task.task_id, state="accepted", ts=moment),
        )
        return {
            "protocol": PROTOCOL_VERSION,
            "status": "received",
            "task_id": task.task_id,
            "out": str(out),
            "expired": expired,
        }

    return {
        "protocol": PROTOCOL_VERSION,
        "status": "empty",
        "expired": expired,
    }


def _publish(
    folder: Path,
    task: TaskV2,
    manifest: Manifest,
    bundle: KnowledgeBundle | None,
    key: bytes,
    *,
    now: datetime,
) -> str:
    """Опубликовать результат идемпотентно. Возвращает ``done`` или ``already_done``."""
    receipt = exchange.read_receipt(folder, task.task_id)
    if receipt is not None:
        if receipt.state == "done":
            return "already_done"
        if receipt.state in {"failed", "expired"}:
            raise CliError(
                f"задание {task.task_id} в терминальном состоянии {receipt.state}: "
                "публикация запрещена"
            )

    target_manifest = manifest
    if bundle is not None:
        # Манифест ссылается на пакет знаний; ссылка должна появиться вместе с файлом.
        name = manifest.content_ref or _bundle_name(task)
        if manifest.content_ref is None:
            payload = manifest.model_dump(mode="json")
            payload["content_ref"] = name
            target_manifest = Manifest.model_validate(payload)
        exchange.write_bundle(folder, bundle, key, name=name)

    # Сначала пакеты, затем квитанция: квитанция done не должна опережать файлы.
    exchange.write_manifest(folder, target_manifest, key, name=_manifest_name(task))
    exchange.write_receipt(folder, Receipt(task_id=task.task_id, state="done", ts=now))
    return "done"


def collect_claimable(
    folder: Path,
    key: bytes,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> tuple[list[TaskV2], list[str]]:
    """Выбрать задания, которые можно взять в работу прямо сейчас.

    Просроченные помечаются квитанцией ``expired``. Терминальные и ``running``
    пропускаются, порядок — как у ``exchange.list_tasks()``.
    """
    if limit <= 0:
        raise CliError("limit должен быть положительным")
    moment = now or _utc_now()
    expired = _expire_stale(folder, key, moment)
    claimed: list[TaskV2] = []
    for path in exchange.list_tasks(folder):
        if len(claimed) >= limit:
            break
        task = exchange.read_task(path, key)
        if task.expires_at <= moment:
            continue
        receipt = exchange.read_receipt(folder, task.task_id)
        if receipt is not None and receipt.state not in OPEN_RECEIPT_STATES:
            continue
        claimed.append(task)
    return claimed, expired


def publish_result(
    folder: Path,
    task_path: Path,
    manifest_path: Path,
    key: bytes,
    *,
    bundle_path: Path | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Подписать манифест (и пакет знаний) и поставить квитанцию ``done``."""
    moment = now or _utc_now()
    task = _load_verified_task(folder, task_path, key)

    receipt = exchange.read_receipt(folder, task.task_id)
    if receipt is not None and receipt.state == "done":
        return {
            "protocol": PROTOCOL_VERSION,
            "status": "already_done",
            "task_id": task.task_id,
        }

    if task.expires_at <= moment:
        exchange.write_receipt(
            folder,
            Receipt(task_id=task.task_id, state="expired", ts=moment),
        )
        raise CliError(f"срок задания {task.task_id} истёк: публикация результата запрещена")

    manifest = _read_manifest_json(manifest_path, key)
    if not any(item.task_id == task.task_id for item in manifest.results):
        raise CliError(f"в манифесте нет результата по заданию {task.task_id}")

    bundle = None
    if bundle_path is not None:
        bundle = _read_bundle_json(bundle_path, key)
        if bundle.package_id != manifest.package_id:
            raise CliError("package_id пакета знаний не совпадает с манифестом")

    outcome = _publish(folder, task, manifest, bundle, key, now=moment)
    return {
        "protocol": PROTOCOL_VERSION,
        "status": outcome,
        "task_id": task.task_id,
    }


def process_claimed(
    folder: Path,
    key: bytes,
    claimed: Sequence[TaskV2],
    handler: TaskHandler = stub_handler,
    *,
    now: datetime | None = None,
) -> dict[str, list[str]]:
    """Обработать уже отобранные задания: running → done|failed."""
    moment = now or _utc_now()
    done: list[str] = []
    failed: list[str] = []
    already_done: list[str] = []

    for task in claimed:
        exchange.write_receipt(
            folder,
            Receipt(task_id=task.task_id, state="running", ts=moment),
        )
        try:
            result = handler(task)
            if result.task_id != task.task_id:
                raise CliError(
                    f"обработчик вернул результат по заданию {result.task_id}, "
                    f"ожидалось {task.task_id}"
                )
            manifest = build_manifest(
                package_id=_package_id(task),
                generated_at=moment,
                results=[result],
                stats=_result_stats(result),
            )
            outcome = _publish(folder, task, manifest, None, key, now=moment)
        except Exception as error:
            exchange.write_receipt(
                folder,
                Receipt(
                    task_id=task.task_id,
                    state="failed",
                    ts=moment,
                    error=_error_text(error),
                ),
            )
            failed.append(task.task_id)
        else:
            if outcome == "already_done":
                already_done.append(task.task_id)
            else:
                done.append(task.task_id)

    return {"done": done, "failed": failed, "already_done": already_done}


def run_once(
    folder: Path,
    key: bytes,
    handler: TaskHandler = stub_handler,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> dict[str, object]:
    """Один проход: забрать задания, обработать, опубликовать, закрыть квитанции."""
    moment = now or _utc_now()
    claimed, expired = collect_claimable(folder, key, limit=limit, now=moment)
    outcome = process_claimed(folder, key, claimed, handler, now=moment)
    return {
        "protocol": PROTOCOL_VERSION,
        "status": "passed",
        "processed": len(claimed),
        "expired": expired,
        **outcome,
    }


def status(folder: Path) -> dict[str, object]:
    """Сводка папки обмена: задания, результаты, квитанции и их состояния."""
    tasks = exchange.list_tasks(folder)
    receipts = exchange.load_receipts(folder)
    results = exchange.list_results(folder)

    task_states: Counter[str] = Counter()
    for path in tasks:
        receipt = receipts.get(path.stem)
        task_states[receipt.state if receipt is not None else "pending"] += 1

    manifests = [path for path in results if not path.name.endswith(BUNDLE_NAME_SUFFIX)]
    bundles = [path for path in results if path.name.endswith(BUNDLE_NAME_SUFFIX)]
    receipt_states: Counter[str] = Counter(receipt.state for receipt in receipts.values())

    return {
        "protocol": PROTOCOL_VERSION,
        "exchange": str(folder),
        "tasks": {
            "total": len(tasks),
            "states": dict(sorted(task_states.items())),
        },
        "results": {
            "manifests": len(manifests),
            "bundles": len(bundles),
        },
        "receipts": {
            "total": len(receipts),
            "states": dict(sorted(receipt_states.items())),
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="correspondent",
        description="Протокол обмена «Корреспондент» v1: задания, результаты, квитанции",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    send = subparsers.add_parser("send-task", help="подписать и выгрузить задание")
    send.add_argument("--exchange", required=True, type=Path, help="папка обмена")
    send.add_argument("--task", required=True, type=Path, help="JSON задания TaskV2")

    receive = subparsers.add_parser("receive-task", help="забрать следующее необработанное задание")
    receive.add_argument("--exchange", required=True, type=Path, help="папка обмена")
    receive.add_argument("--out", required=True, type=Path, help="куда записать JSON задания")

    publish = subparsers.add_parser(
        "publish-result",
        help="подписать и выгрузить манифест (и пакет знаний)",
    )
    publish.add_argument("--exchange", required=True, type=Path, help="папка обмена")
    publish.add_argument("--task", required=True, type=Path, help="JSON задания или его копия")
    publish.add_argument("--manifest", required=True, type=Path, help="JSON манифеста")
    publish.add_argument("--bundle", type=Path, default=None, help="JSON пакета знаний")

    run = subparsers.add_parser("run-once", help="один проход обработки заданий")
    run.add_argument("--exchange", required=True, type=Path, help="папка обмена")
    run.add_argument("--limit", type=int, default=20, help="сколько заданий взять за проход")

    nightly = subparsers.add_parser(
        "nightly",
        help="ночной прогон: run-once с cooldown по нормам и отчётом",
    )
    nightly.add_argument("--exchange", required=True, type=Path, help="папка обмена")
    nightly.add_argument("--limit", type=int, default=20, help="сколько заданий взять за проход")
    nightly.add_argument(
        "--cooldown-hours",
        type=int,
        default=24,
        help="сколько часов не повторять уже обработанные нормы",
    )
    nightly.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="каталог для JSON-отчёта (по умолчанию <exchange>/reports)",
    )
    nightly.add_argument(
        "--retention-days",
        type=int,
        default=None,
        help="если задано: удалить терминальные записи старше N дней после прогона",
    )
    nightly.add_argument(
        "--retention-dry-run",
        action="store_true",
        help="только показать план ротации в отчёте nightly, ничего не удалять",
    )


    retention_cmd = subparsers.add_parser(
        "retention",
        help="Ротация exchange: удалить старые терминальные задачи/результаты/квитанции",
    )
    retention_cmd.add_argument("--exchange", required=True, type=Path, help="Каталог обмена")
    retention_cmd.add_argument(
        "--keep-days", type=int, default=30, help="Сколько дней хранить терминальные записи"
    )
    retention_cmd.add_argument(
        "--dry-run", action="store_true", help="Только показать план, ничего не удалять"
    )
    retention_cmd.add_argument(
        "--include-reports",
        action="store_true",
        help="Также удалять старые отчёты из reports/",
    )

    harvest = subparsers.add_parser(
        "harvest",
        help="собрать публичную практику адаптерами в knowledge-пакет",
    )
    harvest.add_argument("--exchange", required=True, type=Path, help="папка обмена")
    harvest.add_argument("--limit", type=int, default=20, help="максимум ссылок на обход")
    harvest.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="каталог для JSON-отчёта (по умолчанию <exchange>/reports)",
    )
    harvest.add_argument(
        "--allow-network",
        action="store_true",
        help="явно разрешить сетевой обход (по умолчанию выключено)",
    )

    readiness_cmd = subparsers.add_parser(
        "readiness",
        help="проверить готовность exchange/окружения к запуску",
    )
    readiness_cmd.add_argument("--exchange", type=Path, default=None, help="каталог exchange")
    readiness_cmd.add_argument(
        "--network",
        action="store_true",
        help="проверить сетевые предусловия (без сетевых запросов)",
    )
    readiness_cmd.add_argument("--json", action="store_true", help="вывести отчёт в JSON")

    summary = subparsers.add_parser("status", help="сводка папки обмена")
    summary.add_argument("--exchange", required=True, type=Path, help="папка обмена")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "status":
            payload = status(Path(args.exchange))
        elif args.command == "readiness":
            from readiness import check_readiness

            readiness_report = check_readiness(
                exchange=Path(args.exchange) if args.exchange is not None else None,
                network=bool(args.network),
            )
            payload = readiness_report.to_dict()
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            if readiness_report.status == "ready":
                return 0
            if readiness_report.status == "degraded":
                return 3
            return 2
        elif args.command == "retention":
            from retention import RetentionConfig, apply_retention

            retention_report = apply_retention(
                RetentionConfig(
                    exchange=Path(args.exchange),
                    keep_days=args.keep_days,
                    dry_run=args.dry_run,
                    include_reports=args.include_reports,
                )
            )
            payload = retention_report.to_dict()
        elif args.command == "harvest":
            from harvest import HarvestConfig, build_network_adapters, run_harvest
            from readiness import has_network_ack

            if args.allow_network and not has_network_ack():
                raise CliError(
                    "сетевой запуск заблокирован: задайте CORRESPONDENT_NETWORK_ACK=yes "
                    "для явного подтверждения (--allow-network без ACK не выполняется)"
                )
            adapters = build_network_adapters() if args.allow_network else None
            harvest_report = run_harvest(
                HarvestConfig(
                    exchange=Path(args.exchange),
                    adapters=adapters,
                    limit=args.limit,
                    report_dir=Path(args.report_dir) if args.report_dir is not None else None,
                )
            )
            payload = harvest_report.summary()
        else:
            key = key_from_env(ENV_KEY)
            if args.command == "send-task":
                payload = send_task(Path(args.exchange), Path(args.task), key)
            elif args.command == "receive-task":
                payload = receive_task(Path(args.exchange), key, Path(args.out))
            elif args.command == "publish-result":
                payload = publish_result(
                    Path(args.exchange),
                    Path(args.task),
                    Path(args.manifest),
                    key,
                    bundle_path=Path(args.bundle) if args.bundle is not None else None,
                )
            elif args.command == "run-once":
                payload = run_once(Path(args.exchange), key, limit=args.limit)
            elif args.command == "nightly":
                from nightly import NightlyConfig, run_nightly

                nightly_report = run_nightly(
                    NightlyConfig(
                        exchange=Path(args.exchange),
                        limit=args.limit,
                        cooldown_hours=args.cooldown_hours,
                        handler=stub_handler,
                        report_dir=Path(args.report_dir) if args.report_dir is not None else None,
                        retention_days=args.retention_days,
                        retention_dry_run=bool(args.retention_dry_run),
                    ),
                    key=key,
                )
                payload = nightly_report.summary()
            else:  # pragma: no cover - argparse не пропустит неизвестную команду
                parser.error(f"неизвестная команда: {args.command}")
                return 2
    except (CliError, ExchangeError, ValidationError, OSError) as error:
        print(f"ошибка: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        if type(error).__name__ in {"HarvestError", "RetentionError"}:
            print(f"ошибка: {error}", file=sys.stderr)
            return 2
        raise

    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
