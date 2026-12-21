"""Регрессионный бенчмарк извлечения денежных требований (requirements parser).

Фикстура: tests/fixtures/requirements_benchmark.json — 21 требование по 10 делам,
фрагменты взяты из data/gold/source (REQUIREMENTS_BENCHMARK.md).
Тест НЕ читает data/gold в рантайме и не зависит от внешних данных.

Пороги (зафиксированы по достигнутому результату бенчмарка):
- recall >= 0.85
- precision >= 0.85
- grounded == 1.0 (каждая извлечённая сумма с amount!=None присутствует в тексте фрагмента)
"""
from __future__ import annotations

import json
from pathlib import Path

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements

FIXTURE = Path(__file__).parent / "fixtures" / "requirements_benchmark.json"

# Пороги не занижать под фактический результат: если стало хуже — тест должен падать.
MIN_RECALL = 0.85
MIN_PRECISION = 0.85


def _kopecks_total(amount: int | None, kopecks: int | None) -> int | None:
    if amount is None:
        return None
    return int(amount) * 100 + int(kopecks or 0)


def _amount_in_text(total_kopecks: int, text: str) -> bool:
    """Проверка, что сумма реально присутствует в тексте фрагмента."""
    whole = total_kopecks // 100
    kop = total_kopecks % 100
    # Основная форма: "6633 руб. 89 коп" / "5 819 руб. 55 коп" / "15400рублей"
    whole_str = str(whole)
    spaced = f"{whole:,}".replace(",", " ")
    nbsp_spaced = f"{whole:,}".replace(",", "\u00a0")
    candidates = {whole_str, spaced, nbsp_spaced}
    # Для сумм без копеек допускаем "90 000" рядом с руб/коп контекстом в тексте
    for cand in candidates:
        if cand not in text:
            continue
        if kop == 0:
            return True
        # копейки могут быть "89 коп", "89коп", ".89"
        for kfmt in (f"{kop:02d}", str(kop)):
            if f"{cand}" in text and kfmt in text:
                # грубая, но честная проверка: обе части есть в том же фрагменте
                return True
    # Десятичная форма "312.81" / "312,81"
    if kop:
        dec_dot = f"{whole}.{kop:02d}"
        dec_comma = f"{whole},{kop:02d}"
        if dec_dot in text or dec_comma in text:
            return True
    return False


def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _evaluate() -> dict:
    fixture = _load_fixture()
    tp = 0
    fp = 0
    fn = 0
    grounded_ok = 0
    grounded_total = 0
    per_case: list[dict] = []

    for case in fixture["cases"]:
        items: list[EvidenceItem] = []
        for i, fr in enumerate(case["fragments"]):
            items.append(
                EvidenceItem(
                    category="claims",
                    text=fr["text"],
                    source_document=fr["doc_name"],
                    source_type="иск",
                    order=i,
                )
            )
        pack = EvidencePack(items=items)
        money, _others, _unrecognised = extract_requirements(pack)

        # Только денежные извлечения с суммой (amount != None).
        extracted: list[dict] = []
        for claim in money:
            total = _kopecks_total(claim.amount, claim.kopecks)
            if total is None:
                continue
            extracted.append(
                {
                    "total_kopecks": total,
                    "amount": claim.amount,
                    "kopecks": claim.kopecks,
                    "basis": claim.basis,
                    "source": claim.source,
                }
            )

        expected = [
            e["amount_rub"] * 100 + e.get("kopecks", 0) for e in case["expected"]
        ]

        # Мультимножественное сопоставление по сумме в копейках (как в бенчмарке).
        remaining = list(expected)
        case_tp = 0
        case_fp = 0
        for item in extracted:
            if item["total_kopecks"] in remaining:
                remaining.remove(item["total_kopecks"])
                case_tp += 1
            else:
                case_fp += 1
        case_fn = len(remaining)

        # Grounded: каждая извлечённая сумма с amount!=None должна быть в тексте фрагментов.
        case_text = "\n".join(fr["text"] for fr in case["fragments"])
        case_grounded_ok = 0
        for item in extracted:
            grounded_total_inc = 1
            grounded_total += grounded_total_inc
            if _amount_in_text(item["total_kopecks"], case_text):
                grounded_ok += 1
                case_grounded_ok += 1

        tp += case_tp
        fp += case_fp
        fn += case_fn
        per_case.append(
            {
                "case_id": case["case_id"],
                "expected": expected,
                "extracted": [x["total_kopecks"] for x in extracted],
                "tp": case_tp,
                "fp": case_fp,
                "fn": case_fn,
                "grounded": f"{case_grounded_ok}/{len(extracted)}",
            }
        )

    recall = tp / (tp + fn) if (tp + fn) else 0.0
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    grounded = grounded_ok / grounded_total if grounded_total else 1.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall": recall,
        "precision": precision,
        "grounded": grounded,
        "grounded_ok": grounded_ok,
        "grounded_total": grounded_total,
        "per_case": per_case,
    }


def test_requirements_benchmark_metrics() -> None:
    """Бенчмарк 21 требования / 10 дел: recall/precision/grounded не деградируют."""
    result = _evaluate()

    # Диагностика в выводе pytest (-vv) при падении/прохождении.
    lines = [
        (
            f"TOTAL tp={result['tp']} fp={result['fp']} fn={result['fn']} "
            f"recall={result['recall']:.4f} precision={result['precision']:.4f} "
            f"grounded={result['grounded_ok']}/{result['grounded_total']}"
        )
    ]
    for case in result["per_case"]:
        lines.append(
            f"{case['case_id']}: tp={case['tp']} fp={case['fp']} fn={case['fn']} "
            f"grounded={case['grounded']} expected={case['expected']} extracted={case['extracted']}"
        )
    report = "\n".join(lines)

    assert result["grounded"] == 1.0, (
        "Grounded != 1.0: извлечена сумма, которой нет в тексте фрагмента.\n" + report
    )
    assert result["recall"] >= MIN_RECALL, (
        f"Recall {result['recall']:.4f} < {MIN_RECALL:.2f} (регрессия извлечения требований).\n"
        + report
    )
    assert result["precision"] >= MIN_PRECISION, (
        f"Precision {result['precision']:.4f} < {MIN_PRECISION:.2f} (регрессия ложных требований).\n"
        + report
    )


def test_requirements_benchmark_fixture_is_self_contained() -> None:
    """Фикстура существует и содержит ровно 21 требование по 10 делам."""
    fixture = _load_fixture()
    assert fixture["meta"]["source"].startswith("analysis/REQUIREMENTS_BENCHMARK.md")
    assert len(fixture["cases"]) == 10
    total = sum(len(c["expected"]) for c in fixture["cases"])
    assert total == 21
    # Тест не зависит от data/gold в рантайме: проверяем, что тексты встроены.
    for case in fixture["cases"]:
        assert case["fragments"], case["case_id"]
        for frag in case["fragments"]:
            assert frag["text"].strip()
            assert frag["doc_name"]
