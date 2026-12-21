from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.law_coverage import CRITICAL_NORMS, build_report, load_corpus, main


def _row(
    code: str,
    article: str,
    *,
    text: str = "Текст нормы.",
    effective_from: str | None = "2020-01-01",
    effective_to: str | None = None,
    part: str = "",
    edition: str = "ред. тест",
    source_url: str = "https://example.test/law",
    row_id: str | None = None,
) -> dict[str, object]:
    return {
        "article": article,
        "code": code,
        "edition": edition,
        "effective_from": effective_from,
        "effective_to": effective_to,
        "id": row_id or f"id-{code}-{article}-{part or '0'}",
        "part": part,
        "source": {"file": "test.jsonl", "locator": "line:1", "sha256": "abc"},
        "source_url": source_url,
        "text": text,
        "title": f"Статья {article}",
    }


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    content = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    path.write_text(content, encoding="utf-8", newline="\n")


def _full_corpus_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for code, articles in CRITICAL_NORMS.items():
        for article in articles:
            rows.append(_row(code, article))
    return rows


def test_full_corpus_has_no_gaps(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    _write_jsonl(corpus, _full_corpus_rows())

    rows, warnings = load_corpus(corpus)
    report = build_report(rows, warnings, corpus)

    assert report["gaps"] == []
    assert report["gaps_count"] == 0
    assert report["covered_count"] == report["critical_total"]
    assert report["critical_total"] == sum(len(v) for v in CRITICAL_NORMS.values())


def test_critical_norms_classification() -> None:
    """98/131/132 — процессуальные нормы ГПК, а не ГК (регрессия классификации)."""
    assert "98" not in CRITICAL_NORMS["ГК РФ"]
    assert "131" not in CRITICAL_NORMS["ГК РФ"]
    assert "132" not in CRITICAL_NORMS["ГК РФ"]

    for article in ("98", "131", "132"):
        assert article in CRITICAL_NORMS["ГПК РФ"]
    # Существующие нормы решения ГПК не потеряны.
    for article in ("194", "195", "196", "197", "198", "199"):
        assert article in CRITICAL_NORMS["ГПК РФ"]
    # Ключевые нормы ГК на месте.
    for article in ("333", "395", "807", "809", "810"):
        assert article in CRITICAL_NORMS["ГК РФ"]


def test_missing_norm_reported_as_gap(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    rows = _full_corpus_rows()
    rows = [r for r in rows if not (r["code"] == "ГК РФ" and r["article"] == "809")]
    _write_jsonl(corpus, rows)

    report = build_report(*load_corpus(corpus), corpus)

    assert {"code": "ГК РФ", "article": "809"} in report["gaps"]
    gk = {item["article"]: item for item in report["critical"]["ГК РФ"]}
    assert gk["809"]["present"] is False
    assert gk["809"]["editions"] == []
    assert gk["809"]["part_count"] == 0
    assert gk["809"]["has_text"] is False


def test_missing_gpk_norm_reported_as_gap(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    rows = _full_corpus_rows()
    rows = [r for r in rows if not (r["code"] == "ГПК РФ" and r["article"] == "131")]
    _write_jsonl(corpus, rows)

    report = build_report(*load_corpus(corpus), corpus)

    assert {"code": "ГПК РФ", "article": "131"} in report["gaps"]
    gpk = {item["article"]: item for item in report["critical"]["ГПК РФ"]}
    assert gpk["131"]["present"] is False
    assert gpk["98"]["present"] is True
    assert gpk["194"]["present"] is True


def test_empty_corpus_all_critical_missing(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    corpus.write_text("", encoding="utf-8", newline="\n")

    report = build_report(*load_corpus(corpus), corpus)

    assert report["total_rows"] == 0
    assert report["gaps_count"] == report["critical_total"]
    assert report["covered_count"] == 0


def test_broken_jsonl_line_skipped_with_warning(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    corpus = tmp_path / "laws.jsonl"
    good = _row("УК РФ", "158")
    content = json.dumps(good, ensure_ascii=False) + "\n" + "{broken-json\n"
    corpus.write_text(content, encoding="utf-8", newline="\n")

    rows, warnings = load_corpus(corpus)
    captured = capsys.readouterr()

    assert len(rows) == 1
    assert len(warnings) == 1
    assert "битая строка JSONL" in warnings[0]
    assert ":2:" in warnings[0]
    assert "WARNING" in captured.err
    assert "битая строка JSONL" in captured.err


def test_norm_with_multiple_editions(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    rows = [
        _row(
            "УК РФ",
            "158",
            effective_from="2016-01-01",
            effective_to="2019-12-31",
            edition="ред. 2016",
            row_id="uk-158-old",
        ),
        _row(
            "УК РФ",
            "158",
            effective_from="2020-01-01",
            effective_to=None,
            edition="ред. 2020",
            row_id="uk-158-new",
        ),
    ]
    _write_jsonl(corpus, rows)

    report = build_report(*load_corpus(corpus), corpus)
    uk = {item["article"]: item for item in report["critical"]["УК РФ"]}

    assert uk["158"]["present"] is True
    assert uk["158"]["part_count"] == 2
    assert len(uk["158"]["editions"]) == 2
    dates = {(e["effective_from"], e["effective_to"]) for e in uk["158"]["editions"]}
    assert ("2016-01-01", "2019-12-31") in dates
    assert ("2020-01-01", None) in dates


def test_norm_without_text_marked_has_text_false(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    _write_jsonl(corpus, [_row("УПК РФ", "297", text="   ")])

    report = build_report(*load_corpus(corpus), corpus)
    upk = {item["article"]: item for item in report["critical"]["УПК РФ"]}

    assert upk["297"]["present"] is True
    assert upk["297"]["has_text"] is False
    assert upk["297"]["part_count"] == 1


def test_main_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    corpus = tmp_path / "laws.jsonl"
    _write_jsonl(corpus, _full_corpus_rows())

    exit_code = main(["--corpus", str(corpus), "--json"])
    captured = capsys.readouterr()

    assert exit_code == 0
    payload = json.loads(captured.out)
    assert payload["gaps_count"] == 0
    assert payload["corpus"] == str(corpus)
    assert "critical" in payload
    assert "codes" in payload


def test_report_file_written_without_norm_texts(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    secret_text = "СЕКРЕТНЫЙ_ТЕКСТ_НОРМЫ_НЕ_ДОЛЖЕН_УТЕЧЬ"
    rows = _full_corpus_rows()
    rows[0] = dict(rows[0])
    rows[0]["text"] = secret_text
    _write_jsonl(corpus, rows)
    report_path = tmp_path / "out" / "report.json"

    exit_code = main(["--corpus", str(corpus), "--report", str(report_path)])

    assert exit_code == 0
    assert report_path.exists()
    content = report_path.read_text(encoding="utf-8")
    assert secret_text not in content
    payload = json.loads(content)
    assert payload["gaps_count"] == 0
    # В отчёте нет поля text ни на верхнем уровне, ни в элементах critical.
    assert "text" not in content.lower().split("source_url")[0]  # грубая страховка
    first_edition = payload["critical"]["ГК РФ"][0]["editions"][0]
    assert "text" not in first_edition


def test_exit_code_3_when_gaps_present(tmp_path: Path) -> None:
    corpus = tmp_path / "laws.jsonl"
    _write_jsonl(corpus, [_row("УК РФ", "111")])  # почти всё отсутствует

    exit_code = main(["--corpus", str(corpus)])

    assert exit_code == 3


def test_missing_corpus_returns_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "nope.jsonl"

    exit_code = main(["--corpus", str(missing)])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "корпус не найден" in captured.err
    assert str(missing) in captured.err


def test_non_object_jsonl_line_skipped_with_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = tmp_path / "laws.jsonl"
    good = _row("УК РФ", "158")
    content = json.dumps(good, ensure_ascii=False) + "\n" + json.dumps([1, 2, 3]) + "\n"
    corpus.write_text(content, encoding="utf-8", newline="\n")

    rows, warnings = load_corpus(corpus)
    captured = capsys.readouterr()

    assert len(rows) == 1
    assert len(warnings) == 1
    assert "не-объект" in warnings[0]
    assert "WARNING" in captured.err


def test_real_corpus_critical_gaps_are_reported() -> None:
    """Дымовая проверка на реальном корпусе: фиксирует известный пробел."""
    corpus = Path(__file__).resolve().parents[2] / "artifacts" / "corpus" / "official-unverified" / "rag" / "laws.jsonl"
    if not corpus.exists():
        pytest.skip("Реальный корпус норм отсутствует в окружении")

    report = build_report(*load_corpus(corpus), corpus)

    # ГК/ГПК добавлены (локальная выгрузка пользователя): критичные нормы
    # больше не пробелы. Если корпус снова потеряет их — тест упадёт.
    gaps = {(g["code"], g["article"]) for g in report["gaps"]}
    assert ("ГК РФ", "809") not in gaps
    assert ("ГК РФ", "807") not in gaps
    assert ("ГК РФ", "810") not in gaps
    assert gaps == set(), f"неожиданные пробелы: {sorted(gaps)}"
    # То, что реально есть в корпусе.
    present = {
        (item["code"], item["article"])
        for branch in report["critical"].values()
        for item in branch
        if item["present"]
    }
    assert ("УК РФ", "158") in present
    assert ("УПК РФ", "297") in present
