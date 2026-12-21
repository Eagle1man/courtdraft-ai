"""Тесты моста офлайн-контура А к модулю «Корреспондент».

Проверяются ровно те свойства, ради которых мост существует:

* задание собирается из норм и из карточек ``case_cards``;
* режим ``case`` — по умолчанию, ``package`` требует ``package_id``;
* санитайзер отклоняет ФИО, суммы, номера дел и «том/л.д.» (fail-closed);
* подпись проверяется при отправке и приёме, подделка не проходит;
* сводка считает изменившиеся нормы, практику, misses и blocked;
* ингест в RAG работает через инъекцию и честно пропускается без хранилища.

Сеть, Qdrant и git в тестах не нужны: хранилище и эмбеддер подменяются.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.entities import Base, CaseCard
from scripts import correspondent_bridge as bridge

KEY = b"k" * 32
SAFE_FOCUS = "квалификация кражи и допустимость доказательств"
AS_OF = date.today() - timedelta(days=1)
NOW = datetime.now(UTC)
PRACTICE_DATE = (date.today() - timedelta(days=30)).isoformat()


# ── Хелперы фикстур ───────────────────────────────────────────────────────


def _task_bytes(task: Any) -> bytes:
    payload = task.model_dump(mode="json")
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _manifest_payload(
    task_id: str, *, content_ref: str | None = "bundle.knowledge.json"
) -> dict[str, Any]:
    return {
        "package_id": "pkg_test_2026-W50",
        "generated_at": NOW.isoformat(),
        "tasks_done": 1,
        "results": [
            {
                "task_id": task_id,
                "norms": [
                    {
                        "ref": "ст. 75 УПК",
                        "status": "changed_after_2026-01-01",
                        "change_date": "2026-01-01",
                    },
                    {
                        "ref": "ст. 12 ГК",
                        "status": "unchanged_since_2026-03-14",
                        "current_edition": {
                            "in_force_from": "2018-10-30",
                            "anchor_hash": "b" * 64,
                        },
                    },
                ],
                "practice": [
                    {
                        "doc_ref": "docs_00001",
                        "title": "Решение по уголовному делу",
                        "court": "Ленинский районный суд",
                        "instance": "первая инстанция",
                        "date": PRACTICE_DATE,
                        "level": "районный",
                        "trust": "official",
                        "articles": ["ст. 75 УПК"],
                        "case_no": "2-123/2026",
                    },
                    {
                        "doc_ref": "docs_00002",
                        "title": "Апелляционное определение по делу",
                        "court": "Ростовский областной суд",
                        "instance": "апелляция",
                        "date": PRACTICE_DATE,
                        "level": "областной",
                        "trust": "aggregator",
                        "articles": ["ст. 12 ГК"],
                        "case_no": "33-456/2026",
                    },
                ],
                "misses": [
                    {
                        "what": "Практика по ст. 99 УК",
                        "reason": "источник не ответил",
                        "suggestion": "ручной поиск",
                    }
                ],
                "captcha_blocked": [{"domain": "sudact.ru", "until": PRACTICE_DATE}],
            }
        ],
        "stats": {"fetched": 3, "new": 1, "duplicates": 1, "rejected": 1},
        "content_ref": content_ref,
    }


def _bundle_payload() -> dict[str, Any]:
    return {
        "package_id": "pkg_test_2026-W50",
        "generated_at": NOW.isoformat(),
        "norms": [
            {
                "ref": "ст. 75 УПК",
                "article": "75",
                "text": "Полный текст статьи 75 УПК.",
                "anchor_hash": "a" * 64,
                "source_url": "https://pravo.gov.ru/proxy/ips/?docbody=1",
            }
        ],
        "practice": [
            {
                "doc_ref": "docs_00001",
                "content_hash": "c" * 64,
                "title": "Решение по уголовному делу",
                "text": "Текст судебного акта для индекса.",
                "source_url": "https://sudact.ru/regular/doc/123/",
                "court": "Ленинский районный суд",
                "instance": "первая инстанция",
                "date": PRACTICE_DATE,
                "level": "районный",
                "trust": "official",
                "articles": ["ст. 75 УПК"],
            }
        ],
        "templates": [],
    }


def _sign_result(exchange: Path, name: str, payload: dict[str, Any]) -> Path:
    path = exchange / "results" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    return bridge.write_signed_payload(path, data, KEY)


def _sign_task(exchange: Path, task: Any) -> Path:
    path = exchange / "tasks" / f"{task.task_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return bridge.write_signed_payload(path, _task_bytes(task), KEY)


class _FakeStore:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def upsert(self, collection: str, embeddings: list[Any]) -> int:
        self.calls.append((collection, len(embeddings)))
        return len(embeddings)


class _FakeEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3] for _ in texts]


# ── Сборка задания ────────────────────────────────────────────────────────


def test_build_task_from_norms_defaults_to_case_mode() -> None:
    task = bridge.build_task(
        [{"ref": "ст. 158 ч.2 УК", "edition_as_of": AS_OF.isoformat()}],
        focus=SAFE_FOCUS,
        as_of=AS_OF,
        now=NOW,
    )

    assert task.mode == "case"
    assert task.no_case_context is True
    assert len(task.norms) == 1
    assert task.norms[0].ref == "ст. 158 ч.2 УК"
    assert task.expires_at - task.created_at <= timedelta(days=7)


def test_build_task_plain_refs_use_as_of_edition() -> None:
    task = bridge.build_task(
        ["ст. 12 ГК", "ст. 75 УПК"], focus=SAFE_FOCUS, as_of=AS_OF, now=NOW
    )

    assert [norm.ref for norm in task.norms] == ["ст. 12 ГК", "ст. 75 УПК"]
    assert task.norms[0].edition_as_of == AS_OF


async def test_build_task_from_card_ids(tmp_path: Path) -> None:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'cards.db').as_posix()}"
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with factory() as session:
        session.add_all(
            [
                CaseCard(
                    id="card_norm",
                    case_id="case_test",
                    type="norm",
                    domain="criminal",
                    title="ст. 158 ч.2 УК",
                    data={"ref": "ст. 158 ч.2 УК"},
                ),
                CaseCard(
                    id="card_argument",
                    case_id="case_test",
                    type="argument",
                    domain="criminal",
                    title="Квалификация неверна",
                    data={"articles": ["ст. 75 УПК"]},
                    links=[{"to": "card_norm_linked", "rel": "based_on"}],
                ),
                CaseCard(
                    id="card_norm_linked",
                    case_id="case_test",
                    type="norm",
                    domain="civil",
                    title="Общие положения",
                    data={"article": "12", "code": "ГК"},
                ),
            ]
        )
        await session.commit()

        refs = await bridge.collect_norms_from_cards(
            session, ["card_norm", "card_argument"], as_of=AS_OF
        )

    await engine.dispose()

    found = dict(refs)
    assert set(found) == {"ст. 158 ч.2 УК", "ст. 75 УПК", "ст. 12 ГК"}
    assert found["ст. 12 ГК"] == AS_OF

    task = bridge.build_task(
        [{"ref": ref, "edition_as_of": edition.isoformat()} for ref, edition in refs],
        focus=SAFE_FOCUS,
        as_of=AS_OF,
        now=NOW,
    )
    assert len(task.norms) == 3


async def test_collect_norms_rejects_missing_card(tmp_path: Path) -> None:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'empty.db').as_posix()}"
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with factory() as session:
        with pytest.raises(bridge.BridgeError):
            await bridge.collect_norms_from_cards(session, ["card_missing"])

    await engine.dispose()


def test_mode_package_requires_package_id() -> None:
    with pytest.raises(bridge.BridgeError):
        bridge.build_task(
            ["ст. 75 УПК"], focus=SAFE_FOCUS, mode="package", as_of=AS_OF, now=NOW
        )

    task = bridge.build_task(
        ["ст. 75 УПК"],
        focus=SAFE_FOCUS,
        mode="package",
        package_id="pkg_week_2026-W50",
        as_of=AS_OF,
        now=NOW,
    )
    assert task.mode == "package"
    assert task.package_id == "pkg_week_2026-W50"


def test_judge_block_uses_only_key_and_public_profile() -> None:
    task = bridge.build_task(
        ["ст. 75 УПК"],
        focus=SAFE_FOCUS,
        judge_key="jg_" + "a" * 16,
        court="СОЮ-61",
        judge_profile_url="https://sudact.ru/regular/judge/JdG123456/",
        as_of=AS_OF,
        now=NOW,
    )

    assert task.judge.judge_key == "jg_" + "a" * 16
    assert task.judge.court_code == "СОЮ-61"


def test_judge_block_requires_profile_url() -> None:
    with pytest.raises(bridge.BridgeError):
        bridge.build_task(
            ["ст. 75 УПК"],
            focus=SAFE_FOCUS,
            judge_key="jg_" + "a" * 16,
            court="СОЮ-61",
            as_of=AS_OF,
            now=NOW,
        )


def test_cli_article_is_added_to_norms(tmp_path: Path) -> None:
    out = tmp_path / "task.json"
    code = bridge.main(
        [
            "build-task",
            "--norms",
            '["ст. 12 ГК"]',
            "--article",
            "ст. 158 ч.2 УК",
            "--focus",
            SAFE_FOCUS,
            "--as-of",
            AS_OF.isoformat(),
            "--out",
            str(out),
        ]
    )

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert len(payload["norms"]) == 2
    assert payload["mode"] == "case"


def test_cli_norms_file_avoids_powershell_quoting(tmp_path: Path) -> None:
    norms_file = tmp_path / "norms.json"
    norms_file.write_text('["ст. 75 УПК"]', encoding="utf-8")
    out = tmp_path / "task.json"
    code = bridge.main(
        [
            "build-task",
            "--norms-file",
            str(norms_file),
            "--focus",
            SAFE_FOCUS,
            "--as-of",
            AS_OF.isoformat(),
            "--out",
            str(out),
        ]
    )

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["norms"][0]["ref"] == "ст. 75 УПК"


# ── Санитайзер: fail-closed ───────────────────────────────────────────────


def test_sanitizer_rejects_person_name_from_dictionary() -> None:
    with pytest.raises(bridge.SanitizerRejectedError):
        bridge.build_task(
            ["ст. 158 ч.2 УК"],
            focus="позиция Иванов Иван Иванович по вменению",
            person_names=("Иванов Иван Иванович",),
            as_of=AS_OF,
            now=NOW,
        )


def test_sanitizer_rejects_initials() -> None:
    with pytest.raises(bridge.SanitizerRejectedError):
        bridge.build_task(
            ["ст. 158 ч.2 УК"], focus="жалоба Иванова И.И. на приговор", as_of=AS_OF, now=NOW
        )


def test_sanitizer_rejects_amount() -> None:
    with pytest.raises(bridge.SanitizerRejectedError):
        bridge.build_task(
            ["ст. 159 УК"], focus="взыскание 150 000 рублей по договору", as_of=AS_OF, now=NOW
        )


def test_sanitizer_rejects_volume_and_sheet() -> None:
    with pytest.raises(bridge.SanitizerRejectedError):
        bridge.build_task(
            ["ст. 159 УК"], focus="ссылка на т. 2, л.д. 45 в обвинении", as_of=AS_OF, now=NOW
        )


def test_case_number_in_focus_is_rejected() -> None:
    with pytest.raises(bridge.BridgeError):
        bridge.build_task(
            ["ст. 159 УК"], focus="обстоятельства дела 2-123/2026", as_of=AS_OF, now=NOW
        )


# ── Подпись, приём, статус ────────────────────────────────────────────────


async def test_send_and_receive_roundtrip(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    task = bridge.build_task(["ст. 75 УПК"], focus=SAFE_FOCUS, as_of=AS_OF, now=NOW)

    task_path = bridge.send_task(exchange, task, KEY)
    assert task_path.is_file()
    assert task_path.with_name(task_path.name + ".sig").is_file()

    _sign_result(exchange, "manifest.json", _manifest_payload(task.task_id))
    _sign_result(exchange, "bundle.knowledge.json", _bundle_payload())

    report = await bridge.receive(exchange, KEY)

    assert report.tasks == [task.task_id]
    assert report.norms_total == 2
    assert report.norms_changed == 1
    assert report.norms_unchanged == 1
    assert report.practice_total == 2
    assert report.practice_official == 1
    assert report.misses_total == 1
    assert report.blocked_total == 1
    assert report.bundles[0].norms == 1
    assert report.bundles[0].practice == 1
    assert report.ingest == []


async def test_receive_rejects_tampered_manifest(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    path = _sign_result(exchange, "manifest.json", _manifest_payload("nt_aaa_20261210"))
    path.write_bytes(path.read_bytes().replace(b'"tasks_done": 1', b'"tasks_done": 2'))

    with pytest.raises(bridge.ExchangeError):
        await bridge.receive(exchange, KEY)


async def test_receive_rejects_wrong_key(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    _sign_result(exchange, "manifest.json", _manifest_payload("nt_aaa_20261210"))

    with pytest.raises(bridge.ExchangeError):
        await bridge.receive(exchange, b"m" * 32)


async def test_receive_without_manifests_is_error(tmp_path: Path) -> None:
    with pytest.raises(bridge.BridgeError):
        await bridge.receive(tmp_path / "exchange", KEY)


def test_status_reports_each_file(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    task = bridge.build_task(["ст. 75 УПК"], focus=SAFE_FOCUS, as_of=AS_OF, now=NOW)
    _sign_task(exchange, task)
    manifest = _sign_result(exchange, "manifest.json", _manifest_payload(task.task_id))
    _sign_result(exchange, "bundle.knowledge.json", _bundle_payload())
    manifest.write_bytes(
        manifest.read_bytes().replace(b'"tasks_done": 1', b'"tasks_done": 2')
    )

    report = bridge.status(exchange, KEY)

    assert len(report.tasks) == 1
    assert report.tasks[0].ok is True
    assert len(report.results) == 1
    assert report.results[0].ok is False
    assert len(report.bundles) == 1
    assert report.bundles[0].ok is True
    assert report.verified == 2
    assert report.broken == 1


# ── Ингест в RAG ──────────────────────────────────────────────────────────


async def test_ingest_passes_texts_to_injected_store(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    _sign_result(exchange, "bundle.knowledge.json", _bundle_payload())
    bundle = bridge.read_bundle(exchange / "results" / "bundle.knowledge.json", KEY)

    store = _FakeStore()
    report = await bridge.ingest_bundle(bundle, store=store, embedder=_FakeEmbedder())

    assert report.status == "ingested"
    assert report.norms == 1
    assert report.practice == 1
    assert report.documents == 2
    assert {name for name, _count in store.calls} == {"legal_laws", "legal_cases"}


async def test_ingest_is_skipped_without_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange = tmp_path / "exchange"
    _sign_result(exchange, "bundle.knowledge.json", _bundle_payload())
    bundle = bridge.read_bundle(exchange / "results" / "bundle.knowledge.json", KEY)

    monkeypatch.setattr(
        bridge, "_resolve_ingest_backends", lambda: (None, None, "нет хранилища")
    )
    report = await bridge.ingest_bundle(bundle)

    assert report.status == "skipped"
    assert "нет хранилища" in report.reason


async def test_ingest_option_reports_bundle_texts(tmp_path: Path) -> None:
    exchange = tmp_path / "exchange"
    task = bridge.build_task(["ст. 75 УПК"], focus=SAFE_FOCUS, as_of=AS_OF, now=NOW)
    _sign_result(exchange, "manifest.json", _manifest_payload(task.task_id))
    _sign_result(exchange, "bundle.knowledge.json", _bundle_payload())

    store = _FakeStore()
    report = await bridge.receive(
        exchange, KEY, ingest=True, store=store, embedder=_FakeEmbedder()
    )

    assert len(report.ingest) == 1
    assert report.ingest[0].status == "ingested"
    assert report.ingest[0].norms == 1
    assert report.ingest[0].practice == 1
