"""Детерминированные property-like тесты инвариантов протокола exchange.

Покрывают границы моделей, криптографию подписи, атомарность записи,
идемпотентность CLI/обмена, квитанции, TTL и санитайзер. Без hypothesis:
только явные переборы фиксированных случаев.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import cli
import exchange
from manifest import build_manifest, build_result, make_stats
from models import (
    CaptchaBlocked,
    CurrentEdition,
    DecisionTemplate,
    DocCandidate,
    Filters,
    JudgeRef,
    KnowledgeBundle,
    Manifest,
    Miss,
    NormRef,
    NormResult,
    NormText,
    PracticeItem,
    PracticeText,
    Receipt,
    ResultItem,
    Stats,
    TaskV2,
    TemplateSection,
)
from sanitizer import pass1, sanitize
from tests.helpers import make_task

KEY = b"k" * 32
OTHER_KEY = b"m" * 32
NOW = datetime.now(UTC).replace(microsecond=0)
TASK_ID = "nt_7f3a9c2e_20261210"


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


def _task(*, task_id: str = TASK_ID, expired: bool = False) -> TaskV2:
    if expired:
        return make_task(
            task_id=task_id,
            created_at=NOW - timedelta(days=8),
            expires_at=NOW - timedelta(days=1),
        )
    return make_task(task_id=task_id, created_at=NOW, expires_at=NOW + timedelta(days=7))


def _manifest(task_id: str = TASK_ID, package_id: str = "pkg_week_2026-W50") -> Manifest:
    return build_manifest(
        package_id=package_id,
        generated_at=NOW,
        results=[build_result(task_id=task_id)],
        stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
    )


def _tmp_leftovers(root: Path) -> list[Path]:
    return sorted(root.rglob("*.tmp-*"))


def test_taskv2_valid_invalid_matrix() -> None:
    """Валидные/невалидные TaskV2: пустые refs, протокол, TTL, лишние поля."""

    valid = make_task()
    assert valid.protocol == "correspondent/1"
    assert valid.no_case_context is True

    base = make_task().model_dump(mode="json")
    bad_cases: list[dict[str, Any]] = []
    # пустые refs
    empty_refs = dict(base)
    empty_refs["norms"] = []
    bad_cases.append(empty_refs)
    # неверная версия протокола
    wrong_proto = dict(base)
    wrong_proto["protocol"] = "correspondent/2"
    bad_cases.append(wrong_proto)
    # отрицательный TTL (expires раньше created)
    neg_ttl = dict(base)
    neg_ttl["created_at"] = "2026-12-10T03:00:00+00:00"
    neg_ttl["expires_at"] = "2026-12-09T03:00:00+00:00"
    bad_cases.append(neg_ttl)
    # лишнее поле (extra=forbid)
    extra = dict(base)
    extra["unexpected"] = "boom"
    bad_cases.append(extra)
    # no_case_context нельзя отключить
    leak_flag = dict(base)
    leak_flag["no_case_context"] = False
    bad_cases.append(leak_flag)

    for payload in bad_cases:
        with pytest.raises(ValidationError):
            TaskV2.model_validate(payload)


def test_taskv2_ref_and_focus_boundaries() -> None:
    """Границы длины/содержимого: слишком длинный ref/focus отклоняются, валидный принимается."""

    too_long_ref = "ст. 75 " + ("У" * 80) + "ПК"
    with pytest.raises(ValidationError):
        NormRef(ref=too_long_ref, edition_as_of=date(2026, 3, 14))

    # ref с номером дела запрещён
    with pytest.raises(ValidationError):
        NormRef(ref="ст. 75 УПК № 2-1/2024", edition_as_of=date(2026, 3, 14))

    # focus слишком короткий/длинный
    with pytest.raises(ValidationError):
        make_task(focus="ab")
    with pytest.raises(ValidationError):
        make_task(focus="x" * 301)

    # валидный на границе
    ok = make_task(focus="a" * 300)
    assert len(ok.focus) == 300
    ref_ok = NormRef(ref="ст. 75 ч.1 п.1 УПК", edition_as_of=date(2026, 3, 14))
    assert ref_ok.article == "75"


def test_taskv2_ttl_must_not_exceed_week() -> None:
    """TTL больше 7 дней и нулевой TTL отклоняются; ровно 7 дней принимается."""

    created = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)
    ok = make_task(created_at=created, expires_at=created + timedelta(days=7))
    assert ok.expires_at - ok.created_at == timedelta(days=7)

    with pytest.raises(ValidationError):
        make_task(created_at=created, expires_at=created + timedelta(days=7, seconds=1))
    with pytest.raises(ValidationError):
        make_task(created_at=created, expires_at=created)


def test_canonical_json_stable_under_key_reorder() -> None:
    """Каноническое представление стабильно при разном порядке ключей JSON."""

    task = make_task()
    canonical = exchange.canonical_json(task)

    dumped = task.model_dump(mode="json")
    # детерминированно переставляем ключи (обратный порядок)
    reversed_payload = dict(reversed(list(dumped.items())))
    reordered = TaskV2.model_validate(reversed_payload)
    canonical2 = exchange.canonical_json(reordered)

    assert canonical == canonical2
    # подпись одной и той же полезной нагрузки стабильна
    sig1 = exchange.sign(KEY, canonical.encode("utf-8"))
    sig2 = exchange.sign(KEY, canonical2.encode("utf-8"))
    assert sig1 == sig2
    # сам JSON отсортирован по ключам
    parsed = json.loads(canonical)
    assert list(parsed.keys()) == sorted(parsed.keys())


def test_signature_changes_on_any_field_tamper(tmp_path: Path) -> None:
    """Смена любого поля ломает подпись."""

    task = make_task()
    path = exchange.write_task(tmp_path, task, KEY)
    original = path.read_bytes()
    # меняем поле, не трогая подпись
    tampered = original.replace(b"NORM_PRACTICE", b"NORM-PRACTICE")
    assert tampered != original
    path.write_bytes(tampered)
    with pytest.raises(exchange.SignatureError):
        exchange.read_task(path, KEY)

    # меняем task_id в payload через пересборку
    path2 = exchange.write_task(tmp_path / "other", task, KEY)
    payload = json.loads(path2.read_text(encoding="utf-8"))
    payload["focus"] = "изменённый фокус проверки"
    path2.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(exchange.SignatureError):
        exchange.read_task(path2, KEY)


def test_signature_rejects_trimmed_doubled_and_wrong_length() -> None:
    """Обрезанная/удвоенная подпись отклоняется; сравнение constant-time (compare_digest)."""

    payload = b'{"a":1}\n'
    sig = exchange.sign(KEY, payload)
    assert exchange.verify(KEY, payload, sig) is True

    # обрезанная
    assert exchange.verify(KEY, payload, sig[:-2]) is False
    assert exchange.verify(KEY, payload, sig[:10]) is False
    # удвоенная
    assert exchange.verify(KEY, payload, sig + sig) is False
    # с мусорным хвостом/префиксом
    assert exchange.verify(KEY, payload, "00" + sig) is False
    assert exchange.verify(KEY, payload, sig + "00") is False
    # пустая
    assert exchange.verify(KEY, payload, "") is False
    # другая ключевая пара
    assert exchange.verify(OTHER_KEY, payload, sig) is False

    # constant-time: реализация использует hmac.compare_digest
    source = Path(exchange.__file__).read_text(encoding="utf-8")
    assert "compare_digest" in source
    assert "hmac.compare_digest" in source


def test_send_task_atomic_no_tmp_and_no_overwrite(tmp_path: Path) -> None:
    """После send_task в каталоге нет *.tmp; повтор без overwrite запрещён."""

    folder = tmp_path / "exchange"
    task = _task()
    task_path = _write_json(tmp_path / "task.json", task.model_dump(mode="json"))

    payload = cli.send_task(folder, task_path, KEY)
    assert payload["status"] == "sent"
    assert _tmp_leftovers(folder) == []

    # повторная отправка того же задания запрещена (не дублирует)
    with pytest.raises(exchange.ExchangeError):
        cli.send_task(folder, task_path, KEY)
    # файлов по-прежнему ровно один task + одна подпись
    task_files = list((folder / "tasks").glob("*.json"))
    sig_files = list((folder / "tasks").glob("*.sig"))
    assert len(task_files) == 1
    assert len(sig_files) == 1
    assert _tmp_leftovers(folder) == []


def test_publish_result_atomic_no_tmp(tmp_path: Path) -> None:
    """После publish_result в каталоге нет *.tmp (манифест, bundle, receipt)."""

    folder = tmp_path / "exchange"
    task = _task()
    task_path = exchange.write_task(folder, task, KEY)
    manifest = _manifest(task.task_id)
    manifest_path = _write_json(tmp_path / "manifest.json", manifest.model_dump(mode="json"))
    bundle = KnowledgeBundle(package_id="pkg_week_2026-W50", generated_at=NOW)
    bundle_path = _write_json(tmp_path / "bundle.json", bundle.model_dump(mode="json"))

    result = cli.publish_result(
        folder, task_path, manifest_path, KEY, bundle_path=bundle_path, now=NOW
    )
    assert result["status"] == "done"
    assert _tmp_leftovers(folder) == []
    # проверяем, что файлы реально записаны
    assert (folder / "results" / f"{task.task_id}.result.json").is_file()
    assert (folder / "results" / f"{task.task_id}.knowledge.json").is_file()
    assert (folder / "receipts" / f"{task.task_id}.json").is_file()


def test_publish_result_repeated_does_not_duplicate(tmp_path: Path) -> None:
    """Повторная публикация того же результата не дублирует и не меняет файлы."""

    folder = tmp_path / "exchange"
    task = _task()
    task_path = exchange.write_task(folder, task, KEY)
    manifest_path = _write_json(
        tmp_path / "manifest.json",
        _manifest(task.task_id).model_dump(mode="json"),
    )

    first = cli.publish_result(folder, task_path, manifest_path, KEY, now=NOW)
    snapshot = {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file()
    }
    second = cli.publish_result(folder, task_path, manifest_path, KEY, now=NOW)
    snapshot2 = {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file()
    }

    assert first["status"] == "done"
    assert second["status"] == "already_done"
    assert snapshot == snapshot2
    # ровно один манифест и одна квитанция
    assert len(list((folder / "results").glob("*.result.json"))) == 1
    assert len(list((folder / "receipts").glob("*.json"))) == 1


def test_receive_task_idempotent_for_accepted(tmp_path: Path) -> None:
    """Повторный receive принятого (accepted) задания не отдаёт его снова."""

    folder = tmp_path / "exchange"
    task = _task()
    exchange.write_task(folder, task, KEY)
    out1 = tmp_path / "out1.json"
    out2 = tmp_path / "out2.json"

    first = cli.receive_task(folder, KEY, out1, now=NOW)
    second = cli.receive_task(folder, KEY, out2, now=NOW)

    assert first["status"] == "received"
    assert first["task_id"] == task.task_id
    assert second["status"] == "empty"
    assert not out2.exists()
    receipt = exchange.read_receipt(folder, task.task_id)
    assert receipt is not None
    assert receipt.state == "accepted"
    # файл квитанции один
    assert len(list((folder / "receipts").glob("*.json"))) == 1


def test_receipt_allowed_transitions(tmp_path: Path) -> None:
    """Допустимые переходы: accepted -> running -> done/failed/expired."""

    folder = tmp_path / "exchange"
    # accepted -> running -> done (через run_once)
    task_done = _task(task_id="nt_aaaaaaaa_20261210")
    exchange.write_task(folder, task_done, KEY)
    report = cli.run_once(folder, KEY, now=NOW)
    done = report["done"]
    assert isinstance(done, list)
    assert task_done.task_id in done
    receipt_done = exchange.read_receipt(folder, task_done.task_id)
    assert receipt_done is not None
    assert receipt_done.state == "done"

    # accepted -> running -> failed
    task_fail = _task(task_id="nt_bbbbbbbb_20261210")
    exchange.write_task(folder, task_fail, KEY)

    def boom(_: TaskV2) -> ResultItem:
        raise RuntimeError("boom")

    report2 = cli.run_once(folder, KEY, handler=boom, now=NOW)
    failed = report2["failed"]
    assert isinstance(failed, list)
    assert task_fail.task_id in failed
    rec_fail = exchange.read_receipt(folder, task_fail.task_id)
    assert rec_fail is not None
    assert rec_fail.state == "failed"
    assert rec_fail.error and "boom" in rec_fail.error

    # accepted/нет квитанции -> expired (по TTL)
    task_exp = _task(task_id="nt_cccccccc_20261210", expired=True)
    exchange.write_task(folder, task_exp, KEY)
    expired = cli._expire_stale(folder, KEY, NOW)
    assert task_exp.task_id in expired
    rec_exp = exchange.read_receipt(folder, task_exp.task_id)
    assert rec_exp is not None
    assert rec_exp.state == "expired"


def test_receipt_invalid_transition_no_file_and_clear_error(tmp_path: Path) -> None:
    """Недопустимый переход не создаёт файл результата и возвращает понятную ошибку."""

    folder = tmp_path / "exchange"
    task = _task()
    task_path = exchange.write_task(folder, task, KEY)
    manifest_path = _write_json(
        tmp_path / "manifest.json",
        _manifest(task.task_id).model_dump(mode="json"),
    )

    # сначала переводим в failed
    exchange.write_receipt(folder, Receipt(task_id=task.task_id, state="failed", ts=NOW, error="x"))

    with pytest.raises(cli.CliError) as caught:
        cli.publish_result(folder, task_path, manifest_path, KEY, now=NOW)
    message = str(caught.value)
    assert "терминальном состоянии" in message
    assert "failed" in message
    # файла результата не появилось
    assert not (folder / "results" / f"{task.task_id}.result.json").exists()
    # квитанция не перезаписана в done
    rec = exchange.read_receipt(folder, task.task_id)
    assert rec is not None
    assert rec.state == "failed"

    # expired тоже терминальный
    task2 = _task(task_id="nt_dddddddd_20261210")
    task2_path = exchange.write_task(folder, task2, KEY)
    manifest2_path = _write_json(
        tmp_path / "manifest2.json",
        _manifest(task2.task_id).model_dump(mode="json"),
    )
    exchange.write_receipt(folder, Receipt(task_id=task2.task_id, state="expired", ts=NOW))
    with pytest.raises(cli.CliError) as caught2:
        cli.publish_result(folder, task2_path, manifest2_path, KEY, now=NOW)
    assert "expired" in str(caught2.value)
    assert not (folder / "results" / f"{task2.task_id}.result.json").exists()


def test_expired_by_ttl_boundary_exact(tmp_path: Path) -> None:
    """Граница TTL: ровно в момент истечения задание считается просроченным."""

    folder = tmp_path / "exchange"
    created = NOW - timedelta(days=1)
    expires = NOW  # ровно сейчас
    task = make_task(task_id="nt_eeeeeeee_20261210", created_at=created, expires_at=expires)
    exchange.write_task(folder, task, KEY)
    out = tmp_path / "out.json"

    # момент == expires_at => просрочено (код использует expires_at <= moment)
    payload = cli.receive_task(folder, KEY, out, now=expires)
    assert payload["status"] == "empty"
    expired_ids = payload["expired"]
    assert isinstance(expired_ids, list)
    assert task.task_id in expired_ids
    assert not out.exists()
    rec = exchange.read_receipt(folder, task.task_id)
    assert rec is not None
    assert rec.state == "expired"

    # за секунду до истечения — ещё валидно
    folder2 = tmp_path / "exchange2"
    task2 = make_task(task_id="nt_ffffffff_20261210", created_at=created, expires_at=expires)
    exchange.write_task(folder2, task2, KEY)
    out2 = tmp_path / "out2.json"
    payload2 = cli.receive_task(folder2, KEY, out2, now=expires - timedelta(seconds=1))
    assert payload2["status"] == "received"
    assert out2.exists()


def test_roundtrip_all_models() -> None:
    """Round-trip model_dump_json -> model_validate_json для всех моделей обмена."""

    now = NOW
    judge = JudgeRef(
        judge_key="jg_0123456789abcdef",
        court_code="msc-77",
        profile_url="https://sudact.ru/regular/judge/ABC123/",
        region="Moscow",
        instance="first",
    )
    norm_ref = NormRef(ref="ст. 158 ч.2 УК", edition_as_of=date(2026, 3, 14))
    task = make_task(judge=judge, package_id="pkg_week_2026-W50", mode="package")
    receipt = Receipt(task_id=task.task_id, state="failed", ts=now, error="oops")
    doc = DocCandidate(
        url="https://pravo.gov.ru/doc/1",
        kind="norm",
        text="Текст",
        trust="official",
    )
    current = CurrentEdition(in_force_from=date(2020, 1, 1), anchor_hash="a" * 64)
    norm_result = NormResult(
        ref="ст. 75 УПК",
        status="unchanged_since_2026-03-14",
        current_edition=current,
    )
    practice_item = PracticeItem(
        doc_ref="docs_00001",
        title="Постановление суда по делу № 2-1/2024",
        court="Районный суд города Москвы",
        instance="Первая инстанция",
        date=date(2025, 1, 2),
        level="Районный",
        trust="official",
        articles=("ст. 75 УПК",),
        summary_auto="Суд отказал. Жалоба отклонена.",
        case_no="2-1/2024",
        region="Москва",
        judge_key="jg_0123456789abcdef",
        norm_overlap=1,
    )
    miss = Miss(what="Не найдено решение", reason="Нет в источнике", suggestion="Проверить вручную")
    captcha = CaptchaBlocked(domain="sudrf.ru", until=date(2026, 12, 12))
    stats = Stats(fetched=1, new=1, duplicates=0, rejected=0)
    result_item = ResultItem(
        task_id=task.task_id,
        norms=[norm_result],
        practice=[practice_item],
        misses=[miss],
        captcha_blocked=[captcha],
    )
    manifest = Manifest(
        protocol="correspondent/1",
        package_id="pkg_week_2026-W50",
        generated_at=now,
        tasks_done=1,
        results=[result_item],
        stats=stats,
    )
    norm_text = NormText(
        ref="ст. 75 УПК",
        article="75",
        text="Текст нормы",
        anchor_hash="b" * 64,
        source_url="https://pravo.gov.ru/norm/1",
    )
    practice_text = PracticeText(
        doc_ref="docs_00001",
        content_hash="c" * 64,
        title="Постановление суда по делу № 2-1/2024",
        text="Полный текст",
        source_url="https://sudrf.ru/act/1",
        court="Районный суд города Москвы",
        instance="Первая инстанция",
        date=date(2025, 1, 2),
        level="Районный",
        trust="official",
        articles=("ст. 75 УПК",),
    )
    template = DecisionTemplate(
        doc_ref="docs_00001",
        kind="criminal",
        sections=[TemplateSection(name="header", start=0, end=10)],
        missing=("facts",),
    )
    bundle = KnowledgeBundle(
        package_id="pkg_week_2026-W50",
        generated_at=now,
        norms=[norm_text],
        practice=[practice_text],
        templates=[template],
    )

    models: list[Any] = [
        Filters(
            court_level=("Районный",),
            region="Москва",
            years=(2020, 2025),
            practice_kind=("уголовное",),
        ),
        judge,
        norm_ref,
        task,
        receipt,
        doc,
        current,
        norm_result,
        practice_item,
        miss,
        captcha,
        stats,
        result_item,
        manifest,
        norm_text,
        practice_text,
        template,
        bundle,
    ]

    for model in models:
        restored = type(model).model_validate_json(model.model_dump_json())
        assert restored == model


def test_sanitizer_20_pii_variants_no_leak() -> None:
    """20 вариантов ПДн/секретов отклоняются; значения не попадают в отчёт/журнал."""

    # Каждый кейс: (focus, person_names, ожидаемый вид находки)
    cases: list[tuple[str, list[str], str]] = [
        ("Иванов И.И. подал жалобу", [], "initials"),
        ("обжалует И.И. Петров решение", [], "initials"),
        ("контакт ivanov@example.com для связи", [], "contact"),
        ("звонить тел. +79991234567 срочно", [], "contact"),
        ("СНИЛС 123-456-789 00 указан", [], "personal_id"),
        ("паспорт 45 12 123456 серия номер", [], "personal_id"),
        ("ИНН организации заявителя", [], "personal_id"),
        ("событие 12.03.2024 произошло", [], "date"),
        ("взыскать 1 250 000 руб. ущерба", [], "amount"),
        ("по делу № 2-123/2024 обжалование", [], "case_number"),
        ("см. т. 2 л.д. 45 материалы", [], "volume_sheet"),
        ("идентификатор 7707083893 проверка", [], "identifier"),
        ("проживает ул. Ленина давно", [], "address"),
        ("код доступа 12345 в запросе", [], "suspicious_number"),
        ("жалоба Петрова о восстановлении срока", ["Петров"], "person_name"),
        ("дата 2024-03-12 события указана", [], "date"),
        ("штраф 50000 рублей назначен", [], "amount"),
        ("пишите на test.user+1@mail.ru сейчас", [], "contact"),
        ("моб. 89990001122 для уведомлений", [], "contact"),
        ("ОГРНИП указан в документах", [], "personal_id"),
    ]
    assert len(cases) == 20

    leaked_values = [
        "Иванов", "Петров", "ivanov@example.com", "79991234567", "123-456-789 00",
        "45 12 123456", "12.03.2024", "1 250 000", "2-123/2024", "л.д. 45",
        "7707083893", "Ленина", "12345", "Петрова", "2024-03-12", "50000",
        "test.user+1@mail.ru", "89990001122",
    ]

    for focus, names, expected_kind in cases:
        try:
            task = make_task(focus=focus)
        except ValidationError:
            # Модель сама отклоняет (например номер дела в focus) — это тоже fail-closed.
            # Проверяем, что санитайзер поймал бы это на сыром тексте поля.
            task = make_task()
            broken = task.model_copy(update={"focus": focus})
            findings, checked = pass1(broken)
            kinds = {finding.kind for finding in findings}
            assert expected_kind in kinds, (focus, kinds)
            assert "focus" in checked
            continue

        report = sanitize(task, person_names=names)
        assert report.allowed is False, focus
        kinds = {finding.kind for finding in report.findings}
        assert expected_kind in kinds, (focus, kinds)
        # в отчёте нет значений полей, только имена полей и виды находок
        dumped = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)
        assert focus not in dumped
        for value in leaked_values:
            # значения не должны появляться в структурированном отчёте
            # (проверка на утечку сырых данных; маркеры вида/поля допустимы)
            if value in focus:
                assert value not in dumped
        for finding in report.findings:
            assert set(finding.model_dump(mode="json").keys()) == {"field", "kind"}

    # отдельная проверка: секретоподобные токен/пароль с цифрами тоже ловятся
    secret_cases = [
        "токен доступа 1234567890 выдан",
        "пароль qwerty12345 указан",
    ]
    for focus in secret_cases:
        task = make_task(focus=focus)
        report = sanitize(task)
        assert report.allowed is False, focus
        dumped = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)
        assert focus not in dumped


def test_sanitizer_empty_and_marker_only() -> None:
    """Пустой текст отклоняется; маркерный/служебный текст не содержит ПДн."""

    # пустой focus отклоняется моделью (не обрезается молча)
    with pytest.raises(ValidationError):
        make_task(focus="")
    with pytest.raises(ValidationError):
        make_task(focus="   ")

    # pass1 на пустом значении даёт empty_field
    task = make_task()
    broken = task.model_copy(update={"focus": "   "})
    findings, checked = pass1(broken)
    assert any(f.kind == "empty_field" and f.field == "focus" for f in findings)
    assert "focus" in checked

    # текст только из маркеров/общих слов без ПДн — не должен давать ложных ПДн
    marker_task = make_task(focus="---")
    report = sanitize(marker_task)
    dumped = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)
    assert report.allowed is True
    assert report.findings == []
    assert "---" not in dumped  # отчёт не содержит значения поля


def test_size_limit_rejected_not_truncated() -> None:
    """Превышение лимита размера отклоняется, а не обрезается молча."""

    # слишком много норм
    too_many_norms = [("ст. 75 УПК", "2026-03-14") for _ in range(501)]
    with pytest.raises(ValidationError):
        make_task(norms=too_many_norms)

    # ровно на границе принимается
    ok_norms = [("ст. 75 УПК", "2026-03-14") for _ in range(500)]
    task = make_task(norms=ok_norms)
    assert len(task.norms) == 500

    # слишком длинный package_id
    with pytest.raises(ValidationError):
        make_task(mode="package", package_id="pkg_" + "x" * 100)

    # слишком длинное поле summary_auto в PracticeItem отклоняется
    with pytest.raises(ValidationError):
        PracticeItem(
            doc_ref="docs_00001",
            title="Постановление суда по делу № 2-1/2024",
            court="Районный суд города Москвы",
            instance="Первая инстанция",
            date=date(2025, 1, 2),
            level="Районный",
            trust="official",
            articles=("ст. 75 УПК",),
            summary_auto="x" * 1501,
            case_no="2-1/2024",
        )

    # слишком длинный текст в NormText
    with pytest.raises(ValidationError):
        NormText(
            ref="ст. 75 УПК",
            article="75",
            text="x" * 2_000_001,
            anchor_hash="b" * 64,
            source_url="https://pravo.gov.ru/norm/1",
        )
