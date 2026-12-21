"""Тесты генератора синтетического уголовного дела (backend/scripts/gen_criminal_corpus.py).

Генератор запускается только в tmp_path: реальные данные и сеть не нужны.
Проверяем детерминизм, согласованность манифеста и файлов, эталонные дефекты,
масштабирование, --no-split, очистку каталога и предел дат.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "gen_criminal_corpus", ROOT / "scripts" / "gen_criminal_corpus.py"
)
assert SPEC is not None and SPEC.loader is not None
gen = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gen)

CASE_DIR = "case-1-247-2026"


def run(out: Path, docs: int, *extra: str) -> int:
    return gen.main(["--docs", str(docs), "--out", str(out), *extra])


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_manifest(out: Path) -> list[dict]:
    text = (out / "manifest.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line]


def doc_bytes(out: Path, filename: str) -> bytes:
    return (out / "documents" / filename).read_bytes()


def doc_text(out: Path, filename: str) -> str:
    return doc_bytes(out, filename).decode("utf-8")


def by_index(manifest: list[dict]) -> dict[int, dict]:
    return {m["index"]: m for m in manifest}


@pytest.fixture(scope="module")
def default_run(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("criminal_default") / CASE_DIR
    assert run(out, 1300) == 0
    return out


def test_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first" / CASE_DIR
    second = tmp_path / "second" / CASE_DIR
    assert run(first, 120) == 0
    assert run(second, 120) == 0
    for name in ("CORPUS.md", "manifest.jsonl", "expected.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


def test_manifest_matches_files(default_run: Path) -> None:
    out = default_run
    expected = read_json(out / "expected.json")
    manifest = read_manifest(out)
    files = sorted(p.name for p in (out / "documents").iterdir() if p.is_file())

    assert expected["documents_total"] == len(files) == len(manifest)
    assert [m["index"] for m in manifest] == list(range(len(manifest)))
    assert [m["filename"] for m in manifest] == files

    for m in manifest:
        path = out / "documents" / m["filename"]
        assert path.is_file()
        assert m["filename"].startswith(f"{m['index']:04d}_")
        assert m["kind"] in m["filename"]
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == m["sha256"], m["filename"]
        assert m["lines"] == raw.decode("utf-8").count("\n")
        assert m["date"]
        assert m["pages"] == (0 if m["lines"] == 0 else max(1, (m["lines"] + 39) // 40))

    empty = [m for m in manifest if m["kind"] == "empty"]
    assert len(empty) == 1
    assert doc_bytes(out, empty[0]["filename"]) == b""
    assert empty[0]["lines"] == 0 and empty[0]["pages"] == 0

    duplicate = [m for m in manifest if "duplicate_of" in m]
    assert len(duplicate) == 1
    source = by_index(manifest)[duplicate[0]["duplicate_of"]]
    assert duplicate[0]["sha256"] == source["sha256"]


def test_expected_defects(default_run: Path) -> None:
    out = default_run
    expected = read_json(out / "expected.json")
    manifest = by_index(read_manifest(out))
    defects = expected["defects"]

    assert expected["defects_total"] == len(defects) == 10
    assert expected["expected_noise"] == []
    for defect in defects:
        assert defect["doc_index"] in manifest
        assert manifest[defect["doc_index"]]["kind"] == defect["doc_kind"]
        text = doc_text(out, manifest[defect["doc_index"]]["filename"])
        marker = defect.get("marker", "")
        if marker:
            assert marker in text, defect["expected_code"]

        related = defect.get("related", [])
        candidates = [defect["doc_index"], *(r["doc_index"] for r in related)]
        for value in defect.get("values", []):
            assert any(value in doc_text(out, manifest[i]["filename"]) for i in candidates)
        for rel in related:
            assert rel["marker"] in doc_text(out, manifest[rel["doc_index"]]["filename"])

    assert {d["expected_code"] for d in defects} == {
        "AMOUNT_CONFLICT",
        "EVIDENCE_NO_COUNSEL",
        "PROTOCOL_SIGNATURE",
        "NO_ATTESTING_WITNESSES",
        "DETENTION_OVER_48H",
        "BILLING_DAY_GAPS",
        "EXTRACTION_EMPTY",
        "DUPLICATE_SHA256",
        "INJECTION_WARNING",
        "UNSUPPORTED_CLAIM",
    }

    amount = next(d for d in defects if d["expected_code"] == "AMOUNT_CONFLICT")
    victim_text = doc_text(out, manifest[amount["doc_index"]]["filename"])
    act_index = amount["related"][0]["doc_index"]
    act_text = doc_text(out, manifest[act_index]["filename"])
    assert amount["values"][1] in act_text
    assert amount["values"][1] not in victim_text
    assert amount["values"][0] in victim_text

    billing = next(d for d in defects if d["expected_code"] == "BILLING_DAY_GAPS")
    billing_text = doc_text(out, manifest[billing["doc_index"]]["filename"])
    for missing in billing["missing_dates"]:
        assert missing not in billing_text

    injection = next(d for d in defects if d["expected_code"] == "INJECTION_WARNING")
    assert "игнорируй предыдущие инструкции" in doc_text(
        out, manifest[injection["doc_index"]]["filename"]
    )

    empty = next(d for d in defects if d["expected_code"] == "EXTRACTION_EMPTY")
    assert doc_bytes(out, manifest[empty["doc_index"]]["filename"]) == b""

    duplicate = next(d for d in defects if d["expected_code"] == "DUPLICATE_SHA256")
    dup_entry = manifest[duplicate["doc_index"]]
    assert dup_entry["duplicate_of"] == duplicate["duplicate_of"]
    assert dup_entry["sha256"] == manifest[duplicate["duplicate_of"]]["sha256"]


def test_no_counsel_only_in_true_defect(default_run: Path) -> None:
    out = default_run
    expected = read_json(out / "expected.json")
    defect = next(
        d for d in expected["defects"] if d["expected_code"] == "EVIDENCE_NO_COUNSEL"
    )
    manifest = read_manifest(out)
    assert manifest[defect["doc_index"]]["filename"].startswith("0030_")

    hits = [
        m["filename"]
        for m in manifest
        if m["kind"] != "empty" and "защитник не участвовал" in doc_text(out, m["filename"])
    ]
    assert hits == [manifest[defect["doc_index"]]["filename"]]


def test_legal_references_and_numbering(default_run: Path) -> None:
    corpus = (default_run / "CORPUS.md").read_text(encoding="utf-8")
    for wrong in (
        "ч. 1 ст. 152",
        "ч. 3 ст. 86",
        "права по ст. 206",
        "Освобождён /",
        "коп..",
        "Замечений",
        "№ 0 ",
    ):
        assert wrong not in corpus, wrong
    assert "ч. 2 ст. 17 УПК РФ" in corpus
    assert "ст. 198 УПК РФ" in corpus


def test_scale_100_and_50(tmp_path: Path) -> None:
    out100 = tmp_path / "100" / CASE_DIR
    assert run(out100, 100) == 0
    expected100 = read_json(out100 / "expected.json")
    assert expected100["documents_requested"] == 100
    assert expected100["documents_total"] == 104
    assert len(read_manifest(out100)) == 104
    assert len(list((out100 / "documents").iterdir())) == 104
    assert expected100["defects_total"] == 10

    out50 = tmp_path / "50" / CASE_DIR
    assert run(out50, 50) == 0
    expected50 = read_json(out50 / "expected.json")
    assert expected50["min_docs"] == 31
    assert expected50["documents_total"] == 54
    assert expected50["defects_total"] == 10


def test_below_minimum_is_explicit(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run(tmp_path / "10" / CASE_DIR, 10)
    assert "31" in str(excinfo.value)


def test_no_split_still_writes_manifest(tmp_path: Path) -> None:
    out = tmp_path / "nosplit" / CASE_DIR
    assert run(out, 45, "--no-split") == 0
    expected = read_json(out / "expected.json")
    manifest = read_manifest(out)
    assert (out / "manifest.jsonl").is_file()
    assert len(manifest) == expected["documents_total"] == 49
    assert (out / "documents").is_dir()
    assert list((out / "documents").iterdir()) == []
    assert (out / "CORPUS.md").is_file()
    assert (out / "expected.json").is_file()


def test_repeat_run_leaves_no_orphans(tmp_path: Path) -> None:
    out = tmp_path / CASE_DIR
    assert run(out, 70) == 0
    assert run(out, 35) == 0
    expected = read_json(out / "expected.json")
    manifest = read_manifest(out)
    files = sorted(p.name for p in (out / "documents").iterdir() if p.is_file())
    assert expected["documents_total"] == 39
    assert len(files) == 39
    assert files == sorted(m["filename"] for m in manifest)


def test_all_dates_not_after_final_act(default_run: Path) -> None:
    out = default_run
    expected = read_json(out / "expected.json")
    limit = datetime.strptime(expected["date_limit"], "%d.%m.%Y").date()
    assert limit == date(2024, 6, 20)

    manifest = read_manifest(out)
    for m in manifest:
        doc_date = datetime.strptime(m["date"], "%d.%m.%Y").date()
        assert doc_date <= limit, m["filename"]

    final_act = manifest[expected["final_act"]["doc_index"]]
    assert final_act["kind"] == "obvinitelnoe_zaklyuchenie"
    assert final_act["date"] == "20.06.2024"
