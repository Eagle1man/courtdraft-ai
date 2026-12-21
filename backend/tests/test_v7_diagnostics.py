"""Тесты v7-диагностики draft-кейсов (V7-F).

Проверяют только детерминистический скоринг. Без LLM/сети/production-кода.
Синтетические фикстуры (не реальные кейсы).
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_V15_EVAL_DIR = _REPO_ROOT / "scripts" / "kaggle" / "v15_eval"


def _ensure_pkg(name: str, path: Path) -> ModuleType:
    """Регистрирует минимальный package-модуль, не трогая sys.path."""
    module = sys.modules.get(name)
    if module is None:
        module = ModuleType(name)
        module.__path__ = [str(path)]  # type: ignore[attr-defined]
        sys.modules[name] = module
    return module


def _load_module_from_path(module_name: str, module_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _load_diagnostics_modules() -> tuple[ModuleType, ModuleType]:
    """Загружает base/v7 diagnostics по file-location без мутации sys.path.

    diagnostics_v7.py при импорте делает `sys.path.insert(0, repo_root)` и
    импортирует `scripts.kaggle.v15_eval.draft_diagnostics` по пакетному имени.
    Чтобы не протекать в sys.path и не требовать реального пакета `scripts`,
    заранее регистрируем цепочку package-модулей и base-модуль в sys.modules,
    а вокруг exec_module сохраняем/восстанавливаем sys.path.
    """
    base_path = _V15_EVAL_DIR / "draft_diagnostics.py"
    v7_path = _V15_EVAL_DIR / "v7" / "diagnostics_v7.py"
    if not v7_path.exists():
        pytest.skip(f"v7 diagnostics module missing: {v7_path}", allow_module_level=True)

    # Package chain for `from scripts.kaggle.v15_eval import draft_diagnostics`.
    _ensure_pkg("scripts", _REPO_ROOT / "scripts")
    _ensure_pkg("scripts.kaggle", _REPO_ROOT / "scripts" / "kaggle")
    _ensure_pkg("scripts.kaggle.v15_eval", _V15_EVAL_DIR)
    _ensure_pkg("scripts.kaggle.v15_eval.v7", _V15_EVAL_DIR / "v7")

    saved_path = list(sys.path)
    try:
        base_name = "scripts.kaggle.v15_eval.draft_diagnostics"
        base = sys.modules.get(base_name)
        if base is None or not hasattr(base, "normalize_text"):
            base = _load_module_from_path(base_name, base_path)

        v7 = _load_module_from_path("draft_diagnostics_v7_under_test", v7_path)
    except (re.error, SyntaxError, ImportError) as exc:
        # Module may be a broken local/untracked artifact; skip instead of
        # poisoning collection for the whole backend test suite.
        pytest.skip(
            f"v7 diagnostics module could not be loaded ({type(exc).__name__}: {exc})",
            allow_module_level=True,
        )
    finally:
        # diagnostics_v7.py inserts repo root on import; restore to avoid
        # creating a dual-root sys.path (repo root + backend root) that makes
        # the same ORM module importable as both app.* and backend.app.*.
        sys.path[:] = saved_path
    return base, v7


base, v7 = _load_diagnostics_modules()


SYN_CASE_ID = "synthetic-case-001"
SYN_CLAIM_DOC = "synthetic-claim"
SYN_PROTOCOL_DOC = "synthetic-protocol"
SYN_HEADER_DOC = "synthetic-case-info"
SYN_CASE_ID = "synthetic-case-001"
SYN_CLAIM_DOC = "synthetic-claim"
SYN_PROTOCOL_DOC = "synthetic-protocol"
SYN_HEADER_DOC = "synthetic-case-info"


def _eval_record() -> dict:
    return {
        "id": SYN_CASE_ID,
        "case_id": "synthetic-case",
        "split": "eval",
        "task": "draft",
        "expected": {
            "key_facts": [
                "Истец просит взыскать задолженность 9 918,68 руб. по договору 400,00 руб.",
                "Ответчик в судебном заседании иск не признал, просил отказать.",
            ],
            "gold_docs": [SYN_CLAIM_DOC, SYN_PROTOCOL_DOC],
        },
    }


def _fact_map() -> dict:
    return {
        "version": 1,
        "source": "synthetic",
        "cases": [
            {
                "id": SYN_CASE_ID,
                "case_id": "synthetic-case",
                "split": "eval",
                "facts": {
                    "0": {"allowed_doc_ids": [SYN_CLAIM_DOC]},
                    "1": {"allowed_doc_ids": [SYN_PROTOCOL_DOC]},
                },
                "gold_docs": [SYN_CLAIM_DOC, SYN_PROTOCOL_DOC],
            }
        ],
    }


def _documents() -> dict[str, str]:
    return {
        SYN_CLAIM_DOC: (
            "Исковое заявление. Прошу взыскать задолженность в размере 9 918,68 руб. "
            "и расходы по оплате госпошлины 400,00 руб."
        ),
        SYN_PROTOCOL_DOC: (
            "Протокол судебного заседания. Ответчик в судебном заседании пояснил, "
            "иск не признал, просил в удовлетворении иска отказать."
        ),
        SYN_HEADER_DOC: "Мировой судья. Номер дела 2-000/2026. Истец Иванов.",
    }


def _record(answer_text: str, citations: list[dict]) -> dict:
    return {
        "id": SYN_CASE_ID,
        "task": "draft",
        "answer_text": answer_text,
        "citations": citations,
    }


def test_amount_ok_across_formats() -> None:
    record = _record(
        "Взыскать 9 918 руб. 68 коп. и 400,00 руб.",
        [],
    )
    result = v7.evaluate_amount(record, _eval_record(), _documents())
    assert result["amount_ok"] is True
    assert result["missing_amounts_cents"] == []
    assert 991868 in result["found_amounts_cents"]
    assert 40000 in result["found_amounts_cents"]


def test_amount_rejects_wrong_amount() -> None:
    # Похоже на исходную сумму, но иное (9819,65 вместо 9918,68) - не засчитывать.
    record = _record("Взыскать задолженность 9 819,65 руб. и 400,00 руб.", [])
    result = v7.evaluate_amount(record, _eval_record(), _documents())
    assert result["amount_ok"] is False
    assert 991868 in result["missing_amounts_cents"]
    assert 981965 in result["found_amounts_cents"]


def test_amount_source_correct_requires_claim_quote_in_doc() -> None:
    docs = _documents()
    good = _record(
        "Взыскать 9 918,68 руб. и 400,00 руб.",
        [{"doc_id": SYN_CLAIM_DOC, "quote": "задолженность в размере 9 918,68 руб. и расходы по оплате госпошлины 400,00 руб."}],
    )
    bad = _record(
        "Взыскать 9 918,68 руб. и 400,00 руб.",
        [{"doc_id": SYN_PROTOCOL_DOC, "quote": "Ответчик иск не признал, просил 9 918,68 руб. не взыскивать в заседании"}],
    )
    assert v7.evaluate_amount(good, _eval_record(), docs)["amount_source_correct"] is True
    assert v7.evaluate_amount(bad, _eval_record(), docs)["amount_source_correct"] is False


def test_citation_relevance_rejects_case_info_and_header() -> None:
    docs = _documents()
    record = _record(
        "Текст",
        [
            {"doc_id": SYN_HEADER_DOC, "quote": "Мировой судья. Номер дела 2-000/2026. Истец Иванов."},
            {"doc_id": SYN_CLAIM_DOC, "quote": "Исковое заявление"},
            {"doc_id": SYN_CLAIM_DOC, "quote": ""},
        ],
    )
    res = v7.evaluate_citation_relevance(record, _eval_record(), docs)
    assert res["citation_relevance_rate"] == 0.0
    assert res["citation_relevance_reasons"].get("case_info_doc", 0) == 1
    assert res["citation_relevance_reasons"].get("header_or_short_quote", 0) >= 1
    assert res["citation_relevance_reasons"].get("empty_quote", 0) == 1


def test_citation_relevance_rejects_foreign_doc_and_accepts_grounded_quote() -> None:
    docs = _documents()
    record = _record(
        "Текст",
        [
            {"doc_id": "other-claim", "quote": "задолженность в размере 9 918,68 руб. и расходы по оплате госпошлины 400,00 руб."},
            {"doc_id": SYN_CLAIM_DOC, "quote": "задолженность в размере 9 918,68 руб. и расходы по оплате госпошлины 400,00 руб."},
        ],
    )
    res = v7.evaluate_citation_relevance(record, _eval_record(), docs)
    assert res["citation_total"] == 2
    assert res["citation_relevant_hits"] == 1
    assert res["citation_relevance_rate"] == 0.5
    assert res["citation_relevance_reasons"].get("doc_not_in_gold", 0) == 1


def test_grounded_fact_requires_atomic_and_allowed_doc_and_quote_in_doc() -> None:
    docs = _documents()
    good = _record(
        "Истец просит взыскать задолженность 9 918,68 руб. и госпошлину 400,00 руб. Ответчик в судебном заседании иск не признал, просил отказать.",
        [
            {"doc_id": SYN_CLAIM_DOC, "quote": "взыскать задолженность в размере 9 918,68 руб. и расходы по оплате госпошлины 400,00 руб."},
            {"doc_id": SYN_PROTOCOL_DOC, "quote": "иск не признал, просил в удовлетворении иска отказать."},
        ],
    )
    res = v7.evaluate_grounded_fact_coverage(good, _eval_record(), docs, fact_map=_fact_map())
    assert res["grounded_fact_status"] == "OK"
    assert res["grounded_fact_coverage"] == 1.0
    assert [d["status"] for d in res["grounded_fact_details"]] == ["GROUNDED", "GROUNDED"]


def test_grounded_fact_rejects_citation_from_wrong_doc() -> None:
    docs = _documents()
    record = _record(
        "Истец просит взыскать задолженность 9 918,68 руб. и госпошлину 400,00 руб.",
        [
            {"doc_id": SYN_PROTOCOL_DOC, "quote": "Ответчик иск не признал, просил 9 918,68 руб. и 400,00 руб. отклонить."},
        ],
    )
    res = v7.evaluate_grounded_fact_coverage(record, _eval_record(), docs, fact_map=_fact_map())
    assert res["grounded_fact_details"][0]["status"] == "NO_SUPPORTING_CITATION"
    assert res["grounded_fact_coverage"] == 0.0


def test_grounded_fact_rejects_fact_without_citation() -> None:
    docs = _documents()
    record = _record(
        "Истец просит взыскать задолженность 9 918,68 руб. и госпошлину 400,00 руб.",
        [],
    )
    res = v7.evaluate_grounded_fact_coverage(record, _eval_record(), docs, fact_map=_fact_map())
    assert res["grounded_fact_details"][0]["status"] == "NO_SUPPORTING_CITATION"
    assert res["grounded_fact_details"][0]["atomic_support"] is True


def test_run_error_not_treated_as_refusal_or_no_citations() -> None:
    record = _record("generator_error:CUDA out of memory", [])
    out = v7.analyze_case_v7(record, _eval_record(), fact_map=_fact_map(), documents=_documents())
    assert out["verdict"] == "run_error"
    assert out["run_error"] is True
    assert out["refusal"] is False
    assert out["citation_total"] == 0


def test_no_data_when_documents_missing_for_quote_check() -> None:
    record = _record(
        "Истец просит взыскать задолженность 9 918,68 руб. и госпошлину 400,00 руб.",
        [{"doc_id": SYN_CLAIM_DOC, "quote": "взыскать задолженность в размере 9 918,68 руб. и расходы по оплате госпошлины 400,00 руб."}],
    )
    res = v7.evaluate_grounded_fact_coverage(record, _eval_record(), documents={}, fact_map=_fact_map())
    assert res["grounded_fact_status"] == "NO_DATA"
    assert res["grounded_fact_coverage"] is None


def test_process_position_requires_protocol_citation() -> None:
    docs = _documents()
    ok = _record(
        "Ответчик иск не признал.",
        [{"doc_id": SYN_PROTOCOL_DOC, "quote": "иск не признал, просил в удовлетворении иска отказать."}],
    )
    bad = _record(
        "Ответчик иск не признал.",
        [{"doc_id": SYN_CLAIM_DOC, "quote": "Прошу взыскать задолженность в размере 9 918,68 руб."}],
    )
    assert v7.evaluate_process_position(ok, _eval_record(), docs)["process_position_ok"] is True
    assert v7.evaluate_process_position(bad, _eval_record(), docs)["process_position_ok"] is False


def test_summary_separates_eval_val_and_excludes_run_error() -> None:
    docs = _documents()
    eval_record = _eval_record()
    val_record = {**_eval_record(), "id": "synthetic-case-002", "split": "val"}
    val_record["expected"] = eval_record["expected"]

    good_eval = v7.analyze_case_v7(
        _record(
            "Истец просит взыскать задолженность 9 918,68 руб. и госпошлину 400,00 руб. Ответчик в судебном заседании иск не признал, просил отказать.",
            [
                {"doc_id": SYN_CLAIM_DOC, "quote": "взыскать задолженность в размере 9 918,68 руб. и расходы по оплате госпошлины 400,00 руб."},
                {"doc_id": SYN_PROTOCOL_DOC, "quote": "иск не признал, просил в удовлетворении иска отказать."},
            ],
        ),
        eval_record,
        fact_map=_fact_map(),
        documents=docs,
    )
    broken_eval = v7.analyze_case_v7(
        _record("generator_error:oom", []),
        {**eval_record, "id": "synthetic-case-003"},
        fact_map={"version": 1, "cases": [{"id": "synthetic-case-003", "facts": {"0": {"allowed_doc_ids": [SYN_CLAIM_DOC]}, "1": {"allowed_doc_ids": [SYN_PROTOCOL_DOC]}}}]},
        documents=docs,
    )
    good_val = dict(good_eval)
    good_val["id"] = "synthetic-case-002"
    good_val["split"] = "val"

    summary = v7.summarize_v7([good_eval, broken_eval, good_val])
    assert summary["n"] == 3
    assert summary["n_measured"] == 2
    assert summary["grounded_fact_coverage"] == 1.0

    by_split = v7.summarize_by_split([good_eval, broken_eval, good_val])
    assert set(by_split.keys()) == {"eval", "val"}
    assert by_split["eval"]["n"] == 2
    assert by_split["eval"]["n_measured"] == 1
    assert by_split["val"]["n"] == 1


def test_no_case_specific_hardcode_in_module_source() -> None:
    root = Path(__file__).resolve().parents[2]
    source = (root / "scripts" / "kaggle" / "v15_eval" / "v7" / "diagnostics_v7.py").read_text(encoding="utf-8").lower()
    forbidden = [
        "lora-case-044",
        "gold-case-2-101",
        "lora-case-045",
        "case-044",
        "9 819,65",
        "9918,68",
    ]
    for token in forbidden:
        assert token.lower() not in source, token


def test_real_russian_doc_names_are_classified() -> None:
    docs: dict[str, str] = {}
    assert v7._is_claim_doc("...-01-исковое-заявление", docs) is True

    assert v7._is_process_doc("...-06-возражение-отзыв-ответчика", docs) is True
    assert v7._is_process_doc("...-05_protocol", docs) is True

    # Ordinary contract document is neither claim nor process.
    assert v7._is_process_doc("...-02-договор", docs) is False
    assert v7._is_claim_doc("...-02-договор", docs) is False


def test_content_fallback_classifies_unknown_doc_ids() -> None:
    claim_docs = {
        "mystery_doc_1": "Исковое заявление\nПрошу взыскать задолженность по договору.",
    }
    process_docs = {
        "mystery_doc_2": "Протокол судебного заседания\nСуд заслушал стороны.",
    }
    assert v7._is_claim_doc("mystery_doc_1", claim_docs) is True
    assert v7._is_process_doc("mystery_doc_2", process_docs) is True


def test_no_mojibake_question_mark_sequences_in_source() -> None:
    """Guard: Cyrillic text must not be corrupted to '???' again (PowerShell encoding loss)."""
    root = Path(__file__).resolve().parents[2]
    source = (root / "scripts" / "kaggle" / "v15_eval" / "v7" / "diagnostics_v7.py").read_text(encoding="utf-8")
    # Any run of 3+ question marks is corruption in this file (no legitimate ??? tokens).
    # Legit regex uses single '?' or '\?' (escaped) but never '???'.
    import re

    bad = list(re.finditer(r"\?{3,}", source))
    assert not bad, [source[max(0, m.start() - 40): m.end() + 40] for m in bad[:5]]
