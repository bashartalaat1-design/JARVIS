"""The three builders: a deck, a document and a sheet, from his own words.

Every builder is given an ``Outline`` and a path, and writes exactly one file.
Nothing here invents a fact, a number or a quotation: a heading is a line he
wrote, a bullet is a sentence he wrote, and a slide with nothing under its
heading stays that way instead of being padded.

The packages are imported inside the builders, so this module imports on a
machine that has none of them and the tool can answer with the one line that
says what to install.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from jarvis.documents.outline import DOCUMENT, PRESENTATION, SPREADSHEET, Outline

# ---- the deck's look -------------------------------------------------------
# One dark theme, one accent, and type large enough to read from the back of a
# room. These are the only colours the deck uses.
BACKGROUND = (0x0E, 0x11, 0x16)
PANEL = (0x17, 0x1C, 0x24)
TEXT = (0xF2, 0xF5, 0xF9)
MUTED = (0x9A, 0xA6, 0xB2)
ACCENT = (0x2F, 0xD4, 0xE1)
FONT = "Segoe UI"
MAX_CONTENT_SLIDES = 10

# The words on the two fixed slides. They are labels, not content: the deck has
# to say what it is and what is in it, and those two lines are the same in every
# deck rather than something made up about his subject.
CONTENTS_LABEL = {"ar": "المحتويات", "en": "Contents"}


def is_arabic(text: str) -> bool:
    return any("\u0600" <= character <= "\u06ff" for character in str(text or ""))


def _slug(text: str, *, limit: int = 48) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", str(text or ""))
    cleaned = " ".join(cleaned.split()).strip(" .")
    return cleaned[:limit] or "document"


def content_slides(outline: Outline) -> list[Any]:
    """The sections that become slides, capped unless he asked for a count.

    One slide per section by default, and no more than ten of them: a deck he has
    to present, not a wall of text. When he says how many he wants, his own lines
    are spread over that many slides instead of the section count, because "15
    سلايد" is a shape he asked for and the only words available are his.
    """
    from jarvis.documents.outline import Section  # noqa: PLC0415 - lazy, avoids a cycle

    sections = list(outline.build_sections())
    if outline.requested_slides <= 0:
        return sections[:MAX_CONTENT_SLIDES]

    cap = max(1, min(30, outline.requested_slides))
    spread: list[Any] = []
    for section in sections:
        if len(spread) >= cap:
            break
        spread.append(Section(heading=section.heading))
        for line in section.bullets:
            if len(spread) >= cap:
                break
            spread.append(Section(heading=line))
    return spread[:cap]


# --------------------------------------------------------------------------- deck


def _rgb(triple: tuple[int, int, int]) -> Any:
    from pptx.dml.color import RGBColor  # noqa: PLC0415 - lazy

    return RGBColor(*triple)


def _fill_shape(shape: Any, triple: tuple[int, int, int]) -> None:
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(triple)
    shape.line.fill.background()


def _panel(slide: Any, prs: Any, left: float, top: float, width: float, height: float,
           triple: tuple[int, int, int]) -> Any:
    from pptx.util import Inches  # noqa: PLC0415 - lazy

    shape = slide.shapes.add_shape(1, Inches(left), Inches(top), Inches(width), Inches(height))
    _fill_shape(shape, triple)
    shape.shadow.inherit = False
    return shape


def _rtl(paragraph: Any, arabic: bool) -> None:
    """Right-to-left paragraph, so Arabic reads the way Arabic is written."""
    if not arabic:
        return
    from pptx.enum.text import PP_ALIGN  # noqa: PLC0415 - lazy

    paragraph.alignment = PP_ALIGN.RIGHT
    properties = paragraph._p.get_or_add_pPr()
    properties.set("rtl", "1")


def _typeface(run: Any, name: str = FONT) -> None:
    """Latin and complex-script typeface, so Arabic does not fall back to Calibri."""
    from pptx.oxml import parse_xml  # noqa: PLC0415 - lazy
    from pptx.oxml.ns import nsdecls  # noqa: PLC0415 - lazy

    run.font.name = name
    properties = run._r.get_or_add_rPr()
    for tag in ("a:cs", "a:ea"):
        existing = properties.find(f"{{http://schemas.openxmlformats.org/drawingml/2006/main}}{tag.split(':')[1]}")
        if existing is None:
            properties.append(parse_xml(f'<{tag} {nsdecls("a")} typeface="{name}"/>'))


def _text_box(slide: Any, prs: Any, left: float, top: float, width: float, height: float,
              text: str, *, size: int, bold: bool = False, color: tuple[int, int, int] = TEXT,
              arabic: bool = False, anchor_top: bool = True) -> Any:
    from pptx.util import Inches, Pt  # noqa: PLC0415 - lazy

    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = box.text_frame
    frame.word_wrap = True
    frame.text = ""
    paragraph = frame.paragraphs[0]
    run = paragraph.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = _rgb(color)
    _typeface(run)
    _rtl(paragraph, arabic)
    return box


def _bullet_box(slide: Any, prs: Any, left: float, top: float, width: float, height: float,
                lines: list[str], *, size: int, arabic: bool) -> None:
    from pptx.util import Inches, Pt  # noqa: PLC0415 - lazy

    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = box.text_frame
    frame.word_wrap = True
    for index, line in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.space_after = Pt(size * 0.7)
        paragraph.line_spacing = 1.15
        run = paragraph.add_run()
        run.text = f"•  {line}"
        run.font.size = Pt(size)
        run.font.color.rgb = _rgb(TEXT)
        _typeface(run)
        _rtl(paragraph, arabic)


def build_presentation(outline: Outline, path: Path) -> dict[str, Any]:
    """Write the deck. Returns the slide count and the notes count."""
    from pptx import Presentation  # noqa: PLC0415 - lazy
    from pptx.util import Inches  # noqa: PLC0415 - lazy

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    arabic = is_arabic(outline.title) or is_arabic(outline.instruction)
    sections = content_slides(outline)

    # 1. the title slide
    slide = prs.slides.add_slide(blank)
    _panel(slide, prs, 0, 0, 13.333, 7.5, BACKGROUND)
    # The accent sits on the reading side: left for English, right for Arabic, so
    # it lines up with the edge the title is aligned to.
    # The accent sits on the reading side: left for English, right for Arabic, so it
    # lines up with the edge the title is aligned to and never sits under the text.
    bar_left = 0.9 if not arabic else 12.25
    text_left = 1.35 if not arabic else 0.9
    _panel(slide, prs, bar_left, 2.35, 0.14, 2.2, ACCENT)
    _text_box(slide, prs, text_left, 2.15, 11.1, 1.9, outline.title, size=44, bold=True, arabic=arabic)
    subtitle = outline.topic if outline.topic and outline.topic != outline.title else ""
    if subtitle:
        _text_box(slide, prs, text_left, 4.15, 11.1, 0.9, subtitle, size=22, color=MUTED, arabic=arabic)

    # 2. the contents slide
    slide = prs.slides.add_slide(blank)
    _panel(slide, prs, 0, 0, 13.333, 7.5, BACKGROUND)
    _text_box(slide, prs, 0.9, 0.7, 11.5, 0.9, CONTENTS_LABEL["ar" if arabic else "en"],
              size=34, bold=True, color=ACCENT, arabic=arabic)
    _panel(slide, prs, 0.9 if not arabic else 13.333 - 4.1, 1.65, 3.2, 0.06, ACCENT)
    if sections:
        numbered = [f"{index + 1}. {section.heading}" for index, section in enumerate(sections)]
        _bullet_box(slide, prs, 0.9, 2.0, 11.5, 4.8, numbered, size=22, arabic=arabic)

    # 3. one slide per section, his words only
    for section in sections:
        slide = prs.slides.add_slide(blank)
        _panel(slide, prs, 0, 0, 13.333, 7.5, BACKGROUND)
        bar_left = 0.9 if not arabic else 12.25
        text_left = 1.25 if not arabic else 0.9
        _panel(slide, prs, bar_left, 0.95, 0.12, 1.0, ACCENT)
        _text_box(slide, prs, text_left, 0.85, 11.1, 1.2, section.heading, size=32, bold=True, arabic=arabic)
        if section.bullets:
            _bullet_box(slide, prs, text_left, 2.3, 11.1, 4.4, list(section.bullets), size=22, arabic=arabic)
        if outline.notes:
            notes = slide.notes_slide.notes_text_frame
            notes.text = f"{section.heading}\n{outline.notes}"

    path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(path))
    return {
        "slides": len(prs.slides),
        "content_slides": len(sections),
        "notes": len(sections) if outline.notes else 0,
    }


# ----------------------------------------------------------------------- document


def _docx_rtl(paragraph: Any, arabic: bool) -> None:
    if not arabic:
        return
    from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: PLC0415 - lazy
    from docx.oxml import OxmlElement  # noqa: PLC0415 - lazy

    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    properties = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    properties.append(bidi)


def build_document(outline: Outline, path: Path) -> dict[str, Any]:
    """Write the Word file: a title, a heading per section, his lines under it."""
    from docx import Document  # noqa: PLC0415 - lazy
    from docx.shared import Pt, RGBColor  # noqa: PLC0415 - lazy

    arabic = is_arabic(outline.title) or is_arabic(outline.instruction)
    document = Document()
    style = document.styles["Normal"]
    style.font.name = FONT
    style.font.size = Pt(11.5)

    title = document.add_heading(outline.title, level=0)
    _docx_rtl(title, arabic)
    pages_estimate = 1
    for section in content_slides(outline):
        heading = document.add_heading(section.heading, level=1)
        _docx_rtl(heading, arabic)
        for line in section.bullets:
            paragraph = document.add_paragraph(line, style="List Bullet")
            _docx_rtl(paragraph, arabic)
            for run in paragraph.runs:
                run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)
            pages_estimate += 1
        pages_estimate += 1
    if outline.notes:
        paragraph = document.add_paragraph(outline.notes)
        _docx_rtl(paragraph, arabic)

    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    # A page count from the file itself: Word is the only thing that paginates for
    # real, so the reply says the section and line count and leaves the page count
    # to Word rather than guessing it.
    return {
        "sections": len(content_slides(outline)),
        "lines": outline.bullet_count,
        "pages_estimate": max(1, pages_estimate // 12),
    }


# ------------------------------------------------------------------------ sheet


def build_spreadsheet(outline: Outline, path: Path) -> dict[str, Any]:
    """Write the Excel file: a styled header row and one row per section."""
    from openpyxl import Workbook  # noqa: PLC0415 - lazy
    from openpyxl.styles import Alignment, Font, PatternFill  # noqa: PLC0415 - lazy
    from openpyxl.utils import get_column_letter  # noqa: PLC0415 - lazy

    arabic = is_arabic(outline.title) or is_arabic(outline.instruction)
    book = Workbook()
    sheet = book.active
    sheet.title = _slug(outline.title, limit=28) or "Sheet"
    headers = ("البند", "التفاصيل") if arabic else ("Item", "Detail")

    header_fill = PatternFill("solid", fgColor="1F2A33")
    header_font = Font(bold=True, color="2FD4E1", name=FONT, size=12)
    for column, header in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=column, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="right" if arabic else "left", vertical="center")

    rows = 0
    for index, section in enumerate(content_slides(outline), start=2):
        sheet.cell(row=index, column=1, value=section.heading).font = Font(bold=True, name=FONT)
        detail = " — ".join(section.bullets)
        sheet.cell(row=index, column=2, value=detail).font = Font(name=FONT)
        for column in (1, 2):
            sheet.cell(row=index, column=column).alignment = Alignment(
                wrap_text=True, horizontal="right" if arabic else "left", vertical="top"
            )
        rows += 1

    sheet.column_dimensions[get_column_letter(1)].width = 34
    sheet.column_dimensions[get_column_letter(2)].width = 72
    sheet.freeze_panes = "A2"

    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(str(path))
    return {"rows": rows, "sheets": 1}


BUILDERS = {
    PRESENTATION: build_presentation,
    DOCUMENT: build_document,
    SPREADSHEET: build_spreadsheet,
}

PACKAGES = {
    PRESENTATION: "python-pptx",
    DOCUMENT: "python-docx",
    SPREADSHEET: "openpyxl",
}


def build(outline: Outline, path: Path) -> dict[str, Any]:
    """Build the file for this outline, and report what was written."""
    builder = BUILDERS.get(outline.kind)
    if builder is None:
        raise ValueError(f"Unknown document kind: {outline.kind}")
    return builder(outline, path)
