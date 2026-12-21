"""Экспорт проекта судебного акта / иска в DOCX с оформлением по ГОСТ Р.

Требования, которые здесь соблюдаются:
  - шрифт Times New Roman 14 pt (ГОСТ Р 7.0.97-2016, п. 5.3);
  - поля: левое 30 мм, правое 10 мм, верхнее/нижнее 20 мм (п. 5.4);
  - межстрочный интервал 1.5 (п. 5.6);
  - абзацный отступ 1,25 см (п. 5.7);
  - выравнивание по ширине;
  - заголовок раздела — по центру, полужирный, прописными;
  - numa страниц внизу по центру.

Экспорт НЕ меняет текст проекта — только оформляет его.
"""
from __future__ import annotations

import io
import re
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.section import Section
from docx.shared import Cm, Pt
from docx.text.paragraph import Paragraph
from docx.text.run import Run

FONT = "Times New Roman"
SIZE = Pt(14)


def _set_run_font(run: Run, *, size: float = 14, bold: bool = False) -> None:
    run.font.name = FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(a), FONT)


def _set_paragraph(
    paragraph: Paragraph,
    *,
    align: WD_ALIGN_PARAGRAPH = WD_ALIGN_PARAGRAPH.JUSTIFY,
    first_indent: bool = True,
    spacing: float = 1.5,
) -> None:
    pf = paragraph.paragraph_format
    pf.alignment = align
    pf.line_spacing = spacing
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.first_line_indent = Cm(1.25) if first_indent else Cm(0)


def _add_page_number(paragraph: Paragraph) -> None:
    """Номер страницы внизу по центру."""
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run._r.append(fld_char1)
    run._r.append(instr)
    run._r.append(fld_char2)
    _set_run_font(run, size=12)


def _configure_section(section: Section) -> None:
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(3.0)
    section.right_margin = Cm(1.0)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)
    section.header_distance = Cm(1.25)
    section.footer_distance = Cm(1.25)
    _add_page_number(section.footer.paragraphs[0])


def _is_heading(line: str) -> bool:
    """Заголовок раздела = строка ЗАГЛАВНЫМИ БУКВАМИ (не предложение)."""
    s = line.strip()
    if not s or len(s) > 80:
        return False
    letters = [c for c in s if c.isalpha()]
    if not letters:
        return False
    upper = sum(1 for c in letters if c.isupper())
    return upper / len(letters) > 0.9 and not s.endswith((".", ",", ";", ":"))


def export_docx(
    *,
    title: str,
    text: str,
    case_number: str = "",
    court: str = "",
    document_kind: str = "judgment",
    sections: list[dict[str, Any]] | None = None,
) -> bytes:
    """Собрать DOCX. Возвращает bytes готового файла."""
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = FONT
    style.font.size = SIZE
    style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    for section in doc.sections:
        _configure_section(section)

    # Юридическое предупреждение — первой строкой, а не только в конце:
    # при беглом просмотре проект нельзя принять за готовый судебный акт
    # (п.70 ТЗ). Строка печатается в обоих режимах выгрузки.
    p = doc.add_paragraph()
    _set_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, first_indent=False)
    r = p.add_run(
        "ПРОЕКТ ДОКУМЕНТА. Не является судебным актом. "
        "Требует проверки и подписания уполномоченным специалистом."
    )
    _set_run_font(r, size=12, bold=True)

    # Заголовок документа — по центру, прописными, полужирный.
    p = doc.add_paragraph()
    _set_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, first_indent=False)
    r = p.add_run(title.upper())
    _set_run_font(r, bold=True)

    # Номер дела / суд — под заголовком, по центру.
    if case_number or court:
        p = doc.add_paragraph()
        _set_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, first_indent=False)
        sub = " · ".join(x for x in (court, case_number) if x)
        r = p.add_run(sub)
        _set_run_font(r)

    doc.add_paragraph()

    # Основной текст: либо по разделам (если есть разбивка), либо сплошной.
    if sections:
        for sec in sections:
            name = str(sec.get("name", "")).strip()
            body = str(sec.get("text", "")).strip()
            if name:
                p = doc.add_paragraph()
                _set_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, first_indent=False)
                r = p.add_run(name.upper())
                _set_run_font(r, bold=True)
            for para in re.split(r"\n\s*\n", body):
                para = para.strip()
                if not para:
                    continue
                p = doc.add_paragraph()
                _set_paragraph(p)
                r = p.add_run(para)
                _set_run_font(r)
    else:
        for line in (text or "").splitlines():
            line = line.strip()
            if not line:
                continue
            p = doc.add_paragraph()
            if _is_heading(line):
                _set_paragraph(p, align=WD_ALIGN_PARAGRAPH.CENTER, first_indent=False)
                r = p.add_run(line.upper())
                _set_run_font(r, bold=True)
            else:
                _set_paragraph(p)
                r = p.add_run(line)
                _set_run_font(r)

    # Дисклеймер в конце (обязательная оговорка продукта).
    doc.add_paragraph()
    p = doc.add_paragraph()
    _set_paragraph(p, first_indent=False)
    r = p.add_run(
        "Проект подготовлен программой «Помощник в суде». "
        "Документ подлежит проверке и подписанию уполномоченным специалистом."
    )
    _set_run_font(r, size=10)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
