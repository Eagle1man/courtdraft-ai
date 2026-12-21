"""Тесты оценки качества поиска норм (law retrieval eval)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.eval_law_retrieval import (
    QueryCase,
    evaluate,
    load_corpus,
    load_queries,
    main,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
CORPUS = BACKEND_DIR.parent / "artifacts" / "corpus" / "official-unverified" / "rag" / "laws.jsonl"
QUERIES = BACKEND_DIR / "tests" / "data" / "law_queries.jsonl"


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _small_corpus() -> list[dict[str, object]]:
    return [
        {
            "code": "УК",
            "article": "105",
            "title": "Убийство",
            "text": "Убийство то есть умышленное причинение смерти другому человеку.",
        },
        {
            "code": "УК",
            "article": "158",
            "title": "Кража",
            "text": "Кража то есть тайное хищение чужого имущества.",
        },
        {
            "code": "УПК",
            "article": "125",
            "title": "Судебный порядок рассмотрения жалоб",
            "text": "Постановления дознавателя следователя об отказе в возбуждении уголовного дела могут быть обжалованы.",
        },
    ]


def _small_cases() -> list[QueryCase]:
    return [
        QueryCase(
            id="q1",
            text="умышленное причинение смерти убийство",
            expect_code="УК",
            expect_article="105",
            group="uk",
            branch="criminal",
            expect_absent=False,
            filters_raw=None,
        ),
        QueryCase(
            id="q2",
            text="тайное хищение чужого имущества кража",
            expect_code="УК",
            expect_article="158",
            group="uk",
            branch="criminal",
            expect_absent=False,
            filters_raw=None,
        ),
        QueryCase(
            id="q3",
            text="жалоба на постановление следователя отказ в возбуждении уголовного дела",
            expect_code="УПК",
            expect_article="125",
            group="upk",
            branch="criminal",
            expect_absent=False,
            filters_raw=None,
        ),
    ]


def test_load_real_corpus() -> None:
    rows = load_corpus(CORPUS)
    assert len(rows) >= 700
    codes = {str(row["code"]) for row in rows}
    assert "УК" in codes
    assert "УПК" in codes
    assert all(row.get("article") for row in rows)


def test_load_queries_file() -> None:
    cases = load_queries(QUERIES)
    assert len(cases) >= 20
    assert any(c.expect_absent for c in cases)
    assert any(c.group == "uk" for c in cases)
    assert any(c.group == "upk" for c in cases)


@pytest.mark.asyncio
async def test_hit_and_mrr_on_small_fake_set() -> None:
    report = await evaluate(corpus_rows=_small_corpus(), cases=_small_cases(), top_k=3, dimension=128)
    metrics = report["metrics"]
    assert metrics["total"] == 3
    assert 0.0 <= metrics["hit_at_1"] <= 1.0
    assert 0.0 <= metrics["hit_at_k"] <= 1.0
    assert 0.0 <= metrics["mrr"] <= 1.0
    # На маленьком корпусе и близких запросах mock-эмбеддинг обычно находит норму в top-k.
    assert metrics["hit_at_k"] >= 1.0
    assert metrics["mrr"] > 0.0


@pytest.mark.asyncio
async def test_missing_absent_case_counts_as_honest_miss() -> None:
    cases = [
        QueryCase(
            id="miss",
            text="проценты за пользование чужими денежными средствами",
            expect_code="ГК РФ",
            expect_article="395",
            group="missing",
            branch="civil",
            expect_absent=True,
            filters_raw=None,
        )
    ]
    report = await evaluate(corpus_rows=_small_corpus(), cases=cases, top_k=3, dimension=128)
    metrics = report["metrics"]
    assert metrics["total"] == 1
    # Отсутствующая в корпусе норма не должна считаться найденной.
    assert metrics["hit_at_k"] == 1.0
    q = report["queries"][0]
    assert q["expect_absent"] is True
    assert q["expected"]["code"] == "ГК РФ"


@pytest.mark.asyncio
async def test_empty_corpus_returns_no_results() -> None:
    report = await evaluate(corpus_rows=[], cases=_small_cases(), top_k=5, dimension=128)
    metrics = report["metrics"]
    assert metrics["total"] == 3
    assert metrics["hit_at_k"] == 0.0
    assert metrics["no_result_rate"] == 1.0
    assert report["indexed_chunks"] == 0


@pytest.mark.asyncio
async def test_top_k_limits_actual_results() -> None:
    report = await evaluate(corpus_rows=_small_corpus(), cases=_small_cases()[:1], top_k=1, dimension=128)
    q = report["queries"][0]
    assert len(q["actual_topk"]) <= 1


@pytest.mark.asyncio
async def test_determinism() -> None:
    kwargs = {
        "corpus_rows": _small_corpus(),
        "cases": _small_cases(),
        "top_k": 3,
        "dimension": 128,
    }
    r1 = await evaluate(**kwargs)
    r2 = await evaluate(**kwargs)
    assert r1["metrics"] == r2["metrics"]
    assert r1["queries"] == r2["queries"]


def test_broken_corpus_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"code":"УК","article":"1","text":"ok"}\n{broken\n', encoding="utf-8")
    with pytest.raises(ValueError, match="broken corpus line 2"):
        load_corpus(path)


def test_report_contains_no_query_or_norm_text(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus.jsonl"
    queries = tmp_path / "queries.jsonl"
    report_path = tmp_path / "report.json"
    _write_jsonl(corpus, _small_corpus())
    _write_jsonl(
        queries,
        [
            {
                "id": "q-secret",
                "group": "uk",
                "branch": "criminal",
                "text": "СЕКРЕТНЫЙ_ТЕКСТ_ЗАПРОСА",
                "expect_code": "УК",
                "expect_article": "105",
            }
        ],
    )

    code = main(
        [
            "--corpus",
            str(corpus),
            "--queries",
            str(queries),
            "--top-k",
            "2",
            "--report",
            str(report_path),
        ]
    )
    assert code == 0
    raw = report_path.read_text(encoding="utf-8")
    payload = json.loads(raw)

    assert "СЕКРЕТНЫЙ_ТЕКСТ_ЗАПРОСА" not in raw
    assert "умышленное причинение смерти" not in raw
    assert "queries" in payload
    assert payload["queries"][0]["id"] == "q-secret"
    assert "text" not in payload["queries"][0]
    assert "actual_topk" in payload["queries"][0]


def test_exit_code_on_threshold_failure(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus.jsonl"
    queries = tmp_path / "queries.jsonl"
    _write_jsonl(corpus, _small_corpus())
    _write_jsonl(
        queries,
        [
            {
                "id": "q-miss",
                "group": "uk",
                "branch": "criminal",
                "text": "совершенно нерелевантный запрос про космос",
                "expect_code": "УК",
                "expect_article": "158",
            }
        ],
    )
    code = main(
        [
            "--corpus",
            str(corpus),
            "--queries",
            str(queries),
            "--top-k",
            "1",
            "--min-hit-at-k",
            "0.8",
            "--fail-exit-code",
            "3",
        ]
    )
    assert code == 3


def test_cli_runs_on_real_queries_file(tmp_path: Path) -> None:
    report_path = tmp_path / "report.json"
    # Используем реальный корпус и реальные запросы из репозитория.
    cmd = [
        sys.executable,
        str(BACKEND_DIR / "scripts" / "eval_law_retrieval.py"),
        "--queries",
        str(QUERIES),
        "--report",
        str(report_path),
        "--top-k",
        "5",
    ]
    result = subprocess.run(cmd, cwd=str(BACKEND_DIR), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["metrics"]["total"] >= 20
    assert "by_group" in payload
    assert "by_branch" in payload
