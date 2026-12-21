from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "verify_draft_artifact.py"


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _write_artifact(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "artifact.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _base_artifact() -> dict:
    return {
        "case_id": "case-1",
        "preflight_decision": "READY",
        "document_completed": True,
        "sections": [
            {"key": "introductory", "title": "Вводная часть", "text": "Суд рассмотрел дело по иску.", "status": "GENERATED"},
            {"key": "descriptive", "title": "Описательная часть", "text": "Истец просил взыскать 1000 рублей.", "status": "GENERATED"},
            {"key": "objections", "title": "Возражения", "text": "Ответчик возражал против иска.", "status": "GENERATED"},
            {"key": "established", "title": "Установлено", "text": "Суд установил факт передачи суммы 1000 рублей.", "status": "GENERATED"},
            {"key": "motivating", "title": "Мотивировочная часть", "text": "Суд считает иск обоснованным и подлежащим удовлетворению на 1000 рублей.", "status": "GENERATED"},
            {"key": "operative", "title": "Резолютивная часть", "text": "Взыскать 1000 рублей.", "status": "GENERATED"},
        ],
        "sources": {"isk.txt": "Истец просил взыскать 1000 рублей. Суд установил долг. Факт передачи суммы подтверждён."},
        "citations": [{"document": "isk.txt", "quote": "взыскать 1000 рублей"}],
        "claims": [{"claim": "Долг подтверждён", "refs": [{"document": "isk.txt", "quote": "Суд установил долг"}]}],
    }


def test_valid_artifact_exit_0(tmp_path: Path) -> None:
    artifact = _base_artifact()
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path)])
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
    assert "OK" in result.stdout
    assert "REVIEW REQUIRED" not in result.stdout


def test_blocking_cross_section_exit_1(tmp_path: Path) -> None:
    artifact = _base_artifact()
    # Убираем обязательную секцию, чтобы получить MISSING_SECTION (blocking).
    artifact["sections"] = [s for s in artifact["sections"] if s["key"] != "motivating"]
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path)])
    assert result.returncode == 1, result.stderr + "\n" + result.stdout
    assert "REVIEW REQUIRED" in result.stdout
    assert "MISSING_SECTION" in result.stdout


def test_invalid_citation_exit_1(tmp_path: Path) -> None:
    artifact = _base_artifact()
    artifact["citations"] = [{"document": "isk.txt", "quote": "этой цитаты нет в источнике"}]
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path)])
    assert result.returncode == 1, result.stderr + "\n" + result.stdout
    assert "QUOTE_NOT_FOUND" in result.stdout


def test_unsupported_claim_exit_1(tmp_path: Path) -> None:
    artifact = _base_artifact()
    artifact["claims"] = [
        {"claim": "Неподтверждённый факт", "refs": [{"document": "isk.txt", "quote": "нет такой цитаты"}]}
    ]
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path)])
    assert result.returncode == 1, result.stderr + "\n" + result.stdout
    assert "UNSUPPORTED" in result.stdout


def test_empty_sources_and_claims_do_not_crash(tmp_path: Path) -> None:
    artifact = _base_artifact()
    artifact["sources"] = {}
    artifact["citations"] = []
    artifact["claims"] = []
    # Без цитат/клеймов проверка источников не блокирует; cross-section должен пройти.
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path)])
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
    assert "Цитаты для проверки не переданы" in result.stdout
    assert "Утверждения для проверки не переданы" in result.stdout


def test_invalid_json_exit_2(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    result = _run([str(path)])
    assert result.returncode == 2
    assert "Ошибка входных данных" in result.stderr
    assert "Traceback" not in result.stderr
    assert "Traceback" not in result.stdout


def test_missing_file_exit_2(tmp_path: Path) -> None:
    missing = tmp_path / "nope.json"
    result = _run([str(missing)])
    assert result.returncode == 2
    assert "Ошибка входных данных" in result.stderr
    assert "файл не найден" in result.stderr.lower()
    assert "Traceback" not in result.stderr


def test_json_output_is_valid_and_parsable(tmp_path: Path) -> None:
    artifact = _base_artifact()
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path), "--json"])
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
    payload = json.loads(result.stdout)
    assert payload["verdict"] == "OK"
    assert payload["review_required"] is False
    assert payload["case_id"] == "case-1"
    assert payload["source_integrity"]["checked"] == 1
    assert payload["claim_support"]["supported"] == 1
    assert "metrics" in payload


def test_out_creates_report_file(tmp_path: Path) -> None:
    artifact = _base_artifact()
    path = _write_artifact(tmp_path, artifact)
    out_path = tmp_path / "report.md"
    result = _run([str(path), "--out", str(out_path)])
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
    assert out_path.exists()
    content = out_path.read_text(encoding="utf-8")
    assert "# Проверка артефакта проекта документа" in content
    assert "## Метрики (§11.2)" in content


def test_output_does_not_contain_full_source_text(tmp_path: Path) -> None:
    secret = "СЕКРЕТНЫЙ_ТЕКСТ_ИСТОЧНИКА_12345"
    quote_secret = "УНИКАЛЬНАЯ_ЦИТАТА_98765"
    artifact = _base_artifact()
    artifact["sources"] = {"isk.txt": f"Начало. {secret}. {quote_secret}. Конец."}
    artifact["citations"] = [{"document": "isk.txt", "quote": quote_secret}]
    artifact["claims"] = [{"claim": "Факт", "refs": [{"document": "isk.txt", "quote": quote_secret}]}]
    path = _write_artifact(tmp_path, artifact)
    out_path = tmp_path / "report.md"
    result = _run([str(path), "--json", "--out", str(out_path)])
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
    combined = result.stdout + "\n" + result.stderr + "\n" + out_path.read_text(encoding="utf-8")
    assert secret not in combined
    assert quote_secret not in combined


def test_json_output_has_no_document_texts(tmp_path: Path) -> None:
    secret = "ПОЛНЫЙ_ТЕКСТ_ДОКУМЕНТА_НЕ_ДОЛЖЕН_УТЕЧЬ"
    artifact = _base_artifact()
    artifact["sources"] = {"doc.txt": secret}
    artifact["citations"] = [{"document": "doc.txt", "quote": secret}]
    artifact["claims"] = []
    path = _write_artifact(tmp_path, artifact)
    result = _run([str(path), "--json"])
    assert result.returncode in (0, 1)
    payload = json.loads(result.stdout)
    serialized = json.dumps(payload, ensure_ascii=False)
    assert secret not in serialized
    for item in payload["source_integrity"]["results"]:
        assert "quote" not in item
        assert "text" not in item
