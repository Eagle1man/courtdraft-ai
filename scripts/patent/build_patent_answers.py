"""Сборка ответов для Роспатента в .docx из структурированного описания.

Зачем отдельный модуль: документ должен пересобираться одной командой, когда
меняются факты о программе. Текст живёт в `patent_content.py`, оформление —
здесь, поэтому правка содержания не требует трогать python-docx.

Запуск::

    python scripts/patent/build_patent_answers.py
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

BlockKind = Literal["p", "bullet", "table", "note", "sub"]


@dataclass
class Block:
    kind: BlockKind
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)
    widths: list[float] | None = None


@dataclass
class Section:
    number: str
    title: str
    blocks: list[Block]


@dataclass
class DocumentSpec:
    title: str
    subtitle: str
    intro: list[str]
    sections: list[Section]
    closing: list[str]
    # Приложение: пары «путь файла — его исходный текст».
    appendix: list[tuple[str, str]] = field(default_factory=list)


def _setup(document: Document) -> None:
    style = document.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    style.paragraph_format.space_after = Pt(6)
    style.paragraph_format.line_spacing = 1.15

    for name, size in (("Heading 1", 15), ("Heading 2", 13)):
        heading = document.styles[name]
        heading.font.name = "Times New Roman"
        heading.font.size = Pt(size)
        heading.font.bold = True
        heading.font.color.rgb = RGBColor(0, 0, 0)

    section = document.sections[0]
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(1.5)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)


def _add_table(document: Document, block: Block) -> None:
    if not block.rows:
        return
    columns = len(block.rows[0])
    table = document.add_table(rows=0, cols=columns)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for index, row in enumerate(block.rows):
        cells = table.add_row().cells
        for position, value in enumerate(row):
            cells[position].text = ""
            paragraph = cells[position].paragraphs[0]
            run = paragraph.add_run(value)
            run.font.name = "Times New Roman"
            run.font.size = Pt(10)
            run.bold = index == 0
    if block.widths:
        for row in table.rows:
            for position, width in enumerate(block.widths):
                if position < len(row.cells):
                    row.cells[position].width = Cm(width)
    document.add_paragraph()


CODE_FONT = "Courier New"
CODE_SIZE = Pt(8)
CODE_LINES_PER_PARAGRAPH = 120


def _add_code(document: Document, text: str) -> None:
    """Печатает исходный текст моноширинным шрифтом.

    Один абзац на 120 строк, а не на весь файл: Word заметно медленнее
    открывает документ с абзацами в сотни тысяч знаков, а переводы строк
    внутри абзаца сохраняются.
    """
    lines = text.splitlines() or [""]
    for start in range(0, len(lines), CODE_LINES_PER_PARAGRAPH):
        chunk = "\n".join(lines[start : start + CODE_LINES_PER_PARAGRAPH])
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = 1.0
        run = paragraph.add_run(chunk)
        run.font.name = CODE_FONT
        run.font.size = CODE_SIZE


def _add_appendix(document: Document, appendix: list[tuple[str, str]]) -> None:
    document.add_page_break()
    document.add_heading("Приложение А. Листинг исходных файлов", level=1)
    document.add_paragraph(
        "Листинг приведён в том виде, в котором файлы входят в регистрируемую "
        "версию. Для каждого файла указаны число строк, размер и контрольная "
        "сумма SHA-256. Файлы конфигурации с параметрами доступа, материалы "
        "дел, базы данных и журналы в листинг не включены."
    )
    for path, text in appendix:
        data = text.encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        document.add_heading(path, level=2)
        meta = document.add_paragraph()
        meta.paragraph_format.space_after = Pt(4)
        meta_run = meta.add_run(
            f"строк: {len(text.splitlines())}; байт: {len(data)}; SHA-256: {digest}"
        )
        meta_run.italic = True
        meta_run.font.size = Pt(9)
        _add_code(document, text)


def build(spec: DocumentSpec, destination: Path) -> Path:
    document = Document()
    _setup(document)

    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_run = title.add_run(spec.title)
    title_run.bold = True
    title_run.font.size = Pt(16)
    title_run.font.name = "Times New Roman"

    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle_run = subtitle.add_run(spec.subtitle)
    subtitle_run.font.size = Pt(13)
    subtitle_run.font.name = "Times New Roman"

    for paragraph_text in spec.intro:
        document.add_paragraph(paragraph_text)

    for section in spec.sections:
        document.add_heading(f"{section.number}. {section.title}", level=1)
        for block in section.blocks:
            if block.kind == "p":
                document.add_paragraph(block.text)
            elif block.kind == "sub":
                document.add_heading(block.text, level=2)
            elif block.kind == "bullet":
                document.add_paragraph(block.text, style="List Bullet")
            elif block.kind == "note":
                paragraph = document.add_paragraph()
                run = paragraph.add_run(block.text)
                run.italic = True
                run.font.size = Pt(11)
            elif block.kind == "table":
                _add_table(document, block)

    for paragraph_text in spec.closing:
        document.add_paragraph(paragraph_text)

    if spec.appendix:
        _add_appendix(document, spec.appendix)

    destination.parent.mkdir(parents=True, exist_ok=True)
    document.save(destination)
    return destination


def main() -> int:
    import patent_content

    spec = patent_content.build_spec()
    target = Path(__file__).resolve().parent / "out" / patent_content.FILENAME
    path = build(spec, target)
    print(f"готово: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
