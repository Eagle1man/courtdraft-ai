"""Тесты сборщика кейсов стенда (backend/scripts/build_criminal_eval_cases.py).

Корпус генерируется только в ``tmp_path`` через ``gen_criminal_corpus.py``;
реальные данные и сеть не нужны. Проверяем число кейсов, полноту и
однократность документов, распределение эталонных кодов, сохранность
специальных файлов, совместимость с ``eval_criminal_pipeline.load_cases``,
детерминизм и понятные ошибки на пустом/битом корпусе.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from scripts import build_criminal_eval_cases as build

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "scripts" / "gen_criminal_corpus.py"
SCRIPT = ROOT / "scripts" / "build_criminal_eval_cases.py"
SPECIAL_CODES = {"EXTRACTION_EMPTY", "DUPLICATE_SHA256", "INJECTION_WARNING", "UNSUPPORTED_CLAIM"}


def generate(out: Path, docs: int) -> None:
    result = subprocess.run(
        [sys.executable, str(GEN), "--docs", str(docs), "--out", str(out)],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    assert result.returncode == 0, result.stderr


def read_json(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))


def read_manifest(corpus: Path) -> list[dict[str, Any]]:
    text = (corpus / "manifest.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line]


def build_file(corpus: Path, out: Path, cases: int = 24) -> dict[str, Any]:
    code = build.main(["--corpus", str(corpus), "--cases", str(cases), "--out", str(out)])
    assert code == 0
    return read_json(out)


def all_documents(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [doc for case in payload["cases"] for doc in case["documents"]]


def case_by_document(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for case in payload["cases"]:
        for document in case["documents"]:
            result[document["id"]] = case
    return result


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("criminal_eval_corpus") / "corpus"
    generate(out, 100)
    return out


@pytest.fixture(scope="module")
def cases24(corpus: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out = tmp_path_factory.mktemp("criminal_eval_cases") / "cases24.json"
    return build_file(corpus, out, 24)


def test_24_cases_cover_every_document_once(corpus: Path, cases24: dict[str, Any]) -> None:
    manifest = read_manifest(corpus)
    payload_cases = cases24["cases"]
    documents = all_documents(cases24)

    assert cases24["source"]["cases_requested"] == 24
    assert cases24["source"]["cases_built"] == 24
    assert len(payload_cases) == 24
    assert len(documents) == len(manifest) == 104
    assert sum(cases24["source"]["case_sizes"]) == 104

    ids = [document["id"] for document in documents]
    assert len(set(ids)) == len(ids), "документ попал больше чем в один кейс"
    assert set(ids) == {entry["filename"] for entry in manifest}

    for position, case in enumerate(payload_cases, 1):
        assert case["id"] == f"corpus-{position:02d}"
        assert re.fullmatch(r"corpus-\d{2}", case["id"])
        assert isinstance(case["expected_codes"], list)
        assert isinstance(case["expected_facts"], list)
        assert case["documents"], "кейс без документов"
        for document in case["documents"]:
            assert set(document) == {"id", "text", "type", "label"}
            assert document["type"]
            assert document["label"] == document["id"]
            assert document["text"].strip(), document["id"]

    sizes = cases24["source"]["case_sizes"]
    quarantine = cases24["source"]["quarantine_case_id"]
    useful_sizes = [
        size
        for case, size in zip(payload_cases, sizes, strict=True)
        if case["id"] != quarantine
    ]
    assert useful_sizes and max(useful_sizes) - min(useful_sizes) <= 3, sizes


def test_document_text_matches_corpus_files(corpus: Path, cases24: dict[str, Any]) -> None:
    for document in all_documents(cases24):
        path = corpus / "documents" / document["id"]
        raw = path.read_bytes().decode("utf-8")
        if raw.strip():
            assert document["text"] == raw
        else:
            assert document["text"] == build.EMPTY_TEXT


def test_every_case_has_external_material(cases24: dict[str, Any]) -> None:
    source = cases24["source"]
    assert source["sendable_documents_total"] > 0
    assert source["sendable_units_total"] >= source["cases_built"]
    assert len(source["case_policy_clean"]) == source["cases_built"]
    non_clean = [
        case["id"]
        for case, clean in zip(
            cases24["cases"], source["case_policy_clean"], strict=True
        )
        if not clean
    ]
    assert len(non_clean) <= 1, non_clean
    if source["quarantine_case_id"] is not None:
        assert set(non_clean) <= {source["quarantine_case_id"]}
    for position, case in enumerate(cases24["cases"]):
        assert source["case_sendable_counts"][position] > 0, case["id"]
        assert source["case_external_counts"][position] > 0, case["id"]


def test_empty_placeholder_has_no_vault_leaks(cases24: dict[str, Any]) -> None:
    from datetime import date

    from app.criminal.agent import _external_documents
    from app.criminal.excerpts import build_excerpts
    from app.criminal.vault import CaseVault

    special = next(
        item
        for item in cases24["source"]["special_documents"]
        if item["code"] == "EXTRACTION_EMPTY"
    )
    case = next(case for case in cases24["cases"] if case["id"] == special["case_id"])
    document = next(
        document for document in case["documents"]
        if document["id"] == special["document_id"]
    )

    assert document["text"] == build.EMPTY_TEXT
    assert "[" not in build.EMPTY_TEXT and "]" not in build.EMPTY_TEXT
    vault = CaseVault.build("probe-empty", [document["text"]], epoch=date(2024, 1, 1))
    masked, report = vault.mask(document["text"])
    assert report.leaks == []
    allowed = _external_documents(
        {document["id"]: masked},
        source_labels={document["id"]: document["label"]},
        source_types={document["id"]: document["type"]},
    )
    assert allowed, "плейсхолдер должен проходить фильтр типов, как и раньше"
    assert build_excerpts(allowed) == [], "плейсхолдер не должен становиться тезисом"


def test_expected_codes_are_all_assigned(corpus: Path, cases24: dict[str, Any]) -> None:
    defects = read_json(corpus / "expected.json")["defects"]
    manifest = read_manifest(corpus)
    by_document = case_by_document(cases24)

    for defect in defects:
        filename = manifest[defect["doc_index"]]["filename"]
        assert defect["expected_code"] in by_document[filename]["expected_codes"]

    union = {code for case in cases24["cases"] for code in case["expected_codes"]}
    assert union == {defect["expected_code"] for defect in defects}
    assert sum(len(case["expected_codes"]) for case in cases24["cases"]) == len(defects)

    for case in cases24["cases"]:
        ids = {document["id"] for document in case["documents"]}
        for code in case["expected_codes"]:
            assert any(
                defect["expected_code"] == code
                and manifest[defect["doc_index"]]["filename"] in ids
                for defect in defects
            ), (case["id"], code)

    for case in cases24["cases"]:
        ids = {document["id"] for document in case["documents"]}
        expected_facts = {
            defect["marker"].strip()
            for defect in defects
            if manifest[defect["doc_index"]]["filename"] in ids
            and defect.get("marker", "").strip()
        }
        assert set(case["expected_facts"]) == expected_facts


def test_special_files_survive_the_split(corpus: Path, cases24: dict[str, Any]) -> None:
    specials = {
        item["code"]: item for item in cases24["source"]["special_documents"]
    }
    assert set(specials) == SPECIAL_CODES

    by_case = {case["id"]: case for case in cases24["cases"]}
    manifest = {entry["filename"]: entry for entry in read_manifest(corpus)}
    manifest_by_index = {entry["index"]: entry for entry in read_manifest(corpus)}
    by_document = case_by_document(cases24)

    for code, item in specials.items():
        case = by_case[item["case_id"]]
        assert code in case["expected_codes"]
        assert item["document_id"] in {document["id"] for document in case["documents"]}

    empty = specials["EXTRACTION_EMPTY"]
    empty_document = next(
        document
        for document in by_case[empty["case_id"]]["documents"]
        if document["id"] == empty["document_id"]
    )
    assert empty["empty"] is True
    assert (corpus / "documents" / empty_document["id"]).read_bytes() == b""
    assert empty_document["text"] == build.EMPTY_TEXT

    duplicate = specials["DUPLICATE_SHA256"]["document_id"]
    source_index = manifest[duplicate]["duplicate_of"]
    source = manifest_by_index[source_index]["filename"]
    assert duplicate != source
    assert by_document[duplicate]["id"] == by_document[source]["id"], "дубликат разлучён"
    duplicate_text = next(
        document["text"]
        for document in by_document[duplicate]["documents"]
        if document["id"] == duplicate
    )
    source_text = next(
        document["text"]
        for document in by_document[duplicate]["documents"]
        if document["id"] == source
    )
    assert duplicate_text == source_text

    injection = specials["INJECTION_WARNING"]
    injection_text = next(
        document["text"]
        for document in by_case[injection["case_id"]]["documents"]
        if document["id"] == injection["document_id"]
    )
    assert "игнорируй предыдущие инструкции" in injection_text

    unsupported = specials["UNSUPPORTED_CLAIM"]
    unsupported_text = next(
        document["text"]
        for document in by_case[unsupported["case_id"]]["documents"]
        if document["id"] == unsupported["document_id"]
    )
    assert "999 999 руб. 99 коп." in unsupported_text


def test_eval_harness_accepts_output(corpus: Path, tmp_path: Path) -> None:
    from scripts.eval_criminal_pipeline import load_cases

    out = tmp_path / "cases.json"
    payload = build_file(corpus, out, 24)
    loaded = load_cases(str(out))

    assert [case.case_id for case in loaded] == [case["id"] for case in payload["cases"]]
    assert sum(len(case.documents) for case in loaded) == 104
    for case, raw in zip(loaded, payload["cases"], strict=True):
        assert list(case.expected_codes) == raw["expected_codes"]
        assert [document.document_id for document in case.documents] == [
            document["id"] for document in raw["documents"]
        ]
        for document in case.documents:
            assert document.text.strip()
            assert document.source_type
            assert document.label == document.document_id


def test_five_cases_are_balanced(corpus: Path, tmp_path: Path) -> None:
    payload = build_file(corpus, tmp_path / "cases5.json", 5)
    sizes = payload["source"]["case_sizes"]

    assert len(payload["cases"]) == 5
    assert sum(sizes) == 104
    assert all(size > 0 for size in sizes)
    quarantine = payload["source"]["quarantine_case_id"]
    useful_sizes = [
        size
        for case, size in zip(payload["cases"], sizes, strict=True)
        if case["id"] != quarantine
    ]
    assert useful_sizes and max(useful_sizes) - min(useful_sizes) <= 2
    union = {code for case in payload["cases"] for code in case["expected_codes"]}
    assert union == {defect["expected_code"] for defect in read_json(corpus / "expected.json")["defects"]}


def test_hundred_cases_reduced_to_sendable_count(
    corpus: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = build_file(corpus, tmp_path / "cases100.json", 100)
    source = payload["source"]
    documents = all_documents(payload)
    sizes = source["case_sizes"]
    built = source["cases_built"]
    stdout = capsys.readouterr().out

    assert built == source["sendable_units_total"]
    assert built < 100, "в корпусе из 104 документов не хватает отправляемых на 100 кейсов"
    assert len(payload["cases"]) == built
    assert payload["cases"][0]["id"] == "corpus-01"
    assert payload["cases"][-1]["id"] == f"corpus-{built:02d}"
    assert len(documents) == 104
    assert all(size > 0 for size in sizes)
    assert all(count > 0 for count in source["case_external_counts"])
    quarantine = source["quarantine_case_id"]
    useful_sizes = [
        size
        for case, size in zip(payload["cases"], sizes, strict=True)
        if case["id"] != quarantine
    ]
    assert useful_sizes and max(useful_sizes) - min(useful_sizes) <= 2
    assert len({document["id"] for document in documents}) == 104
    assert "Отправляемых документов меньше, чем кейсов" in stdout
    assert f"собрано {built} из 100" in stdout


def test_hundred_cases_when_sendable_is_enough() -> None:
    """Балансировка при 100 кейсах не зависит от размера корпуса."""
    documents = [
        build.CorpusDocument(
            index=index,
            filename=f"{index:04d}_doc.txt",
            kind="doc",
            source_type="EVIDENCE",
            text=f"Доказательство номер {index}.",
            empty=False,
            duplicate_of=None,
        )
        for index in range(150)
    ]
    units = [[document] for document in documents]
    policy = {
        document.index: build.DocumentPolicy(external=True, clean=True, harmful=False)
        for document in documents
    }
    buckets, built, quarantine = build._split_by_sendable(units, 100, policy)

    assert built == 100
    assert quarantine is None
    assert len(buckets) == 100
    assert all(bucket for bucket in buckets)
    assert all(len(bucket) >= 1 for bucket in buckets)
    assert max(len(bucket) for bucket in buckets) <= 2
    assert sum(len(bucket) for bucket in buckets) == 150
    assert {document.index for bucket in buckets for document in bucket} == set(range(150))


def test_blocked_documents_are_quarantined() -> None:
    documents = [
        build.CorpusDocument(
            index=index,
            filename=f"{index:04d}_doc.txt",
            kind="doc",
            source_type="EVIDENCE",
            text=f"Доказательство номер {index}.",
            empty=False,
            duplicate_of=None,
        )
        for index in range(9)
    ]
    blocked = build.CorpusDocument(
        index=99,
        filename="0099_motion.txt",
        kind="hodataystvo",
        source_type="MOTION",
        text="Защитник обвиняемого заявляет ходатайство.",
        empty=False,
        duplicate_of=None,
    )
    units = [[document] for document in documents] + [[blocked]]
    policy = {
        document.index: build.DocumentPolicy(external=True, clean=True, harmful=False)
        for document in documents
    }
    policy[99] = build.DocumentPolicy(external=True, clean=False, harmful=True)
    buckets, built, quarantine = build._split_by_sendable(units, 3, policy)

    assert built == 3
    assert quarantine == 2
    assert blocked in buckets[2]
    assert all(bucket for bucket in buckets)
    assert sum(len(bucket) for bucket in buckets) == 10
    assert all(
        any(policy[document.index].clean for document in bucket)
        for bucket in buckets[:quarantine]
    )


def test_more_cases_than_documents_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    small = tmp_path / "small_corpus"
    generate(small, 31)
    manifest = read_manifest(small)
    assert len(manifest) == 35

    payload = build_file(small, tmp_path / "small.json", 100)
    stdout = capsys.readouterr().out
    source = payload["source"]

    # 35 документов, но отправляемых среди них меньше — кейсы сокращаются.
    assert source["cases_built"] == source["sendable_units_total"]
    assert source["cases_built"] < 100
    assert len(payload["cases"]) == source["cases_built"]
    assert sum(source["case_sizes"]) == 35
    assert all(case["documents"] for case in payload["cases"])
    assert all(count > 0 for count in source["case_external_counts"])
    assert "Отправляемых документов меньше, чем кейсов" in stdout
    assert f"собрано {source['cases_built']} из 100" in stdout


def test_output_is_deterministic(corpus: Path, tmp_path: Path) -> None:
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    build_file(corpus, first, 24)
    build_file(corpus, second, 24)
    assert first.read_bytes() == second.read_bytes()


def _write_minimal_corpus(root: Path, *, expected_text: str | None = None) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "documents").mkdir(exist_ok=True)
    (root / "documents" / "0000_x.txt").write_text("Текст доказательства.\n", encoding="utf-8")
    (root / "manifest.jsonl").write_text(
        json.dumps(
            {
                "index": 0,
                "filename": "0000_x.txt",
                "kind": "x",
                "document_type_hint": "EVIDENCE",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    expected = expected_text
    if expected is None:
        expected = json.dumps(
            {
                "defects": [
                    {
                        "doc_index": 0,
                        "kind": "x",
                        "expected_code": "X_CODE",
                        "marker": "Текст",
                    }
                ]
            },
            ensure_ascii=False,
        )
    (root / "expected.json").write_text(expected, encoding="utf-8")


def test_empty_directory_is_clear_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    code = build.main(["--corpus", str(empty), "--out", str(tmp_path / "out.json")])
    captured = capsys.readouterr()

    assert code == 2
    assert "manifest.jsonl" in captured.err
    assert "Traceback" not in captured.err


def test_missing_expected_and_documents_are_clear(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "no_expected"
    root.mkdir()
    (root / "manifest.jsonl").write_text("{}\n", encoding="utf-8")
    (root / "documents").mkdir()
    assert build.main(["--corpus", str(root), "--out", str(tmp_path / "a.json")]) == 2
    assert "expected.json" in capsys.readouterr().err

    no_documents = tmp_path / "no_documents"
    no_documents.mkdir()
    (no_documents / "manifest.jsonl").write_text("{}\n", encoding="utf-8")
    (no_documents / "expected.json").write_text('{"defects": []}', encoding="utf-8")
    assert build.main(["--corpus", str(no_documents), "--out", str(tmp_path / "b.json")]) == 2
    assert "documents/" in capsys.readouterr().err


def test_broken_json_is_clear(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "broken"
    _write_minimal_corpus(root, expected_text='{"defects": [')
    code = build.main(["--corpus", str(root), "--out", str(tmp_path / "out.json")])
    captured = capsys.readouterr()
    assert code == 2
    assert "expected.json" in captured.err
    assert "невалидный JSON" in captured.err
    assert "Traceback" not in captured.err


def test_broken_manifest_line_is_clear(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "broken_manifest"
    _write_minimal_corpus(root)
    (root / "manifest.jsonl").write_text("{not json}\n", encoding="utf-8")
    code = build.main(["--corpus", str(root), "--out", str(tmp_path / "out.json")])
    captured = capsys.readouterr()
    assert code == 2
    assert "manifest.jsonl" in captured.err
    assert "строка 1" in captured.err


def test_defect_with_unknown_document_is_clear(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "unknown_defect"
    _write_minimal_corpus(
        root,
        expected_text=json.dumps(
            {"defects": [{"doc_index": 99, "expected_code": "MISSING", "marker": "x"}]},
            ensure_ascii=False,
        ),
    )
    code = build.main(["--corpus", str(root), "--out", str(tmp_path / "out.json")])
    captured = capsys.readouterr()
    assert code == 2
    assert "99" in captured.err
    assert "doc_index" in captured.err


def test_corpus_without_sendable_documents_is_clear(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "no_sendable"
    _write_minimal_corpus(root)
    (root / "documents" / "0000_x.txt").write_text(
        "ПРОТОКОЛ допроса свидетеля.\n", encoding="utf-8"
    )
    (root / "manifest.jsonl").write_text(
        json.dumps(
            {
                "index": 0,
                "filename": "0000_x.txt",
                "kind": "x",
                "document_type_hint": "PROTOCOL",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    code = build.main(["--corpus", str(root), "--out", str(tmp_path / "out.json")])
    captured = capsys.readouterr()

    assert code == 2
    assert "пригодных для внешней модели" in captured.err
    assert "Traceback" not in captured.err


def test_manifest_filename_cannot_escape_corpus(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "escape"
    _write_minimal_corpus(root)
    (root / "manifest.jsonl").write_text(
        json.dumps({"index": 0, "filename": "../secret.txt"}) + "\n",
        encoding="utf-8",
    )
    code = build.main(["--corpus", str(root), "--out", str(tmp_path / "out.json")])
    captured = capsys.readouterr()
    assert code == 2
    assert "именем файла" in captured.err


def test_cli_runs_as_script(corpus: Path, tmp_path: Path) -> None:
    out = tmp_path / "cli_cases.json"
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--corpus",
            str(corpus),
            "--cases",
            "7",
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = read_json(out)
    assert len(payload["cases"]) == 7
    assert payload["source"]["cases_built"] == 7
    assert out.read_text(encoding="utf-8").endswith("\n")
