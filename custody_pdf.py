"""Chain of custody report (PDF) for the items of one case.

Built with reportlab so it works the same from source and in the packaged exe
(no LibreOffice or other system programs). DejaVu Sans is bundled in fonts/ so
names and notes in any language print correctly.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

TITLE = "Chain of Custody Report"
NO_EVENTS = "No custody events recorded"
INK = colors.HexColor("#1b2836")
RULE = colors.HexColor("#8d5a2b")
GRID = colors.HexColor("#b9c2cc")
BAND = colors.HexColor("#e8edf2")
MUTED = colors.HexColor("#5a6573")

_FONTS: dict[str, str] = {}


def fonts(font_dir: Path | None) -> tuple[str, str]:
    """Regular and bold font names: bundled DejaVu Sans when present, else Helvetica (Latin-1 only)."""
    if "regular" not in _FONTS:
        regular, bold = "Helvetica", "Helvetica-Bold"
        folder = Path(font_dir) if font_dir else None
        if folder and (folder / "DejaVuSans.ttf").is_file() and (folder / "DejaVuSans-Bold.ttf").is_file():
            pdfmetrics.registerFont(TTFont("DejaVuSans", str(folder / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(folder / "DejaVuSans-Bold.ttf")))
            regular, bold = "DejaVuSans", "DejaVuSans-Bold"
        _FONTS.update(regular=regular, bold=bold)
    return _FONTS["regular"], _FONTS["bold"]


def show_date(value) -> str:
    text = str(value or "")
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
    if not match:
        return text
    shown = f"{int(match.group(2))}/{int(match.group(3))}/{match.group(1)}"
    clock = re.match(r"\d{4}-\d{2}-\d{2}[ T](\d{2}):(\d{2})", text)
    return f"{shown} {clock.group(1)}:{clock.group(2)}" if clock else shown


def text(value) -> str:
    """Escape user text for a reportlab Paragraph and keep line breaks."""
    return escape(str(value or "")).replace("\r\n", "\n").replace("\n", "<br/>")


def party(name, agency) -> str:
    name, agency = str(name or "").strip(), str(agency or "").strip()
    if name and agency:
        return f"{text(name)}<br/><font color='#5a6573'>{text(agency)}</font>"
    return text(name or agency) or "<font color='#5a6573'>-</font>"


def describe(item: dict, case: dict | None = None) -> str:
    kind = item.get("other_type") if item.get("evidence_type") == "Other" and item.get("other_type") else item.get("evidence_type")
    if item.get("evidence_type") == "SW Data":  # NEW-64: a warrant return is described by its provider / account
        device = " / ".join(part for part in (item.get("provider"), item.get("account_identifier")) if part)
    else:
        device = " ".join(part for part in (item.get("color"), item.get("make"), item.get("model")) if part)
    parts = [kind, device]
    if item.get("owner"):
        parts.append(f"Owner: {item['owner']}")
    elif item.get("evidence_type") == "SW Data" and (case or {}).get("suspect_name"):  # NEW-72: the suspect it is named for
        parts.append(f"Suspect: {case['suspect_name']}")
    return " · ".join(part for part in parts if part) or "No description"


def identifiers(item: dict) -> list[tuple[str, str]]:
    rows = [("DFR number", item.get("evidence_number") or "")]
    for label, key in (("Agency evidence #", "agency_number"), ("Serial", "serial"), ("IMEI", "imei")):
        if item.get(key):
            rows.append((label, item[key]))
    return rows


class NumberedCanvas(pdf_canvas.Canvas):
    """Draws the repeated header and 'Page X of Y' once the page count is known."""

    def __init__(self, *args, header=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages = []
        self._header = header

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for page in self._pages:
            self.__dict__.update(page)
            self._header(self, self._pageNumber, total)
            super().showPage()
        super().save()


def build_custody_pdf(agency: str, case: dict, items: list[dict], total_items: int, examiner: str = "",
                      font_dir: Path | None = None, generated: datetime | None = None) -> bytes:
    """items: evidence dicts, each with a 'custody' list of events (any order; sorted here)."""
    regular, bold = fonts(font_dir)
    generated = generated or datetime.now()
    stamp = f"{generated.month}/{generated.day}/{generated.year} {generated:%H:%M}"
    case_number = str(case.get("case_number") or "")
    agency = str(agency or "").strip()
    width, height = letter
    margin = 0.6 * inch

    def header(canvas, number, total):
        canvas.saveState()
        top = height - 0.55 * inch
        if agency:
            canvas.setFont(bold, 14)
            canvas.setFillColor(INK)
            canvas.drawCentredString(width / 2, top, agency)
            top -= 16
        canvas.setFont(regular, 9.5)
        canvas.setFillColor(MUTED)
        canvas.drawCentredString(width / 2, top, f"{TITLE} · Case {case_number}")
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(1.2)
        canvas.line(margin, top - 7, width - margin, top - 7)
        canvas.setStrokeColor(GRID)
        canvas.setLineWidth(0.5)
        canvas.line(margin, 0.6 * inch, width - margin, 0.6 * inch)
        canvas.setFont(regular, 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(margin, 0.42 * inch, f"Case {case_number} · Generated {stamp}")
        canvas.drawRightString(width - margin, 0.42 * inch, f"Page {number} of {total}")
        canvas.restoreState()

    base = ParagraphStyle("base", fontName=regular, fontSize=9, leading=11.5, textColor=INK)
    small = ParagraphStyle("small", parent=base, fontSize=8, leading=10, textColor=MUTED)
    head = ParagraphStyle("head", parent=base, fontName=bold, fontSize=8.5, textColor=colors.white)
    title = ParagraphStyle("title", parent=base, fontName=bold, fontSize=16, leading=20, alignment=TA_CENTER, spaceAfter=4)
    item_title = ParagraphStyle("item", parent=base, fontName=bold, fontSize=11, leading=14, spaceBefore=4)
    band = ParagraphStyle("band", parent=base, fontName=bold, fontSize=8.5, textColor=INK)
    empty = ParagraphStyle("empty", parent=base, textColor=MUTED, fontName=regular, leftIndent=6)

    story = [Paragraph(text(TITLE), title)]
    facts = [("Case number", case_number)]
    for label, key in (("Request agency", "request_agency"), ("Crime", "crime"), ("Request date", "request_date")):
        if case.get(key):
            facts.append((label, show_date(case[key]) if key == "request_date" else case[key]))
    if examiner:
        facts.append(("Examiner", examiner))
    facts.append(("Items in this report", f"{len(items)} of {total_items}"))
    facts.append(("Generated", stamp))
    fact_rows = [[Paragraph(f"<b>{text(label)}</b>", base), Paragraph(text(value), base)] for label, value in facts]
    fact_table = Table(fact_rows, colWidths=[1.6 * inch, width - 2 * margin - 1.6 * inch], hAlign="LEFT")
    fact_table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), regular),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, GRID),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    story += [fact_table, Spacer(1, 12)]

    usable = width - 2 * margin
    columns = [1.1 * inch, 0.8 * inch, 1.6 * inch, 1.6 * inch]
    columns.append(usable - sum(columns))
    for item in items:
        events = sorted(item.get("custody") or [], key=lambda event: (str(event.get("at") or ""), str(event.get("created") or ""), event.get("id") or 0))
        ids = " · ".join(f"{label}: {value}" for label, value in identifiers(item))
        block = [
            Paragraph(text(item.get("evidence_number") or "Item"), item_title),
            Paragraph(text(ids), small),
            Paragraph(text(describe(item, case)), ParagraphStyle("desc", parent=small, spaceAfter=4)),
        ]
        if not events:
            block.append(Paragraph(text(NO_EVENTS), empty))
            story += [KeepTogether(block), Spacer(1, 12)]
            continue
        # Row 0 names the item so a table continued on the next page still says whose events they are.
        rows = [[Paragraph(f"Custody events · {text(item.get('evidence_number'))}", band), "", "", "", ""]]
        rows += [[Paragraph(label, head) for label in ("Date", "Action", "From (name / agency)", "To (name / agency)", "Notes")]]
        for event in events:
            # NEW-36: only the action date the examiner entered is printed; the logged-at time stays in the database.
            rows.append([
                Paragraph(text(show_date(event.get("at"))), base),
                Paragraph(text(event.get("action")), base),
                Paragraph(party(event.get("from_person"), event.get("from_agency")), base),
                Paragraph(party(event.get("to_person"), event.get("to_agency")), base),
                Paragraph(text(event.get("notes")), base),
            ])
        table = Table(rows, colWidths=columns, repeatRows=2, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("SPAN", (0, 0), (-1, 0)),
            ("BACKGROUND", (0, 0), (-1, 0), BAND),
            ("BACKGROUND", (0, 1), (-1, 1), INK),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.4, GRID),
            ("ROWBACKGROUNDS", (0, 2), (-1, -1), [colors.white, colors.HexColor("#f4f6f8")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        # A short table is kept whole with its heading. A long one starts on this page when there is room for the
        # heading and a few rows, then splits with rows 0-1 (item name and column titles) repeated.
        story += [KeepTogether(block + [table])] if len(rows) <= 8 else [CondPageBreak(2.2 * inch)] + block + [table]
        story.append(Spacer(1, 12))

    out = io.BytesIO()
    top_space = 0.55 * inch + (16 if agency else 0) + 22
    doc = SimpleDocTemplate(
        out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=top_space, bottomMargin=0.8 * inch,
        title=f"{TITLE} - Case {case_number}", author=agency or "DFR Manager", subject=TITLE, creator="DFR Manager",
    )
    doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, header=header, **kwargs))
    return out.getvalue()
