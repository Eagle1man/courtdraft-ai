"""Детерминированные тесты покрытия норм на синтетическом корпусе.

Фикстура не читает artifacts/ и не зависит от локального корпуса.
Данные заведомо синтетические: тексты — заглушки, идентификаторы норм
(ГК/ГПК/НК/СК и номера статей) соответствуют пилотному набору из ТЗ.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import AppEnv, Settings
from app.verification.engine import IssueType, verify_draft
from app.verification.laws import LawRegistry
from scripts.law_coverage import CRITICAL_NORMS, build_index, build_report, load_corpus, norm_status

# Явно синтетические данные: не тексты реальных норм, а маркеры для теста.
SYNTHETIC_TEXT = "Синтетический тестовый фрагмент, не является текстом закона."
SYNTHETIC_SOURCE_URL = "https://example.test/laws/synthetic"


def _row(
    code: str,
    article: str,
    *,
    edition: str = "Синтетическая редакция (тестовая фикстура)",
    source_url: str = SYNTHETIC_SOURCE_URL,
    text: str = SYNTHETIC_TEXT,
) -> dict[str, object]:
    return {
        "id": f"synthetic-{code}-{article}",
        "code": code,
        "article": article,
        "title": f"Синтетическая статья {article}",
        "edition": edition,
        "effective_from": "2020-01-01",
        "effective_to": None,
        "part": "",
        "text": text,
        "source_url": source_url,
        "source": {"file": "synthetic.jsonl", "locator": "line:1", "sha256": "synthetic"},
    }


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> Path:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


def _pack() -> EvidencePack:
    pack = EvidencePack(case_number="SYNTH-001")
    pack.items.append(
        EvidenceItem(
            category="claims",
            text="Синтетический материал дела для проверки ссылок на нормы.",
            source_document="01_claim.txt",
            source_type="CLAIM",
            order=1,
        )
    )
    return pack


def _draft(citing_text: str) -> DraftResult:
    return DraftResult(
        case_number="SYNTH-001",
        sections=[
            SectionDraft(
                key="motive",
                name="Мотивировочная часть",
                text=citing_text,
                is_mock=False,
            )
        ],
    )


def _settings(
    *,
    laws_dir: Path,
    corpus_path: Path,
    registry_path: Path | None = None,
) -> Settings:
    return Settings(
        app_env=AppEnv.DEVELOPMENT,
        laws_dir=laws_dir,
        laws_corpus_path=corpus_path,
        law_editions_registry_path=registry_path or (laws_dir / "no-registry.json"),
    )


def test_registry_finds_gk_809_810_from_synthetic_corpus(tmp_path: Path) -> None:
    """Поиск по синтетическому корпусу находит ГК 809/810 и даёт запись с источником."""
    corpus = _write_jsonl(
        tmp_path / "laws.jsonl",
        [_row("ГК", "809"), _row("ГК", "810")],
    )
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()

    registry = LawRegistry.load(laws_dir, corpus_path=corpus)

    assert registry.contains("ГК", "809")
    assert registry.contains("ГК", "810")
    # У нормы из корпуса есть заголовок/редакция (синтетические), то есть запись загружена.
    assert registry.norms["ГК"]["809"].title == "Синтетическая статья 809"
    assert "Синтетическая редакция" in registry.norms["ГК"]["809"].edition

    # Отчёт покрытия тоже видит запись и хранит источник (без текста нормы).
    rows, warnings = load_corpus(corpus)
    assert warnings == []
    report = build_report(rows, [], corpus)
    index = build_index(rows)
    for article in ("809", "810"):
        status = norm_status(index, "ГК", article)
        assert status["present"] is True
        assert status["editions"][0]["source_url"] == SYNTHETIC_SOURCE_URL
        assert status["editions"][0]["id"] == f"synthetic-ГК-{article}"
    # В критическом отчёте (код "ГК РФ" нормализуется к тому же ключу) нормы тоже покрыты.
    gk = {item["article"]: item for item in report["critical"]["ГК РФ"]}
    assert gk["809"]["present"] is True
    assert gk["810"]["present"] is True


def test_missing_article_returns_law_not_found(tmp_path: Path) -> None:
    """Отсутствующая статья даёт LAW_NOT_FOUND (а не «найдено»)."""
    corpus = _write_jsonl(tmp_path / "laws.jsonl", [_row("ГК", "809")])
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()
    settings = _settings(laws_dir=laws_dir, corpus_path=corpus)

    registry = LawRegistry.load(laws_dir, corpus_path=corpus)
    assert not registry.contains("ГК", "99999")
    assert "отсутствует" in registry.missing("ГК", "99999").lower()

    report = verify_draft(
        _draft("Истец ссылается на ст. 99999 ГК РФ как на основание."),
        _pack(),
        settings=settings,
    )
    types = {issue.type for issue in report.issues}
    assert IssueType.LAW_NOT_FOUND in types
    assert IssueType.NORM_EDITION_UNVERIFIED not in types


def test_unverified_edition_returns_norm_edition_unverified(tmp_path: Path) -> None:
    """Неподтверждённая редакция из корпуса -> NORM_EDITION_UNVERIFIED, не LAW_NOT_FOUND."""
    # Маркер "требует проверки" делает запись неподтверждённой (см. _edition_is_verified).
    corpus = _write_jsonl(
        tmp_path / "laws.jsonl",
        [
            _row(
                "ГК",
                "809",
                edition="Синтетическая выгрузка, требует проверки (тестовая фикстура)",
            )
        ],
    )
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()
    empty_registry = tmp_path / "empty_registry.json"
    empty_registry.write_text('{"schema_version": 1, "entries": []}', encoding="utf-8")
    settings = _settings(laws_dir=laws_dir, corpus_path=corpus, registry_path=empty_registry)

    registry = LawRegistry.load(
        laws_dir, corpus_path=corpus, editions_registry_path=empty_registry
    )
    norm = registry.norms["ГК"]["809"]
    assert norm.edition_verified is False

    report = verify_draft(
        _draft("Проценты по займу начислены по ст. 809 ГК РФ."),
        _pack(),
        settings=settings,
    )
    types = {issue.type for issue in report.issues}
    assert IssueType.NORM_EDITION_UNVERIFIED in types
    assert IssueType.LAW_NOT_FOUND not in types


def test_pilot_norm_coverage_counted_and_missing_is_gap(tmp_path: Path) -> None:
    """Пилотные нормы считаются покрытыми; отсутствие нормы отражается как gap."""
    # Пилотный набор из задачи (идентификаторы норм; тексты синтетические).
    pilot = {
        "ГК": ["807", "809", "810", "333", "395"],
        "ГПК": ["131", "132", "333", "395"],
        "НК": ["333.19"],
        "СК": ["34", "38", "39", "80", "81", "119"],
    }
    rows: list[dict[str, object]] = []
    for code, articles in pilot.items():
        for article in articles:
            rows.append(_row(code, article))

    # Явно убираем одну норму: она должна стать непокрытой (не «выдумываться»).
    rows = [r for r in rows if not (r["code"] == "ГК" and r["article"] == "809")]
    corpus = _write_jsonl(tmp_path / "laws.jsonl", rows)
    laws_dir = tmp_path / "laws"
    laws_dir.mkdir()

    loaded_rows, warnings = load_corpus(corpus)
    assert warnings == []
    index = build_index(loaded_rows)

    # Каждая пилотная норма, кроме удалённой, присутствует с источником.
    for code, articles in pilot.items():
        for article in articles:
            status = norm_status(index, code, article)
            if code == "ГК" and article == "809":
                assert status["present"] is False
                assert status["editions"] == []
            else:
                assert status["present"] is True, f"{code} {article} должен быть в корпусе"
                assert status["has_text"] is True
                assert status["editions"][0]["source_url"] == SYNTHETIC_SOURCE_URL

    # Для критического отчёта (его словарь шире пилота) проверяем тот же принцип:
    # берём полный критический набор, удаляем одну норму — получаем ровно этот gap.
    critical_rows = [_row(code, article) for code, arts in CRITICAL_NORMS.items() for article in arts]
    critical_rows = [r for r in critical_rows if not (r["code"] == "ГК РФ" and r["article"] == "333")]
    critical_corpus = _write_jsonl(tmp_path / "critical.jsonl", critical_rows)
    report = build_report(*load_corpus(critical_corpus), critical_corpus)
    assert {"code": "ГК РФ", "article": "333"} in report["gaps"]
    assert report["covered_count"] == report["critical_total"] - 1
    # Удалённая норма не «появляется» в отчёте как покрытая.
    gk = {item["article"]: item for item in report["critical"]["ГК РФ"]}
    assert gk["333"]["present"] is False
    assert gk["395"]["present"] is True

    # Реестр тоже видит пилотные нормы (включая НК/СК, которых нет в CRITICAL_NORMS).
    registry = LawRegistry.load(laws_dir, corpus_path=corpus)
    assert registry.contains("НК", "333.19")
    assert registry.contains("СК", "81")
    assert not registry.contains("ГК", "809")
