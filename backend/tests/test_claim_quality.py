"""Тесты метрики автозаполнения требований по исковым документам."""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SCRIPTS = BACKEND / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import claim_quality  # noqa: E402

from app.agents.evidence_pack import EvidenceItem, EvidencePack  # noqa: E402
from app.drafting.requirements import extract_requirements  # noqa: E402


def _write_claim_case(tmp_path: Path, doc_text: str, gold_rows: list[dict]) -> tuple[Path, Path]:
    """Создать минимальный gold/case с одним исковым документом."""
    gold_dir = tmp_path / "gold"
    case_dir = gold_dir / "case-1"
    source_dir = case_dir / "source"
    source_dir.mkdir(parents=True)
    (source_dir / "иск.txt").write_text(doc_text, encoding="utf-8")
    with (case_dir / "gold.jsonl").open("w", encoding="utf-8") as handle:
        for row in gold_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return gold_dir, case_dir


def test_requirements_bucket_recall_full(tmp_path: Path) -> None:
    """Документ с требованием даёт recall 1.0 по корзине требований."""
    gold_dir, case_dir = _write_claim_case(
        tmp_path,
        "Прошу взыскать задолженность 5000 руб.",
        [
            {
                "fact_type": "задолженность",
                "amount": 5000,
                "span": {"source_id": "иск.txt"},
            }
        ],
    )

    report = claim_quality.evaluate_case(gold_dir, case_dir)

    assert report["recall"] == 1.0
    assert report["buckets"]["требования"]["recall"] == 1.0
    assert report["buckets"]["требования"]["claim_total"] == 1


def test_duty_bucket_not_in_requirements() -> None:
    """Госпошлина попадает в свою корзину, а не в требования."""
    bucket = claim_quality.classify_quote("Госпошлина 400 руб.")

    assert bucket == "госпошлина"
    assert bucket != "требования"


def test_aggregate_bucket() -> None:
    """Агрегат «цена иска» классифицируется в корзину агрегатов."""
    bucket = claim_quality.classify_quote("Цена иска составляет 100000 руб.")

    assert bucket == "агрегаты"


def test_import_script_via_sys_path() -> None:
    """Скрипт импортируется через sys.path и экспортирует основные функции."""
    assert hasattr(claim_quality, "build_report")
    assert hasattr(claim_quality, "evaluate_case")
    assert hasattr(claim_quality, "compute_metrics")


def test_case_without_amounts_returns_zero_without_exception() -> None:
    """Случай без сумм не падает и возвращает нулевые метрики."""
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text="Прошу признать право собственности на имущество.",
                source_document="isk.txt",
                source_type="иск",
                order=0,
            )
        ]
    )
    money, _others, _unrecognised = extract_requirements(pack)
    claim_kopecks = [
        total
        for claim in money
        if (total := claim_quality.claim_kopecks_total(claim)) is not None
    ]
    metrics = claim_quality.compute_metrics([], claim_kopecks)

    assert metrics["recall"] == 0.0
    assert metrics["precision"] == 0.0
