"""Импорт выгрузки SUDRF Scraper: идентификатор дела, файлы, маскировка.

Главное, что проверяется: сырой судебный акт не попадает в каталог дел
с ФИО, а номер дела и CUI остаются читаемыми для трассировки.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from scripts.sudrf_import import (  # noqa: E402
    ConvertedCase,
    SkipReason,
    case_id_for,
    convert_record,
    import_records,
    main,
)


def _record(text_length: int = 1200) -> dict[str, object]:
    return {
        "cui": "79RS0001-01-2026-000123-12",
        "caseNumber": "2-123/2026",
        "name": "Биробиджанский районный суд",
        "judge": "Иванов Иван Иванович",
        "region": 79,
        "instance": "FIRST",
        "entryDate": "10.01.2026",
        "resultDate": "20.02.2026",
        "decision": "Иск удовлетворен частично",
        "sides": [
            {"sideType": "Истец", "sideName": "Петров Пётр Петрович"},
            {"sideType": "Ответчик", "sideName": "ООО «Ромашка»"},
        ],
        "steps": [
            {
                "eventDate": "20.02.2026",
                "eventName": "Судебное заседание",
                "eventResult": "Иск удовлетворен",
            }
        ],
        "text": "Именем Российской Федерации. "
        + "Петров Пётр Петрович заключил договор с ООО «Ромашка». " * (text_length // 60),
    }


class TestCaseId:
    def test_case_number_wins(self) -> None:
        assert case_id_for(_record()) == "case-2-123-2026"

    def test_cui_when_no_number(self) -> None:
        record = _record()
        record["caseNumber"] = ""
        assert case_id_for(record).startswith("vm-79rs0001")


class TestConvert:
    def test_names_masked_and_identifiers_kept(self) -> None:
        converted = convert_record(_record(), secret="test-secret")
        assert isinstance(converted, ConvertedCase)
        assert converted.case_id == "case-2-123-2026"
        assert set(converted.files) == {"00_case_info", "05_protocol", "06_court_findings"}

        info = converted.files["00_case_info"]
        assert "<ФИО" in info
        assert "Иванов Иван Иванович" not in info
        assert "79RS0001-01-2026-000123-12" in info
        assert "2-123/2026" in info

        findings = converted.files["06_court_findings"]
        assert "Петров Пётр Петрович" not in findings
        assert "<ФИО" in findings

    def test_short_act_is_skipped(self) -> None:
        record = _record()
        record["text"] = "Слишком короткий текст."
        assert convert_record(record, secret="test-secret") == SkipReason.TOO_SHORT

    def test_empty_text_is_no_text(self) -> None:
        record = _record()
        record["text"] = "   "
        assert convert_record(record, secret="test-secret") == SkipReason.NO_TEXT


class TestMain:
    def test_writes_case_directories(self, tmp_path: Path) -> None:
        source = tmp_path / "dump.json"
        source.write_text(json.dumps(_record(), ensure_ascii=False) + "\n", encoding="utf-8")
        out = tmp_path / "cases"
        assert main(["--input", str(source), "--out", str(out), "--secret", "s"]) == 0
        case_dir = out / "case-2-123-2026"
        assert case_dir.is_dir()
        names = sorted(path.name for path in case_dir.glob("*.txt"))
        assert any(name.endswith("_06_court_findings.txt") for name in names)
        assert any(name.endswith("_00_case_info.txt") for name in names)
        meta_path = case_dir / "source_meta.json"
        assert meta_path.exists()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        assert meta["region"] == 79
        assert meta["instance"] == "FIRST"
        assert meta["source_file"] == str(source)
        assert "imported_at" in meta


class TestCsvImport:
    def test_csv_semicolon_and_aliases(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "cases.csv"
        text = "Именем Российской Федерации. " + ("Суд установил обстоятельства дела. " * 30)
        sides = json.dumps(
            [{"sideType": "Истец", "sideName": "Петров Пётр Петрович"}],
            ensure_ascii=False,
        )
        row = {
            "caseNumber": "2-555/2026",
            "court_name": "Районный суд по CSV",
            "judge": "Сидоров Сидор Сидорович",
            "region": "79",
            "instance": "FIRST",
            "field": "civil",
            "period": "2026-Q1",
            "names": sides,
            "link_card": "https://example.test/card/1",
            "connected_links_doc": "https://example.test/doc/1",
            "text": text,
        }
        header = list(row.keys())
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            import csv as _csv

            writer = _csv.DictWriter(fh, fieldnames=header, delimiter=";")
            writer.writeheader()
            writer.writerow(row)

        out = tmp_path / "out"
        counters = import_records(csv_path, out, secret="test-secret")

        assert counters.written == 1
        assert counters.skipped == 0
        case_dir = out / "case-2-555-2026"
        assert case_dir.is_dir()

        info_path = next(case_dir.glob("*_00_case_info.txt"))
        info = info_path.read_text(encoding="utf-8")
        assert "Районный суд по CSV" in info
        assert "Петров Пётр Петрович" not in info
        assert "<ФИО" in info
        assert "https://example.test/card/1" in info
        assert "https://example.test/doc/1" in info

        meta = json.loads((case_dir / "source_meta.json").read_text(encoding="utf-8"))
        assert meta["field"] == "civil"
        assert meta["region"] == "79"
        assert meta["instance"] == "FIRST"
        assert meta["period"] == "2026-Q1"
        assert meta["source_file"] == str(csv_path)
        assert "imported_at" in meta
        assert "Петров" not in json.dumps(meta, ensure_ascii=False)


class TestEmptyJson:
    def test_empty_json_warns_and_counts_zero(self, tmp_path: Path, capsys) -> None:
        source = tmp_path / "empty.json"
        source.write_text("", encoding="utf-8")
        out = tmp_path / "out"

        counters = import_records(source, out, secret="test-secret")
        captured = capsys.readouterr()

        assert counters.written == 0
        assert counters.skipped == 0
        assert counters.as_dict() == {
            "written": 0,
            "no_text": 0,
            "too_short": 0,
            "mask_unsafe": 0,
            "duplicate": 0,
            "parse_error": 0,
        }
        assert "предупреждение" in captured.out.lower()
        assert "записей не найдено" in captured.out.lower()

    def test_empty_array_json_warns(self, tmp_path: Path, capsys) -> None:
        source = tmp_path / "empty-array.json"
        source.write_text("[]", encoding="utf-8")
        out = tmp_path / "out"

        counters = import_records(source, out, secret="test-secret")
        captured = capsys.readouterr()

        assert counters.written == 0
        assert counters.skipped == 0
        assert "предупреждение" in captured.out.lower()


class TestCounters:
    def test_separate_skip_counters(self, tmp_path: Path) -> None:
        good_text = "Именем Российской Федерации. " + ("Текст судебного акта. " * 40)
        source = tmp_path / "mixed.jsonl"
        rows = [
            {"caseNumber": "1-1/2026", "text": ""},
            {"caseNumber": "1-2/2026", "text": "коротко"},
            {"caseNumber": "1-3/2026", "name": "Суд", "text": good_text},
            {"caseNumber": "1-3/2026", "name": "Суд", "text": good_text},
        ]
        source.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
            encoding="utf-8",
        )
        out = tmp_path / "out"
        counters = import_records(source, out, secret="test-secret")

        assert counters.written == 1
        assert counters.no_text == 1
        assert counters.too_short == 1
        assert counters.duplicate == 1
        assert counters.mask_unsafe == 0
        assert counters.parse_error == 0

    def test_parse_error_counted(self, tmp_path: Path) -> None:
        source = tmp_path / "bad.jsonl"
        good_text = "Именем Российской Федерации. " + ("Текст судебного акта. " * 40)
        source.write_text(
            '{"caseNumber":"1-1/2026","text":"' + good_text + '"}\n{bad json\n',
            encoding="utf-8",
        )
        out = tmp_path / "out"
        counters = import_records(source, out, secret="test-secret")

        assert counters.written == 1
        assert counters.parse_error == 1
