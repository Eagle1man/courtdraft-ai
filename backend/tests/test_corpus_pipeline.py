"""Импорт корпуса: гейты, реестр, обезличивание, запись."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.corpus.classify import ClassificationError, normalize_code
from app.corpus.errors import CorpusError, LicenseError, RegistryError
from app.corpus.pipeline import build_corpus
from app.corpus.readers import read_source
from app.verification.laws import LawRegistry
from tests.corpus_fixtures import (
    CODEX_TEXT,
    FIXED_NOW,
    MASK_SECRET,
    norm_record,
    options_for,
    practice_record,
    write_json,
    write_license,
)


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _build(tmp_path: Path, inputs: list[Path], **kwargs: Any):  # type: ignore[no-untyped-def]
    return build_corpus(options_for(tmp_path, inputs, **kwargs))


class TestUnverifiedBasis:
    def test_manifest_says_not_verified(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = build_corpus(
            options_for(
                tmp_path,
                [source],
                no_license=True,
                license_waiver="основание не предоставлено",
            )
        )
        basis = result.manifest.license
        assert basis["verified"] is False
        assert "разрешение не проверено" in basis["status"]
        assert basis["document"] == "основание не предоставлено"
        assert result.manifest.training_allowed is False
        assert any("не проверено" in item for item in result.manifest.warnings)

    def test_unverified_training_requires_explicit_flag(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = build_corpus(
            options_for(tmp_path, [source], no_license=True, waiver_training=True)
        )
        assert result.manifest.training_allowed is True
        assert (tmp_path / "out" / "finetune" / "cpt_laws.jsonl").exists()

    def test_cli_without_license_reports_status(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.import_corpus import main

        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        monkeypatch.setenv("CORPUS_PSEUDONYM_SECRET", MASK_SECRET)
        code = main(
            [
                "--input",
                str(source),
                "--out",
                str(tmp_path / "cli-out"),
                "--license-waiver",
                "основание не предоставлено",
            ]
        )
        assert code == 0
        manifest = json.loads(
            (tmp_path / "cli-out" / "manifest.json").read_text(encoding="utf-8")
        )
        assert manifest["license"]["verified"] is False


class TestLicenseGate:
    def test_machine_processing_required(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path, "laws.json", {"documents": [norm_record()]}
        )
        license_path = write_license(tmp_path, machine=False)
        with pytest.raises(LicenseError, match="машинную обработку"):
            _build(tmp_path, [source], license_path=license_path)
        assert not (tmp_path / "out").exists()

    def test_unknown_license_field_rejected(self, tmp_path: Path) -> None:
        license_path = tmp_path / "bad_license.json"
        license_path.write_text(
            json.dumps({"allows_machine_processsing": True}), encoding="utf-8"
        )
        with pytest.raises(LicenseError):
            _build(tmp_path, [], license_path=license_path)

    def test_missing_license_file(self, tmp_path: Path) -> None:
        with pytest.raises(LicenseError, match="не найден"):
            _build(tmp_path, [], license_path=tmp_path / "nope.json")

    def test_training_denied_skips_finetune(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = _build(
            tmp_path,
            [source],
            license_path=write_license(tmp_path, training=False),
        )
        assert result.manifest.training_allowed is False
        out = tmp_path / "out"
        assert not (out / "finetune").exists()
        assert (out / "rag" / "laws.jsonl").exists()
        assert any("обучение моделей" in item for item in result.manifest.warnings)

    def test_no_redistribution_warning(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = _build(tmp_path, [source])
        assert any("распространение" in item for item in result.manifest.warnings)


class TestClassification:
    def test_norm_and_practice_split(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "mixed.json",
            {"documents": [norm_record(), practice_record(article="105")]},
        )
        result = _build(tmp_path, [source])
        assert len(result.norms) == 1
        assert len(result.practice) == 1
        assert result.manifest.counts["norms"] == 1
        assert result.manifest.counts["practice"] == 1

    def test_unclassified_text_rejected(self, tmp_path: Path) -> None:
        source = tmp_path / "unknown.txt"
        source.write_text("Произвольный текст без маркеров и кодекса.", encoding="utf-8")
        with pytest.raises(ClassificationError, match="не удалось отнести"):
            _build(tmp_path, [source])

    def test_explicit_kind_for_codex_txt(self, tmp_path: Path) -> None:
        source = tmp_path / "uk.txt"
        source.write_text(CODEX_TEXT, encoding="utf-8")
        result = _build(
            tmp_path,
            [source],
            default_kind="law",
            default_code="УК",
            skip_registry=True,
        )
        assert {item.article for item in result.norms} == {"105", "106"}
        assert all("art" in item.provenance.locator for item in result.norms)
        assert all(item.effective_from is None for item in result.norms)

    def test_unknown_code_rejected(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {"documents": [norm_record(code="ИНОЕ")]},
        )
        with pytest.raises(CorpusError, match="не входит в проверяемый список"):
            _build(tmp_path, [source])

    def test_code_normalization(self) -> None:
        assert normalize_code("УК РФ") == "УК"
        assert normalize_code("Уголовно-процессуальный кодекс РФ") == "УПК"
        assert normalize_code("КоАП РФ") == "КоАП"


class TestRegistry:
    def test_registry_loadable_by_law_registry(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = _build(tmp_path, [source])
        assert "uk.json" in result.registry
        registry = LawRegistry.load(tmp_path / "out" / "registry")
        assert registry.contains("УК", "105")
        assert registry.in_force("УК", "105", FIXED_NOW.date())

    def test_missing_effective_date_blocks_registry(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {"documents": [norm_record(effective_from="")]},
        )
        with pytest.raises(RegistryError, match="даты вступления"):
            _build(tmp_path, [source])

    def test_skip_registry_keeps_rag(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {"documents": [norm_record(effective_from="")]},
        )
        result = _build(tmp_path, [source], skip_registry=True)
        out = tmp_path / "out"
        assert (out / "rag" / "laws.jsonl").exists()
        assert not (out / "registry" / "uk.json").exists()
        assert result.manifest.counts["registry_articles"] == 0

    def test_missing_title_blocks_registry(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {"documents": [norm_record(title="")]},
        )
        with pytest.raises(RegistryError, match="нет названия статьи"):
            _build(tmp_path, [source])

    def test_edition_conflict_requires_selection(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {
                "documents": [
                    norm_record(
                        text=CODEX_TEXT,
                        effective_from="1997-01-01",
                        effective_to="2011-12-31",
                        edition="ред. 1997",
                    ),
                    norm_record(
                        text="2. Другая редакция статьи о убийстве.",
                        effective_from="2012-01-01",
                        edition="ред. 2012",
                    ),
                ]
            },
        )
        with pytest.raises(RegistryError, match="несколько редакций"):
            _build(tmp_path, [source])

        result = _build(tmp_path, [source], registry_edition="ред. 2012")
        assert result.manifest.counts["registry_articles"] == 1
        assert len(result.norms) == 2

    def test_effective_dates_in_rag_payload(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {"documents": [norm_record(effective_to="2030-01-01")]},
        )
        _build(tmp_path, [source])
        rows = _jsonl(tmp_path / "out" / "rag" / "laws.jsonl")
        assert rows[0]["effective_from"] == "1997-01-01"
        assert rows[0]["effective_to"] == "2030-01-01"


class TestDeduplication:
    def test_exact_duplicate_removed(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {"documents": [norm_record(), norm_record()]},
        )
        result = _build(tmp_path, [source])
        assert len(result.norms) == 1
        assert len(result.duplicates) == 1
        assert _jsonl(tmp_path / "out" / "duplicates.jsonl")[0]["reason"]

    def test_same_edition_different_text_rejected(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "laws.json",
            {
                "documents": [
                    norm_record(text="1. Первый текст нормы о убийстве."),
                    norm_record(text="1. Совсем другой текст нормы."),
                ]
            },
        )
        with pytest.raises(CorpusError, match="две разные версии текста"):
            _build(tmp_path, [source])


class TestPseudonymization:
    def test_practice_masked(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "practice.json", {"documents": [practice_record()]})
        result = _build(tmp_path, [source])
        row = _jsonl(tmp_path / "out" / "rag" / "practice.jsonl")[0]
        assert "<ФИО" in row["text"]
        assert "Иванов Иван Иванович" not in row["text"]
        assert row["pii_tokens"]
        assert row["case_ref"] and row["case_ref"] != "1-245/2026"
        assert row["case_kind"] == "criminal"
        assert row["decision_date"] == "2026-03-12"
        assert result.manifest.counts["practice_without_pii_tokens"] == 0

    def test_no_raw_pii_in_any_output(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "practice.json", {"documents": [practice_record()]})
        _build(tmp_path, [source])
        for path in (tmp_path / "out").rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                assert "Иванов Иван Иванович".encode() not in data
                assert b"1-245/2026" not in data

    def test_known_names_file(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "practice.json",
            {
                "documents": [
                    practice_record(
                        text=(
                            "Именем Российской Федерации\n"
                            "УСТАНОВИЛ: свидетель показал, что Сидоров Петр "
                            "присутствовал. РЕШИЛ: отказать."
                        )
                    )
                ]
            },
        )
        names = tmp_path / "names.txt"
        names.write_text("Сидоров Петр\n", encoding="utf-8")
        result = _build(tmp_path, [source], known_names=("Сидоров Петр",))
        assert "Сидоров Петр" not in result.practice[0].text


class TestOutputs:
    def test_rag_sft_split(self, tmp_path: Path) -> None:
        source = write_json(
            tmp_path,
            "mixed.json",
            {"documents": [norm_record(), practice_record()]},
        )
        _build(tmp_path, [source])
        out = tmp_path / "out"
        assert (out / "rag" / "laws.jsonl").exists()
        assert (out / "rag" / "practice.jsonl").exists()
        assert (out / "finetune" / "cpt_laws.jsonl").exists()
        assert (out / "finetune" / "cpt_practice.jsonl").exists()
        assert (out / "provenance.jsonl").exists()
        assert (out / "manifest.json").exists()
        assert _jsonl(out / "finetune" / "cpt_laws.jsonl")[0]["text"].startswith(
            "УК РФ, ст. 105."
        )

    def test_manifest_hashes_match_files(self, tmp_path: Path) -> None:
        import hashlib

        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = _build(tmp_path, [source])
        manifest = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["corpus_version"] == result.manifest.corpus_version
        assert len(manifest["files"][0]["sha256"]) == 64
        for output in manifest["outputs"]:
            data = (tmp_path / "out" / output["name"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == output["sha256"]
        assert "Убийство" not in json.dumps(manifest, ensure_ascii=False)

    def test_source_hash_in_provenance(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        read = read_source(source)
        _build(tmp_path, [source])
        row = _jsonl(tmp_path / "out" / "provenance.jsonl")[0]
        assert row["source"]["sha256"] == read.sha256
        assert row["source"]["file"] == "laws.json"

    def test_license_file_excluded(self, tmp_path: Path) -> None:
        write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        license_path = write_license(tmp_path)
        result = _build(tmp_path, [tmp_path], license_path=license_path)
        assert [item.name for item in result.manifest.files] == ["laws.json"]

    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        result = _build(tmp_path, [source], dry_run=True)
        assert result.manifest.counts["norms"] == 1
        assert not (tmp_path / "out").exists()

    def test_nonempty_output_requires_overwrite(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        out = tmp_path / "out"
        out.mkdir()
        (out / "old.txt").write_text("старый корпус", encoding="utf-8")
        with pytest.raises(CorpusError, match="не пуст"):
            _build(tmp_path, [source])
        _build(tmp_path, [source], overwrite=True)
        assert not (out / "old.txt").exists()

    def test_outputs_deterministic(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        first = _build(tmp_path, [source])
        second = _build(tmp_path, [source], overwrite=True)
        assert (
            first.manifest.corpus_version == second.manifest.corpus_version
        )
        assert first.registry["uk.json"] == second.registry["uk.json"]

    def test_install_registry_requires_conflict_confirmation(self, tmp_path: Path) -> None:
        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        target = tmp_path / "laws"
        target.mkdir()
        (target / "uk.json").write_text("другая версия", encoding="utf-8")
        with pytest.raises(CorpusError, match="уже есть другие версии"):
            _build(tmp_path, [source], install_registry_dir=target)
        _build(
            tmp_path,
            [source],
            install_registry_dir=target,
            overwrite_registry=True,
            overwrite=True,
        )
        assert "Убийство" in (target / "uk.json").read_text(encoding="utf-8")


class TestCli:
    def test_cli_success(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.import_corpus import main

        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        license_path = write_license(tmp_path)
        monkeypatch.setenv("CORPUS_PSEUDONYM_SECRET", MASK_SECRET)
        code = main(
            [
                "--input",
                str(source),
                "--license",
                str(license_path),
                "--out",
                str(tmp_path / "cli-out"),
            ]
        )
        assert code == 0
        assert (tmp_path / "cli-out" / "manifest.json").exists()

    def test_cli_license_failure(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.import_corpus import main

        source = write_json(tmp_path, "laws.json", {"documents": [norm_record()]})
        license_path = write_license(tmp_path, machine=False)
        monkeypatch.setenv("CORPUS_PSEUDONYM_SECRET", MASK_SECRET)
        code = main(
            [
                "--input",
                str(source),
                "--license",
                str(license_path),
                "--out",
                str(tmp_path / "cli-out"),
            ]
        )
        assert code == 2
        assert not (tmp_path / "cli-out").exists()
