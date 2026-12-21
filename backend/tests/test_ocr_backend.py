"""Опциональный OCR-бэкенд: Tesseract остаётся по умолчанию, OCRia включается явно."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest

from app.config import OCRBackendName, Settings
from app.ingestion import ocr as ocr_module
from app.ingestion.ocr import OCRIA_ENGINE, OcrUnavailableError, ocr_document, ocria_pdf

TABLE_TEXT = (
    "| Сторона | ФИО | Сумма, руб. |\n"
    "|---|---|---|\n"
    "| Истец | Иванов Иван Иванович | 10 263,29 |\n"
)


def _pdf_bytes() -> bytes:
    document = pymupdf.open()
    document.new_page()
    data = document.tobytes()
    document.close()
    return data


def _installed_model() -> SimpleNamespace:
    return SimpleNamespace(name="ocria-nano", complete=True, version="1.0.0")


def test_default_backend_is_tesseract(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OCR_BACKEND", raising=False)
    settings = Settings(_env_file=None)
    assert settings.ocr_backend is OCRBackendName.TESSERACT
    assert settings.ocria_tables is False


def test_ocria_tables_flag_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Документированная переменная OCRIA_TABLES обязательно читается из env."""

    monkeypatch.setenv("OCRIA_TABLES", "true")
    monkeypatch.delenv("OCR_BACKEND", raising=False)
    settings = Settings(_env_file=None)
    assert settings.ocria_tables is True


def test_ocr_document_keeps_tesseract_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_ocr_pdf(data: bytes, **kwargs: Any) -> ocr_module.OcrResult:
        calls.append(kwargs)
        return ocr_module.OcrResult(engine="tesseract")

    monkeypatch.setattr(ocr_module, "ocr_pdf", fake_ocr_pdf)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'tess.db').as_posix()}",
    )

    result = ocr_document(_pdf_bytes(), settings=settings)

    assert result.engine == "tesseract"
    assert calls
    assert calls[0]["languages"] == settings.ocr_languages
    assert calls[0]["dpi"] == settings.ocr_dpi


def test_ocria_returns_markdown_tables_and_marks_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "det.onnx").write_bytes(b"stub")
    captured: dict[str, Any] = {}

    class FakeLiteParse:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        def parse(self, path: str) -> SimpleNamespace:
            assert Path(path).is_file()
            return SimpleNamespace(text=f"--- Page 1 ---\n{TABLE_TEXT}")

    fake_module = SimpleNamespace(
        LiteParse=FakeLiteParse,
        models=SimpleNamespace(list=lambda: [_installed_model()]),
    )
    monkeypatch.setitem(sys.modules, "liteparse", fake_module)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'ocria.db').as_posix()}",
        ocr_backend=OCRBackendName.OCRIA,
        ocria_tables=True,
        ocria_models_dir=models_dir,
        ocria_dpi=150,
    )

    result = ocria_pdf(_pdf_bytes(), settings=settings)

    assert result.engine == OCRIA_ENGINE
    assert len(result.pages) == 1
    assert TABLE_TEXT.strip() in result.pages[0].text
    assert result.pages[0].metadata["tables"] is True
    assert captured["output_format"] == "markdown"
    assert captured["ocr_backend"] == OCRIA_ENGINE
    assert captured["num_workers"] == 1


def test_ocria_fails_closed_without_local_weights(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_module = SimpleNamespace(
        LiteParse=object,
        models=SimpleNamespace(list=lambda: [_installed_model()]),
    )
    monkeypatch.setitem(sys.modules, "liteparse", fake_module)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'missing.db').as_posix()}",
        ocr_backend=OCRBackendName.OCRIA,
        ocria_models_dir=tmp_path / "absent",
    )

    with pytest.raises(OcrUnavailableError, match="веса"):
        ocr_document(_pdf_bytes(), settings=settings)
