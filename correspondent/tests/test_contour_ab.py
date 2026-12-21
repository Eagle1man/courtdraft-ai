"""Сквозной офлайн-тест контура А (bridge) <-> контура Б (correspondent).

Только локальные вызовы, временные каталоги, фиксированное время и свои HMAC-ключи.
Никаких обращений к сети, ~, реальному exchange, БД или Kaggle.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import cli
import exchange
from exchange import SignatureError
from models import (
    KnowledgeBundle,
    Manifest,
    NormText,
    PracticeItem,
    PracticeText,
    ResultItem,
    Stats,
    TaskV2,
)
from sanitizer import SanitizerRejection

# --- Фикстуры / константы (детерминизм) -------------------------------------

NOW = datetime(2026, 12, 11, 9, 0, 0, tzinfo=UTC)
KEY = b"ab-contour-test-key-32-bytes!!!!!"  # 33 bytes, >= 32
WRONG_KEY = b"wrong-contour-key-32-bytes!!!!!!"
AS_OF = date(2026, 3, 14)

TASK_ID = "nt_ab12cd34_20261211"
TASK_ID_2 = "nt_ab12cd35_20261211"
PACKAGE_ID = "pkg_task_" + TASK_ID_2

JUDGE_KEY = "jg_" + "a" * 16
COURT_CODE = "msk-gar"
PROFILE_URL = "https://example.test/judges/alpha"
FOCUS = "Проверка порядка рассмотрения жалобы"
NORM_REF = "ст. 75 УПК"
NORM_REF_2 = "ст. 125 УПК"
CASE_NUMBER = "2-100/2026"  # синтетический номер


def _load_bridge() -> Any:
    """Загрузить correspondent_bridge.py как модуль без установки пакета."""
    bridge_path = (
        Path(__file__).resolve().parents[2]
        / "backend"
        / "scripts"
        / "correspondent_bridge.py"
    )
    spec = importlib.util.spec_from_file_location("correspondent_bridge", bridge_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_practice_item() -> PracticeItem:
    # summary_auto: <= 3 предложения; title содержит синтетический номер дела.
    return PracticeItem(
        doc_ref="docs_00001",
        court="Районный суд (синтетический)",
        instance="Первая инстанция",
        date=date(2026, 1, 15),
        level="first",
        trust="official",
        articles=(NORM_REF,),
        title=f"Тестовое дело № {CASE_NUMBER} о порядке рассмотрения жалобы",
        summary_auto="Суд проверил порядок рассмотрения жалобы. Нарушений не установлено.",
    )


def _make_result(task: TaskV2) -> ResultItem:
    return ResultItem(
        task_id=task.task_id,
        norms=[],
        practice=[_make_practice_item()],
        misses=[],
        judge_key=task.judge.judge_key if task.judge is not None else None,
    )


def _make_bundle(package_id: str) -> KnowledgeBundle:
    practice_text = (
        "Суд проверил порядок рассмотрения жалобы по материалам дела. "
        "Нарушений порядка не установлено. Жалоба рассмотрена по существу."
    )
    norm_text = "Суд проверяет законность и обоснованность действий должностного лица."
    return KnowledgeBundle(
        package_id=package_id,
        generated_at=NOW,
        norms=[
            NormText(
                ref=NORM_REF,
                article="75",
                text=norm_text,
                anchor_hash=_sha256(norm_text),
                source_url="https://example.test/norm/75-upk",
                edition_as_of=AS_OF,
            )
        ],
        practice=[
            PracticeText(
                doc_ref="docs_00001",
                content_hash=_sha256(practice_text),
                title=f"Тестовое дело № {CASE_NUMBER} о порядке рассмотрения жалобы",
                text=practice_text,
                source_url="https://example.test/docs/00001",
                court="Районный суд (синтетический)",
                instance="Первая инстанция",
                date=date(2026, 1, 15),
                level="first",
                trust="official",
                articles=(NORM_REF,),
                region="Тестовый регион",
                judge_key=JUDGE_KEY,
            )
        ],
        templates=[],
    )


def _signed_manifest_bytes(task: TaskV2, *, content_ref: str | None = None) -> bytes:
    manifest = Manifest(
        protocol="correspondent/1",
        package_id=task.package_id or f"pkg_task_{task.task_id}",
        generated_at=NOW,
        tasks_done=1,
        results=[_make_result(task)],
        stats=Stats(fetched=1, new=1, duplicates=0, rejected=0),
        content_ref=content_ref,
    )
    return exchange.canonical_json(manifest).encode("utf-8")


def _import_practice_dry_run(bundle_path: Path) -> dict[str, Any]:
    """Прогнать импорт практики на bundle в dry-run (без сети/БД/стора)."""
    # Ленивая подгрузка по пути: backend/scripts не на sys.path при запуске из correspondent/.
    script = Path(__file__).resolve().parents[2] / "backend" / "scripts" / "import_practice.py"
    spec = importlib.util.spec_from_file_location("import_practice", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    args = argparse.Namespace(
        input=None,
        bundle=bundle_path,
        dry_run=True,
        report=None,
        collection="legal_cases",
        limit=None,
        allow_host=["example.test"],
    )
    report = asyncio.run(mod.run_import(args))
    result: dict[str, Any] = report.as_dict()
    return result


# --- Сквозной сценарий ------------------------------------------------------


def test_contour_ab_end_to_end(tmp_path: Path) -> None:
    bridge = _load_bridge()
    exchange_dir = tmp_path / "exchange"
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # 1) Контур А: сборка задания по делу (mode=case), только judge_key, без ПДн.
    task = bridge.build_task(
        [NORM_REF, {"ref": NORM_REF_2, "edition_as_of": AS_OF.isoformat()}],
        focus=FOCUS,
        as_of=AS_OF,
        mode="case",
        judge_key=JUDGE_KEY,
        court=COURT_CODE,
        judge_profile_url=PROFILE_URL,
        person_names=(),
        task_id=TASK_ID,
        now=NOW,
    )

    assert isinstance(task, TaskV2)
    assert task.mode == "case"
    assert task.no_case_context is True
    assert task.judge is not None
    assert task.judge.judge_key == JUDGE_KEY
    assert task.judge.court_code == COURT_CODE
    # В задании нет ФИО/текстов документов/номеров реальных дел: только нормы и focus.
    payload = task.model_dump(mode="json")
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "Иванов" not in serialized
    assert "Петров" not in serialized
    assert CASE_NUMBER not in serialized
    assert "текст документа" not in serialized.lower()
    # Санитайзер реально применён (build_task fail-closed) — поля только разрешённые.
    assert set(payload.keys()) <= {
        "protocol",
        "task_id",
        "type",
        "mode",
        "created_at",
        "expires_at",
        "package_id",
        "norms",
        "filters",
        "focus",
        "judge",
        "scope",
        "no_case_context",
    }

    # 2) Контур А -> exchange: подписанное задание.
    sent_path = bridge.send_task(exchange_dir, task, KEY)
    assert sent_path.is_file()
    assert sent_path.with_name(sent_path.name + ".sig").is_file()
    assert sent_path.parent.name == "tasks"

    # 3) Контур Б: приём задания, квитанция accepted.
    received_path = out_dir / "received.json"
    receive_report = cli.receive_task(exchange_dir, KEY, received_path, now=NOW)
    assert receive_report["status"] == "received"
    assert receive_report["task_id"] == TASK_ID
    receipt = exchange.read_receipt(exchange_dir, TASK_ID)
    assert receipt is not None
    assert receipt.state == "accepted"

    # 4) Контур Б: обработка через детерминированный handler (без выдумки).
    handled: list[str] = []

    def fixed_handler(received: TaskV2) -> ResultItem:
        handled.append(received.task_id)
        # handler видит переход accepted->running у run_once; отдаёт фиксированный результат.
        return _make_result(received)

    run_report = cli.run_once(exchange_dir, KEY, fixed_handler, now=NOW)
    assert run_report["done"] == [TASK_ID]
    assert run_report["failed"] == []
    assert handled == [TASK_ID]

    # Манифест + квитанция done опубликованы.
    manifest_path = exchange_dir / "results" / f"{TASK_ID}.result.json"
    assert manifest_path.is_file()
    assert manifest_path.with_name(manifest_path.name + ".sig").is_file()
    published_manifest = exchange.read_manifest(manifest_path, KEY)
    assert published_manifest.protocol == "correspondent/1"
    assert published_manifest.tasks_done == 1
    assert published_manifest.results[0].task_id == TASK_ID
    assert published_manifest.results[0].practice[0].doc_ref == "docs_00001"
    done_receipt = exchange.read_receipt(exchange_dir, TASK_ID)
    assert done_receipt is not None
    assert done_receipt.state == "done"

    # 5) Повторный run_once: без дублей / already_done.
    repeat_report = cli.run_once(exchange_dir, KEY, fixed_handler, now=NOW)
    assert repeat_report["processed"] == 0
    assert repeat_report["done"] == []
    assert repeat_report["failed"] == []
    assert handled == [TASK_ID]  # handler не вызывался повторно
    assert len(exchange.list_results(exchange_dir)) == 1
    assert exchange.read_receipt(exchange_dir, TASK_ID).state == "done"  # type: ignore[union-attr]

    # 6) Контур А: bridge.receive забирает результат, проверяет HMAC и версию.
    report = asyncio.run(bridge.receive(exchange_dir, KEY))
    assert report.manifests == [f"pkg_task_{TASK_ID}"]
    assert report.tasks == [TASK_ID]
    assert report.practice_total == 1
    assert report.misses_total == 0
    assert report.bundles == []  # manifest без bundle

    # 7) Идемпотентность приёма: повторный receive не ломает состояние/квитанции.
    report2 = asyncio.run(bridge.receive(exchange_dir, KEY))
    assert report2.as_dict() == report.as_dict()
    assert exchange.read_receipt(exchange_dir, TASK_ID).state == "done"  # type: ignore[union-attr]
    assert len(exchange.list_receipts(exchange_dir)) == 1

    # 8) От задания до импорта практики: задача 2 публикуется с bundle,
    # контур А принимает и ingest-ит.
    task2 = bridge.build_task(
        [NORM_REF],
        focus=FOCUS,
        as_of=AS_OF,
        mode="case",
        judge_key=JUDGE_KEY,
        court=COURT_CODE,
        judge_profile_url=PROFILE_URL,
        person_names=(),
        task_id=TASK_ID_2,
        now=NOW,
    )
    bridge.send_task(exchange_dir, task2, KEY)
    # Контур Б принимает и публикует manifest + bundle (через publish_result).
    received2 = out_dir / "received2.json"
    assert cli.receive_task(exchange_dir, KEY, received2, now=NOW)["status"] == "received"
    manifest2 = Manifest(
        protocol="correspondent/1",
        package_id=PACKAGE_ID,
        generated_at=NOW,
        tasks_done=1,
        results=[_make_result(task2)],
        stats=Stats(fetched=1, new=1, duplicates=0, rejected=0),
        content_ref=f"{TASK_ID_2}.knowledge.json",
    )
    manifest2_path = out_dir / "manifest2.json"
    manifest2_path.write_text(exchange.canonical_json(manifest2), encoding="utf-8", newline="\n")
    bundle = _make_bundle(PACKAGE_ID)
    bundle_path = out_dir / "bundle2.json"
    bundle_path.write_text(exchange.canonical_json(bundle), encoding="utf-8", newline="\n")

    publish = cli.publish_result(
        exchange_dir,
        exchange_dir / "tasks" / f"{TASK_ID_2}.json",
        manifest2_path,
        KEY,
        bundle_path=bundle_path,
        now=NOW,
    )
    assert publish["status"] == "done"
    stored_bundle = exchange_dir / "results" / f"{TASK_ID_2}.knowledge.json"
    assert stored_bundle.is_file()
    assert stored_bundle.with_name(stored_bundle.name + ".sig").is_file()
    assert exchange.read_receipt(exchange_dir, TASK_ID_2).state == "done"  # type: ignore[union-attr]

    # Контур А принимает результат с bundle (HMAC + версия проверяются bridge.receive/read_*).
    report3 = asyncio.run(bridge.receive(exchange_dir, KEY))
    assert TASK_ID_2 in report3.tasks
    assert any(entry.package_id == PACKAGE_ID for entry in report3.bundles)
    bundle_entry = next(entry for entry in report3.bundles if entry.package_id == PACKAGE_ID)
    assert bundle_entry.norms == 1
    assert bundle_entry.practice == 1

    # Импорт практики: парсер/пайплайн принимает bundle (dry-run, без сети/БД).
    dry_run = _import_practice_dry_run(stored_bundle)
    assert dry_run["counts"]["parsed"] == 1
    assert dry_run["counts"]["imported"] == 1
    assert dry_run["counts"]["rejected"] == 0
    assert dry_run["counts"]["errors"] == 0

    # bridge.ingest_bundle с подменённым store/embedder подтверждает ingest.
    class _FakeStore:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int]] = []

        def upsert(self, collection: str, embeddings: list[Any]) -> int:
            self.calls.append((collection, len(embeddings)))
            return len(embeddings)

    class _FakeEmbedder:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.0, 0.1, 0.2] for _ in texts]

    fake_store = _FakeStore()
    ingest_report = asyncio.run(
        bridge.ingest_bundle(bundle, store=fake_store, embedder=_FakeEmbedder())
    )
    assert ingest_report.status == "ingested"
    assert ingest_report.norms == 1
    assert ingest_report.practice == 1
    assert ingest_report.documents == 2
    assert fake_store.calls == [("legal_laws", 1), ("legal_cases", 1)]

    # Повторный приём результата не создаёт дублей и не ломает квитанции.
    report4 = asyncio.run(bridge.receive(exchange_dir, KEY))
    assert TASK_ID_2 in report4.tasks
    assert exchange.read_receipt(exchange_dir, TASK_ID_2).state == "done"  # type: ignore[union-attr]
    # Повторный publish_result -> already_done, файлы не множатся.
    before = sorted(p.name for p in exchange.list_results(exchange_dir))
    publish2 = cli.publish_result(
        exchange_dir,
        exchange_dir / "tasks" / f"{TASK_ID_2}.json",
        manifest2_path,
        KEY,
        bundle_path=bundle_path,
        now=NOW,
    )
    assert publish2["status"] == "already_done"
    after = sorted(p.name for p in exchange.list_results(exchange_dir))
    assert before == after


# --- Негативные сценарии ----------------------------------------------------


def test_negative_tampered_mac_task(tmp_path: Path) -> None:
    bridge = _load_bridge()
    exchange_dir = tmp_path / "exchange"
    task = bridge.build_task(
        [NORM_REF],
        focus=FOCUS,
        as_of=AS_OF,
        mode="case",
        task_id=TASK_ID,
        now=NOW,
    )
    path = bridge.send_task(exchange_dir, task, KEY)
    # Подмена полезной нагрузки без пересчёта подписи.
    path.write_bytes(path.read_bytes().replace(b"75", b"76"))

    with pytest.raises((SignatureError, exchange.ExchangeError)):
        cli.receive_task(exchange_dir, KEY, tmp_path / "out.json", now=NOW)


def test_negative_tampered_mac_result_manifest(tmp_path: Path) -> None:
    bridge = _load_bridge()
    exchange_dir = tmp_path / "exchange"
    task = bridge.build_task(
        [NORM_REF], focus=FOCUS, as_of=AS_OF, mode="case", task_id=TASK_ID, now=NOW
    )
    bridge.send_task(exchange_dir, task, KEY)
    receive_status = cli.receive_task(exchange_dir, KEY, tmp_path / "out.json", now=NOW)
    assert receive_status["status"] == "received"

    manifest = Manifest(
        protocol="correspondent/1",
        package_id=f"pkg_task_{TASK_ID}",
        generated_at=NOW,
        tasks_done=1,
        results=[_make_result(task)],
        stats=Stats(fetched=0, new=0, duplicates=0, rejected=0),
    )
    mpath = exchange.write_manifest(exchange_dir, manifest, KEY, name=f"{TASK_ID}.result.json")
    # Подмена манифеста после подписи.
    mpath.write_bytes(mpath.read_bytes().replace(b"tasks_done", b"tasks_DONE"))

    with pytest.raises((SignatureError, exchange.ExchangeError)):
        asyncio.run(bridge.receive(exchange_dir, KEY))


def test_negative_tampered_mac_bundle(tmp_path: Path) -> None:
    bridge = _load_bridge()
    exchange_dir = tmp_path / "exchange"
    task = bridge.build_task(
        [NORM_REF], focus=FOCUS, as_of=AS_OF, mode="case", task_id=TASK_ID, now=NOW
    )
    bridge.send_task(exchange_dir, task, KEY)
    receive_status = cli.receive_task(exchange_dir, KEY, tmp_path / "out.json", now=NOW)
    assert receive_status["status"] == "received"

    bundle = _make_bundle(f"pkg_task_{TASK_ID}")
    bpath = exchange.write_bundle(exchange_dir, bundle, KEY, name=f"{TASK_ID}.knowledge.json")
    manifest = Manifest(
        protocol="correspondent/1",
        package_id=f"pkg_task_{TASK_ID}",
        generated_at=NOW,
        tasks_done=1,
        results=[_make_result(task)],
        stats=Stats(fetched=0, new=0, duplicates=0, rejected=0),
        content_ref=f"{TASK_ID}.knowledge.json",
    )
    exchange.write_manifest(exchange_dir, manifest, KEY, name=f"{TASK_ID}.result.json")
    # Подмена bundle после подписи.
    bpath.write_bytes(bpath.read_bytes().replace(b"docs_00001", b"docs_00002"))

    with pytest.raises((SignatureError, exchange.ExchangeError)):
        asyncio.run(bridge.receive(exchange_dir, KEY))


def test_negative_expired_task(tmp_path: Path) -> None:
    bridge = _load_bridge()
    exchange_dir = tmp_path / "exchange"
    # Задание создано "давно", но валидное; просрочка определяется по expires_at/now.
    old_now = datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)
    task = bridge.build_task(
        [NORM_REF],
        focus=FOCUS,
        as_of=date(2026, 1, 1),
        mode="case",
        task_id="nt_expired01_20260101",
        now=old_now,
    )
    bridge.send_task(exchange_dir, task, KEY)

    # Приём в "будущем" (NOW сильно позже expires_at) -> expired, не accepted.
    report = cli.receive_task(exchange_dir, KEY, tmp_path / "out.json", now=NOW)
    assert report["status"] == "empty"
    expired = report["expired"]
    assert isinstance(expired, list)
    assert "nt_expired01_20260101" in expired
    receipt = exchange.read_receipt(exchange_dir, "nt_expired01_20260101")
    assert receipt is not None
    assert receipt.state == "expired"
    assert not (tmp_path / "out.json").exists()


def test_negative_wrong_protocol_version_result(tmp_path: Path) -> None:
    bridge = _load_bridge()
    exchange_dir = tmp_path / "exchange"
    task = bridge.build_task(
        [NORM_REF], focus=FOCUS, as_of=AS_OF, mode="case", task_id=TASK_ID, now=NOW
    )
    bridge.send_task(exchange_dir, task, KEY)
    cli.receive_task(exchange_dir, KEY, tmp_path / "out.json", now=NOW)

    # Манифест с чужой версией протокола, но корректной подписью ключом.
    bad_manifest = {
        "protocol": "correspondent/2",
        "package_id": f"pkg_task_{TASK_ID}",
        "generated_at": NOW.isoformat(),
        "tasks_done": 1,
        "results": [
            {
                "task_id": TASK_ID,
                "norms": [],
                "practice": [],
                "misses": [],
            }
        ],
        "stats": {"fetched": 0, "new": 0, "duplicates": 0, "rejected": 0},
    }
    raw = (
        json.dumps(bad_manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    exchange.write_signed(exchange_dir / "results" / f"{TASK_ID}.result.json", raw, KEY)

    with pytest.raises((ValidationError, ValueError, exchange.ExchangeError)):
        asyncio.run(bridge.receive(exchange_dir, KEY))


def test_negative_sanitizer_rejects_pii_fields(tmp_path: Path) -> None:
    bridge = _load_bridge()
    # Лишние ПДн-поля в задании: модель TaskV2 (extra=forbid) + санитайзер fail-closed.
    bad_payload = {
        "protocol": "correspondent/1",
        "task_id": TASK_ID,
        "type": "NORM_PRACTICE",
        "mode": "case",
        "created_at": NOW.isoformat(),
        "expires_at": datetime(2026, 12, 18, 9, 0, 0, tzinfo=UTC).isoformat(),
        "norms": [{"ref": NORM_REF, "edition_as_of": AS_OF.isoformat()}],
        "filters": {},
        "focus": FOCUS,
        "scope": "open_only",
        "no_case_context": True,
        # Лишнее ПДн-поле (должно быть отвергнуто fail-closed).
        "person_name": "Иванов Иван Иванович",
    }

    # Прямая валидация модели: extra=forbid.
    with pytest.raises(ValidationError):
        TaskV2.model_validate(bad_payload)

    # Через build_task путь: build_task сам валидирует и санитизирует; ПДн в focus тоже ловится.
    with pytest.raises(bridge.SanitizerRejectedError):
        bridge.build_task(
            [NORM_REF],
            focus="Жалоба Иванов Иван Иванович на действия суда",
            as_of=AS_OF,
            mode="case",
            task_id=TASK_ID,
            now=NOW,
            person_names=("Иванов Иван Иванович",),
        )

    # Санитайзер/модель fail-closed при обнаружении номера дела/PII в тексте.
    # Модель TaskV2 может отвергнуть сама (extra/валидатор) — это тоже fail-closed.
    dirty_payload = {
        "protocol": "correspondent/1",
        "task_id": TASK_ID,
        "type": "NORM_PRACTICE",
        "mode": "case",
        "created_at": NOW.isoformat(),
        "expires_at": datetime(2026, 12, 18, 9, 0, 0, tzinfo=UTC).isoformat(),
        "norms": [{"ref": NORM_REF, "edition_as_of": AS_OF.isoformat()}],
        "filters": {},
        "focus": "Проверка по делу № 2-123/2024 о рассмотрении жалобы",
        "scope": "open_only",
        "no_case_context": True,
    }
    from sanitizer import enforce

    try:
        dirty_task = TaskV2.model_validate(dirty_payload)
    except ValidationError:
        dirty_task = None
    if dirty_task is not None:
        with pytest.raises(SanitizerRejection):
            enforce(dirty_task)

    # Журнал/артефакты теста не содержат реальных ПДн (контрольная проверка).
    assert not (tmp_path / "journal.jsonl").exists()
