"""OCR сканированных PDF: локально, без облака.

Зачем: скан без текстового слоя раньше давал `characters = 0` и документ
не приносил в проект ничего, хотя выглядел загруженным. Пустой документ
и документ, который не смогли прочитать, — разные факты, и молчать о
втором нельзя.

Реализация намеренно узкая:

- страницы растеризует PyMuPDF (без внешних программ);
- распознаёт Tesseract с языками из `OCR_LANGUAGES` (по умолчанию
  `rus+eng`): для русских судебных документов он даёт читаемый текст, а
  весит десятки мегабайт вместе с языками;
- если Tesseract или язык не установлены, поднимается `OcrUnavailableError`
  с конкретной причиной — вызывающий код обязан показать её, а не
  оставить документ пустым.

Почему не модель-транскрайбер: OCR — это не генерация, здесь нельзя
«додумать» слово. Tesseract ошибается предсказуемо, а его ошибки видны
в тексте и не выглядят как факты дела.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess  # noqa: S404 - проверка версии и языков Tesseract
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from app.config import OCRBackendName, Settings

ENGINE = "tesseract"
OCRIA_ENGINE = "ocria-nano"
logger = logging.getLogger(__name__)


class OcrUnavailableError(RuntimeError):
    """OCR невозможен: нет программы, библиотеки или языка."""


@dataclass(frozen=True)
class OcrPage:
    number: int
    text: str
    confidence: float | None = None
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class OcrResult:
    pages: list[OcrPage] = field(default_factory=list)
    engine: str = ENGINE
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(page.text for page in self.pages)


def _tesseract_binary() -> str:
    """Путь к Tesseract: PATH, затем стандартное место установки.

    Установщик добавляет каталог в PATH, но уже запущенные процессы этого
    не видят — без второго варианта OCR «не находился» бы до перезапуска
    терминала, хотя программа установлена.
    """
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if Path(candidate).exists():
            return candidate
    return ""


def _effective_tessdata_dir(tessdata_dir: str) -> str:
    """Каталог языков, только если он существует на этой машине.

    `.env` переносится между Windows и Linux, и путь вида
    `D:/.../.tessdata` на сервере не существует. Молча передать его в
    Tesseract нельзя: тот ответит «нет языков» и OCR откажет, хотя
    системный набор языков установлен. Поэтому несуществующий каталог
    игнорируется — используется тот, что Tesseract нашёл сам.
    """
    if not tessdata_dir:
        return ""
    if Path(tessdata_dir).is_dir():
        return tessdata_dir
    logger.warning(
        "Каталог tessdata не найден: %s — используется системный", tessdata_dir
    )
    return ""


def _installed_languages(binary: str, tessdata_dir: str = "") -> set[str]:
    command = [binary, "--list-langs"]
    if tessdata_dir:
        command.extend(["--tessdata-dir", tessdata_dir])
    try:
        completed = subprocess.run(  # noqa: S603 - путь получен проверкой
            command,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, ValueError):
        return set()
    lines = (completed.stdout or "").splitlines()
    return {line.strip() for line in lines if line.strip() and " " not in line.strip()}


def availability(languages: str, tessdata_dir: str = "") -> tuple[bool, str]:
    """(можно ли распознавать, причина отказа). Ничего не распознаёт."""
    tessdata_dir = _effective_tessdata_dir(tessdata_dir)
    binary = _tesseract_binary()
    if not binary:
        return False, (
            "Tesseract не найден. Установите его и язык rus "
            "(см. docs/manual-testing.md, раздел про сканы)"
        )
    try:
        import pymupdf  # noqa: F401
        import pytesseract  # type: ignore[import-untyped]  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError as exc:
        return False, (
            f"нет библиотеки для OCR: {exc}. Нужны pymupdf, pillow, pytesseract"
        )

    installed = _installed_languages(binary, tessdata_dir)
    requested = {part.strip() for part in languages.split("+") if part.strip()}
    missing = sorted(requested - installed)
    if missing:
        where = tessdata_dir or "каталоге установки Tesseract"
        return False, (
            f"в {where} нет языков: {', '.join(missing)}; "
            f"есть: {', '.join(sorted(installed)) or 'ничего'}"
        )
    return True, ""


def _ocria_availability(settings: Settings) -> tuple[bool, str]:
    """Проверить локальные веса OCRia без обращения к сети."""

    try:
        from liteparse import models
    except ImportError:
        return False, (
            "OCRia-nano выбран, но liteparse не установлен. "
            "Установите liteparse==2.21.2 и выполните lit models pull ocria-nano"
        )
    models_dir = settings.ocria_models_dir
    if not models_dir.is_dir() or not (models_dir / "det.onnx").is_file():
        return False, (
            f"локальные веса OCRia-nano не найдены в {models_dir}. "
            "Укажите OCRIA_MODELS_DIR на каталог модели"
        )
    try:
        installed = next(
            (item for item in models.list() if item.name == "ocria-nano"), None
        )
    except Exception as exc:  # noqa: BLE001 - внешний пакет не должен ронить приложение
        return False, f"не удалось проверить модель OCRia-nano: {type(exc).__name__}"
    if installed is None:
        return False, (
            "модель OCRia-nano не установлена в liteparse. "
            "Выполните lit models pull ocria-nano"
        )
    if not installed.complete:
        return False, "пакет OCRia-nano неполный, повторите lit models pull ocria-nano"
    return True, ""


def ocria_pdf(data: bytes, *, settings: Settings, max_pages: int | None = None) -> OcrResult:
    """Распознать PDF локальной моделью OCRia-nano через LiteParse.

    Таблицы попадают в текст как Markdown, если включён OCRIA_TABLES.
    Сеть не используется: модель должна быть установлена заранее.
    """

    ok, reason = _ocria_availability(settings)
    if not ok:
        raise OcrUnavailableError(reason)

    import pymupdf
    from liteparse import LiteParse
    from PIL import Image

    result = OcrResult(engine=OCRIA_ENGINE)
    output_format = "markdown" if settings.ocria_tables else "text"
    limit = max_pages if max_pages is not None else settings.ocr_max_pages
    try:
        document = pymupdf.open(stream=data, filetype="pdf")  # type: ignore[no-untyped-call]
    except Exception as exc:  # noqa: BLE001 - повреждённый PDF
        raise OcrUnavailableError(f"PDF не открывается для OCR: {exc}") from exc

    try:
        pages = list(document)  # type: ignore[call-overload]
        if len(pages) > limit:
            result.warnings.append(
                f"PDF содержит {len(pages)} страниц, распознаны первые "
                f"{limit}: остальные не вошли в текст"
            )
        for index, page in enumerate(pages[:limit], start=1):
            pixmap = page.get_pixmap(dpi=settings.ocria_dpi)
            image = Image.frombytes(
                "RGB", (pixmap.width, pixmap.height), pixmap.samples
            )
            with tempfile.TemporaryDirectory(prefix="courtdraft-ocria-") as folder:
                image_path = Path(folder) / f"page-{index}.png"
                image.save(image_path)
                parsed = LiteParse(
                    ocr_backend=OCRIA_ENGINE,
                    output_format=output_format,
                    dpi=settings.ocria_dpi,
                    num_workers=1,
                    quiet=True,
                ).parse(str(image_path))
            text = str(getattr(parsed, "text", "") or "").strip()
            text = "\n".join(
                line for line in text.splitlines() if not line.startswith("--- Page")
            ).strip()
            if len(text) < 20:
                result.warnings.append(
                    f"страница {index}: распознано слишком мало текста "
                    f"({len(text)} символов) — возможно, плохой скан"
                )
            result.pages.append(
                OcrPage(
                    number=index,
                    text=text,
                    metadata={
                        "dpi": settings.ocria_dpi,
                        "ocr_backend": OCRIA_ENGINE,
                        "tables": settings.ocria_tables,
                        "output_format": output_format,
                    },
                )
            )
    finally:
        document.close()  # type: ignore[no-untyped-call]

    return result


def ocr_document(data: bytes, *, settings: Settings) -> OcrResult:
    """Выбрать локальный OCR-движок по настройке, без облачных вызовов."""

    if settings.ocr_backend == OCRBackendName.OCRIA:
        return ocria_pdf(data, settings=settings)
    return ocr_pdf(
        data,
        languages=settings.ocr_languages,
        dpi=settings.ocr_dpi,
        max_pages=settings.ocr_max_pages,
        tessdata_dir=settings.ocr_tessdata_dir,
    )


def ocr_pdf(
    data: bytes,
    *,
    languages: str = "rus+eng",
    dpi: int = 200,
    max_pages: int = 30,
    tessdata_dir: str = "",
) -> OcrResult:
    """Распознать PDF постранично. Бросает OcrUnavailableError с причиной."""
    tessdata_dir = _effective_tessdata_dir(tessdata_dir)
    ok, reason = availability(languages, tessdata_dir)
    if not ok:
        raise OcrUnavailableError(reason)

    import pymupdf
    import pytesseract  # noqa: F401
    from PIL import Image

    binary = _tesseract_binary()
    if binary:
        pytesseract.pytesseract.tesseract_cmd = binary

    # TESSDATA_PREFIX, а не --tessdata-dir: pytesseract на Windows собирает
    # аргументы через shlex(posix=False) и оставляет кавычки внутри пути,
    # из-за чего Tesseract ищет файл «"D:/..."/rus.traineddata».
    previous_prefix = os.environ.get("TESSDATA_PREFIX")
    if tessdata_dir:
        os.environ["TESSDATA_PREFIX"] = tessdata_dir
    try:
        try:
            document = pymupdf.open(stream=data, filetype="pdf")  # type: ignore[no-untyped-call]
        except Exception as exc:  # noqa: BLE001 - повреждённый PDF
            raise OcrUnavailableError(f"PDF не открывается для OCR: {exc}") from exc

        result = OcrResult()
        try:
            pages = list(document)  # type: ignore[call-overload]
            if len(pages) > max_pages:
                result.warnings.append(
                    f"PDF содержит {len(pages)} страниц, распознаны первые "
                    f"{max_pages}: остальные не вошли в текст"
                )
            for index, page in enumerate(pages[:max_pages], start=1):
                # 200 dpi — компромисс: мельче теряются тонкие штрихи цифр,
                # крупнее OCR на CPU заметно медленнее без выигрыша.
                pixmap = page.get_pixmap(dpi=dpi)
                image = Image.frombytes(
                    "RGB", (pixmap.width, pixmap.height), pixmap.samples
                )
                text = pytesseract.image_to_string(image, lang=languages)
                text = " ".join(text.split())

                confidence: float | None = None
                page_meta: dict[str, object] = {"dpi": dpi}
                try:
                    # image_to_data даёт покомпонентную уверенность; берём среднее по словам.
                    data_out = pytesseract.image_to_data(
                        image, lang=languages, output_type=pytesseract.Output.DICT
                    )
                    confs: list[float] = []
                    for raw in data_out.get("conf", []) or []:
                        try:
                            val = float(raw)
                        except (TypeError, ValueError):
                            val = -1.0
                        if val >= 0:
                            confs.append(val)
                    if confs:
                        confidence = round(sum(confs) / len(confs), 2)
                        page_meta["confidence_words"] = len(confs)
                except Exception:
                    # Confidence/bbox недоступны в этой среде/версии — это не ошибка OCR.
                    logger.debug(
                        "OCR confidence unavailable for page %s", index, exc_info=True
                    )

                if len(text) < 20:
                    result.warnings.append(
                        f"страница {index}: распознано слишком мало текста "
                        f"({len(text)} символов) — возможно, плохой скан"
                    )
                result.pages.append(
                    OcrPage(number=index, text=text, confidence=confidence, metadata=page_meta)
                )
        finally:
            document.close()  # type: ignore[no-untyped-call]
    finally:
        if tessdata_dir:
            if previous_prefix is None:
                os.environ.pop("TESSDATA_PREFIX", None)
            else:
                os.environ["TESSDATA_PREFIX"] = previous_prefix

    return result
