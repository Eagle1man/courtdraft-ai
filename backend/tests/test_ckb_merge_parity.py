"""D7: parity contract for builtin merge vs shadow merge vs bridge (T1-T12).

Contract source: ``docs/testing/CKB_HARNESS_REMEDIATION_PLAN.md`` sections 4.1
and 4.2.

Every test runs the same logical input through three paths:

  (a) ``DeterministicMergeProvider``          - benchmark builtin
  (b) ``merge_shadow_candidates(strict=True)`` - backend shadow, harness contract
  (c) ``ShadowMergeProvider``                 - bridge (pre-validation + shadow)

Parity means: an identical canonical semantic result, or all three reject with
the same reason *and* the same semantic error code. Exception classes stay
layer-local by design: the harness uses ``BenchmarkError`` and the backend
module uses ``ShadowMergeError`` (both are ``ValueError``). The bridge must map
``ShadowMergeError`` to ``BenchmarkError`` while preserving ``.code``; that
mapping and the code identity are asserted here (decision 2C/4B in
``docs/testing/CKB_MERGE_DECISIONS_OPTIONS.md``).
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {filename}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_script("ckb_benchmark_parity_d7", "ckb_benchmark.py")

from app.services.ckb.shadow_merge import (  # noqa: E402
    ShadowCandidate,
    ShadowMergeError,
    merge_shadow_candidates,
)

CASE_ID = "case-1"
QUESTION_ID = "q-1"
VERSION_ID = "v1"
DOC_A = "doc-a"
DOC_B = "doc-b"
SPAN_1 = "span-1"
SPAN_2 = "span-2"

# Служебные ключи merge-слоя: не входят в payload metadata.
_SERVICE_META_KEYS = {
    "merge_conflicts",
    "metadata_conflicts",
    "merged_sources",
    "merge_policy",
    "production_eligible",
}


def _case() -> dict[str, Any]:
    return {
        "case_id": CASE_ID,
        "question_id": QUESTION_ID,
        "task_type": "amount",
        "split": "smoke",
        "version": VERSION_ID,
        "input_refs": [
            {"document_id": DOC_A, "version_id": VERSION_ID},
            {"document_id": DOC_B, "version_id": VERSION_ID},
        ],
    }


def _ev(
    source: str = "rag",
    *,
    span: str = SPAN_1,
    doc: str = DOC_A,
    quote: str = "цитата",
    score: float = 0.5,
    case_id: str = CASE_ID,
    question_id: str = QUESTION_ID,
    version_id: str = VERSION_ID,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "question_id": question_id,
        "version_id": version_id,
        "document_id": doc,
        "source_span_id": span,
        "quote": quote,
        "score": score,
        "source": source,
        "metadata": dict(metadata or {}),
    }


def _provider_result(candidates: list[dict[str, Any]], name: str) -> Any:
    return bench.ProviderResult(
        case_id=CASE_ID,
        question_id=QUESTION_ID,
        candidates=[bench.EvidenceCandidate(**candidate) for candidate in candidates],
        provider_name=name,
    )


def _shadow_candidates(items: list[dict[str, Any]]) -> list[ShadowCandidate]:
    out = []
    for item in items:
        out.append(
            ShadowCandidate(
                case_id=item["case_id"],
                source=item["source"],
                quote=item["quote"],
                score=item["score"],
                source_span_id=item["source_span_id"],
                document_id=item["document_id"],
                question_id=item["question_id"],
                version_id=item["version_id"],
                metadata=dict(item["metadata"]),
            )
        )
    return out


def _run_builtin(rag: list[dict[str, Any]], ckb: list[dict[str, Any]]) -> Any:
    return bench.DeterministicMergeProvider().merge(
        _case(), _provider_result(rag, "rag"), _provider_result(ckb, "ckb")
    )


def _run_shadow(rag: list[dict[str, Any]], ckb: list[dict[str, Any]]) -> Any:
    return merge_shadow_candidates(
        case_id=CASE_ID,
        question_id=QUESTION_ID,
        strict=True,
        rag=_shadow_candidates(rag),
        ckb=_shadow_candidates(ckb),
    )


def _run_bridge(rag: list[dict[str, Any]], ckb: list[dict[str, Any]]) -> Any:
    return bench.ShadowMergeProvider().merge(
        _case(), _provider_result(rag, "rag"), _provider_result(ckb, "ckb")
    )


def _canonical_conflicts(metadata: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in ("merge_conflicts", "metadata_conflicts"):
        raw = metadata.get(name)
        if not raw:
            continue
        out[name] = {
            key: sorted(value, key=str) if isinstance(value, list) else value
            for key, value in sorted(raw.items())
        }
    return out


def _payload_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in metadata.items() if key not in _SERVICE_META_KEYS}


def _canonical_provider(result: Any) -> list[dict[str, Any]]:
    rows = []
    for candidate in result.candidates:
        sources = sorted(candidate.metadata.get("merged_sources") or [candidate.source])
        rows.append(
            {
                "question_id": candidate.question_id,
                "version_id": candidate.version_id,
                "document_id": candidate.document_id,
                "source_span_id": candidate.source_span_id,
                "quote": candidate.quote,
                "score": float(candidate.score),
                "sources": sources,
                # Сравниваем реальный label без канонизации (решение 4B: "merged").
                "source": candidate.source,
                "production_eligible": bool(candidate.metadata.get("production_eligible")),
                "conflicts": _canonical_conflicts(candidate.metadata),
                "payload_metadata": _payload_metadata(candidate.metadata),
            }
        )
    return rows


def _canonical_shadow(result: Any) -> list[dict[str, Any]]:
    rows = []
    for candidate in result.candidates:
        sources = sorted(candidate.sources)
        rows.append(
            {
                "question_id": candidate.question_id,
                "version_id": candidate.version_id,
                "document_id": candidate.document_id,
                "source_span_id": candidate.source_span_id,
                "quote": candidate.quote,
                "score": float(candidate.score),
                "sources": sources,
                # Сравниваем реальный label без канонизации (решение 4B: "merged").
                "source": candidate.source,
                "production_eligible": bool(result.production_eligible),
                "conflicts": _canonical_conflicts(candidate.metadata),
                "payload_metadata": _payload_metadata(candidate.metadata),
            }
        )
    return rows


def _parity(rag: list[dict[str, Any]], ckb: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run one input through all three paths and require identical semantics."""
    builtin = _canonical_provider(_run_builtin(rag, ckb))
    shadow = _canonical_shadow(_run_shadow(rag, ckb))
    bridge = _canonical_provider(_run_bridge(rag, ckb))
    assert builtin == shadow == bridge
    return builtin


def _reject(
    rag: list[dict[str, Any]],
    ckb: list[dict[str, Any]],
    *,
    token: str,
    code: str | None = None,
) -> None:
    """Require that all three paths reject, with the same reason token."""
    errors: list[BaseException] = []
    for runner in (_run_builtin, _run_shadow, _run_bridge):
        with pytest.raises(ValueError) as excinfo:
            runner(rag, ckb)
        assert re.search(token, str(excinfo.value), re.IGNORECASE), (
            f"{token!r} not in {excinfo.value!r}"
        )
        errors.append(excinfo.value)
    # Layer-local classes: harness error on both harness paths, backend error
    # from the shadow module. The bridge must map the backend error.
    assert isinstance(errors[0], bench.BenchmarkError)
    assert isinstance(errors[1], ShadowMergeError)
    assert isinstance(errors[2], bench.BenchmarkError)
    # Решение 2C: семантический код ошибки одинаков на всех слоях.
    if code is not None:
        codes = [getattr(err, "code", None) for err in errors]
        assert codes == [code, code, code], codes


# T1: отрицательный score -> fail-closed на всех трёх путях.
def test_t1_negative_score_fail_closed_parity() -> None:
    _reject([_ev(score=-1.0)], [], token="score", code="invalid_score")
    _reject([], [_ev("ckb", score=-0.1)], token="score", code="invalid_score")


def test_error_code_identity_parity() -> None:
    # Один и тот же семантический код ошибки на builtin/shadow/bridge.
    _reject([_ev(case_id="other-case")], [], token="cross-case", code="cross_case")
    _reject([_ev(score=float("nan"))], [], token="score", code="invalid_score")
    _reject([_ev(span="")], [], token="source_span_id", code="missing_source_span_id")
    _reject([_ev(question_id="q-other")], [], token="question", code="cross_question")
    _reject([_ev("merged")], [], token="source", code="invalid_source")


# T2: одинаковый span, разные quote -> deterministic merge + conflict record.
def test_t2_same_span_different_quote_conflict_recorded() -> None:
    rows = _parity(
        [_ev("rag", quote="quote A", score=0.4)],
        [_ev("ckb", quote="quote B", score=0.9)],
    )
    assert len(rows) == 1
    assert rows[0]["score"] == 0.9
    assert sorted(rows[0]["conflicts"]["merge_conflicts"]["quote"]) == ["quote A", "quote B"]


# T3: одинаковый span, разные document_id -> document_id не теряется молча.
def test_t3_same_span_different_document_conflict_recorded() -> None:
    rows = _parity(
        [_ev("rag", doc=DOC_A, score=0.4)],
        [_ev("ckb", doc=DOC_B, score=0.9)],
    )
    assert len(rows) == 1
    assert rows[0]["score"] == 0.9
    assert sorted(rows[0]["conflicts"]["merge_conflicts"]["document_id"]) == [DOC_A, DOC_B]


# T4: одинаковый span, конфликтующие metadata -> merge + conflict record.
def test_t4_same_span_conflicting_metadata_not_silently_overwritten() -> None:
    rows = _parity(
        [_ev("rag", score=0.4, metadata={"page": 1, "evidence_id": "e1"})],
        [_ev("ckb", score=0.9, metadata={"page": 2, "evidence_id": "e2", "assertion_id": "a1"})],
    )
    assert len(rows) == 1
    conflicts = rows[0]["conflicts"]["metadata_conflicts"]
    assert sorted(conflicts["page"]) == [1, 2]
    assert sorted(conflicts["evidence_id"]) == ["e1", "e2"]
    # Payload metadata is merged, not overwritten: first value stays, new key arrives.
    assert rows[0]["payload_metadata"]["page"] == 1
    assert rows[0]["payload_metadata"]["evidence_id"] == "e1"
    assert rows[0]["payload_metadata"]["assertion_id"] == "a1"

    # Reserved merge keys from provider payload must not spoof generated records.
    rows = _parity(
        [_ev("rag", score=0.4, metadata={"page": 1, "merge_conflicts": {"injected": ["x"]}})],
        [_ev("ckb", score=0.9, metadata={"page": 2, "merge_conflicts": {"injected": ["y"]}})],
    )
    assert "merge_conflicts" not in rows[0]["conflicts"]
    assert sorted(rows[0]["conflicts"]["metadata_conflicts"]["page"]) == [1, 2]


# T5: одинаковый span и score tie -> единый tie-break и единый winner.
def test_t5_same_span_score_tie_deterministic_parity() -> None:
    rows = _parity(
        [_ev("rag", doc=DOC_B, quote="b-quote", score=0.5)],
        [_ev("ckb", doc=DOC_A, quote="a-quote", score=0.5)],
    )
    assert len(rows) == 1
    # score desc, document_id, source_span_id, normalized quote, source
    assert rows[0]["document_id"] == DOC_A
    assert rows[0]["quote"] == "a-quote"
    assert sorted(rows[0]["conflicts"]["merge_conflicts"]["document_id"]) == [DOC_A, DOC_B]
    assert sorted(rows[0]["conflicts"]["merge_conflicts"]["quote"]) == ["a-quote", "b-quote"]

    # Третий кандидат с тем же span: tie-break не должен зависеть от
    # вычисляемого label "merged" vs winner source.
    rows = _parity(
        [_ev("rag", doc=DOC_A, quote="q", score=0.5), _ev("ckb", doc=DOC_A, quote="q", score=0.5)],
        [_ev("ckb", doc=DOC_A, quote="q", score=0.5)],
    )
    assert len(rows) == 1


# T6: sort parity при tie по score -> одинаковый порядок без hash.
def test_t6_sort_parity_distinct_spans() -> None:
    rows = _parity(
        [
            _ev("rag", span="span-b", doc=DOC_A, quote="q", score=0.5),
            _ev("rag", span="span-a", doc=DOC_B, quote="q", score=0.5),
        ],
        [_ev("ckb", span="span-c", doc=DOC_A, quote="q", score=0.9)],
    )
    # score desc, document_id, source_span_id, normalized quote, source
    assert [row["source_span_id"] for row in rows] == ["span-c", "span-b", "span-a"]


# T7: единый source label; merged на входе запрещён.
def test_t7_source_label_parity_and_merged_input_rejected() -> None:
    rows = _parity([_ev("rag", span=SPAN_1, score=0.4)], [_ev("ckb", span=SPAN_1, score=0.9)])
    assert len(rows) == 1
    assert rows[0]["source"] == "merged"
    assert rows[0]["sources"] == ["ckb", "rag"]

    _reject([_ev("merged", span=SPAN_2)], [], token="source")
    _reject([], [_ev("merged", span=SPAN_2)], token="source")


# T8: invalid record matrix -> одинаковая accept/reject матрица.
def test_t8_invalid_record_matrix() -> None:
    cases: list[tuple[list[dict[str, Any]], list[dict[str, Any]], str]] = [
        ([_ev(span="")], [], "source_span_id"),
        ([_ev(doc="")], [], "document_id"),
        ([_ev(quote="")], [], "quote"),
        ([_ev(score=-0.1)], [], "score"),
        ([dict(_ev(), score="oops")], [], "score"),
        # NaN/inf: сравнение score < 0 их не ловит, нужен math.isfinite.
        ([_ev(score=float("nan"))], [], "score"),
        ([_ev(score=float("inf"))], [], "score"),
        ([_ev(score=float("-inf"))], [], "score"),
        ([_ev("bogus")], [], "source"),
        ([_ev("merged")], [], "source"),
        ([_ev(case_id="other-case")], [], "cross-case"),
        ([_ev(question_id="q-other")], [], "question"),
        ([], [_ev("ckb", span="")], "source_span_id"),
        ([], [_ev("ckb", doc="")], "document_id"),
        ([], [_ev("ckb", quote="")], "quote"),
        ([], [_ev("ckb", score=-0.1)], "score"),
        ([], [_ev("ckb", score=float("nan"))], "score"),
        ([], [_ev("ckb", score=float("inf"))], "score"),
        ([], [_ev("ckb", score=float("-inf"))], "score"),
        ([], [_ev("ckb", case_id="other-case")], "cross-case"),
        ([], [_ev("ckb", question_id="q-other")], "question"),
    ]
    for rag, ckb, token in cases:
        _reject(rag, ckb, token=token)


# T9: question/version propagation одинаковы; mismatch fail-closed.
def test_t9_question_version_propagation() -> None:
    rows = _parity(
        [_ev("rag", score=0.4, version_id="v7")],
        [_ev("ckb", score=0.9, version_id="v7")],
    )
    assert rows[0]["question_id"] == QUESTION_ID
    assert rows[0]["version_id"] == "v7"

    _reject([_ev("rag", question_id="q-other")], [], token="question")
    _reject([], [_ev("ckb", question_id="q-other")], token="question")

    # Version есть только у проигравшего: winner-поля не подменяются,
    # но расхождение фиксируется, а не теряется молча.
    rows = _parity(
        [_ev("rag", score=0.9, version_id="")],
        [_ev("ckb", score=0.1, version_id="v7")],
    )
    assert rows[0]["version_id"] == ""
    assert sorted(rows[0]["conflicts"]["merge_conflicts"]["version_id"]) == ["", "v7"]


# T10: пустой вход и отсутствующие обязательные поля -> единый fail-closed.
def test_t10_empty_inputs_parity() -> None:
    assert _parity([], []) == []

    bad_case = {"case_id": "", "question_id": QUESTION_ID}
    empty_result = bench.ProviderResult(case_id="", question_id=QUESTION_ID, candidates=[])
    with pytest.raises(bench.BenchmarkError, match="case_id"):
        bench.DeterministicMergeProvider().merge(
            bad_case, empty_result, bench.ProviderResult(case_id="", question_id=QUESTION_ID, candidates=[])
        )
    with pytest.raises(bench.BenchmarkError, match="case_id"):
        bench.ShadowMergeProvider().merge(
            bad_case, empty_result, bench.ProviderResult(case_id="", question_id=QUESTION_ID, candidates=[])
        )
    with pytest.raises(ShadowMergeError, match="case_id"):
        merge_shadow_candidates(case_id="", strict=True)

    # question_id обязателен во всех трёх контрактах.
    no_question_case = {"case_id": CASE_ID, "question_id": ""}
    q_result = bench.ProviderResult(case_id=CASE_ID, question_id="", candidates=[])
    with pytest.raises(bench.BenchmarkError, match="question_id"):
        bench.DeterministicMergeProvider().merge(no_question_case, q_result, q_result)
    with pytest.raises(bench.BenchmarkError, match="question_id"):
        bench.ShadowMergeProvider().merge(no_question_case, q_result, q_result)
    with pytest.raises(ShadowMergeError, match="question_id"):
        merge_shadow_candidates(case_id=CASE_ID, strict=True)

    # Wrapper: mode C без обязательного provider входа падает до merge.
    with pytest.raises(bench.BenchmarkError, match="requires rag_provider"):
        bench.run_case(
            _case(),
            mode="C",
            rag_provider=None,
            ckb_provider=None,
            merge_provider=bench.DeterministicMergeProvider(),
        )


# T11: bridge не меняет семантику относительно прямого shadow (и builtin).
def test_t11_bridge_parity_with_direct_shadow() -> None:
    inputs = [
        ([_ev("rag", score=0.4, metadata={"page": 1})], [_ev("ckb", score=0.9, metadata={"page": 1})]),
        ([_ev("rag", span=SPAN_1), _ev("rag", span=SPAN_2, quote="same")], [_ev("ckb", span=SPAN_2, quote="same")]),
        ([_ev("rag", quote="A", score=0.5)], [_ev("ckb", quote="B", score=0.5)]),
        ([_ev("rag", span="b", doc=DOC_B)], [_ev("ckb", span="a", doc=DOC_A)]),
    ]
    for rag, ckb in inputs:
        assert (
            _canonical_provider(_run_builtin(rag, ckb))
            == _canonical_shadow(_run_shadow(rag, ckb))
            == _canonical_provider(_run_bridge(rag, ckb))
        )
    # Pre-validation моста: harness-invalid вход отклоняется до shadow.
    for bad in ([_ev("merged")], [_ev(span="")], [_ev(doc="")]):
        with pytest.raises(bench.BenchmarkError):
            _run_bridge(bad, [])


# T12: no-production guard -> ни один merge path не выдаёт production_eligible=True.
def test_t12_no_production_guard() -> None:
    rag = [_ev("rag", score=0.4)]
    ckb = [_ev("ckb", score=0.9)]
    builtin = _run_builtin(rag, ckb)
    shadow = _run_shadow(rag, ckb)
    bridge = _run_bridge(rag, ckb)

    assert shadow.production_eligible is False
    assert all(c.metadata.get("production_eligible") is False for c in builtin.candidates)
    assert all(c.metadata.get("production_eligible") is not True for c in shadow.candidates)
    assert all(c.metadata.get("production_eligible") is False for c in bridge.candidates)
    assert builtin.raw.get("production_eligible") is False
    assert bridge.raw.get("production_eligible") is False

    def _walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "production_eligible":
                    assert item is not True
                _walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                _walk(item)

    for result in (builtin, bridge):
        _walk(result.raw)
        for candidate in result.candidates:
            _walk(candidate.metadata)
    _walk([c.metadata for c in shadow.candidates])
    for row in _parity(rag, ckb):
        assert row["production_eligible"] is False


# T13: span нормализуется в ключе до сравнения: " a:s1 " и "a:s1" - один span.
def test_t13_span_id_normalization_parity() -> None:
    rows = _parity(
        [_ev("rag", span=" a:s1 ", score=0.9)],
        [_ev("ckb", span="a:s1", score=0.4)],
    )
    assert len(rows) == 1
    # В результат попадает нормализованный span, а не исходная строка с пробелами.
    assert rows[0]["source_span_id"] == "a:s1"
    assert rows[0]["sources"] == ["ckb", "rag"]


# T14: question_id нормализуется strip(); регистр значим (это идентификатор).
def test_t14_question_id_normalization_parity() -> None:
    rows = _parity(
        [_ev("rag", question_id=" q-1 ", score=0.4)],
        [_ev("ckb", question_id="q-1", score=0.9)],
    )
    assert len(rows) == 1
    assert rows[0]["question_id"] == QUESTION_ID
    _reject([_ev(question_id="Q-1")], [], token="question")
