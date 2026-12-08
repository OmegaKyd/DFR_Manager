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


# NEW-117 (1.0.27): the item descriptions and 'Item #' live in item_text (no reportlab, so the desk page uses them too)
from item_text import capacity, device_description, friendly_type, item_number  # noqa: E402,F401


def describe(item: dict, case: dict | None = None) -> str:
    kind = item.get("other_type") if item.get("evidence_type") == "Other" and item.get("other_type") else item.get("evidence_type")
    if item.get("evidence_type") == "SW Data":  # NEW-64: a warrant return is described by its provider / account
        device = " / ".join(part for part in (item.get("provider"), item.get("account_identifier")) if part)
        parts = [kind, device]
    else:  # NEW-117: 'Make Model (device type)'
        parts = [device_description(item)]
    if item.get("owner"):
        parts.append(f"Owner: {item['owner']}")
    elif item.get("evidence_type") == "SW Data" and (case or {}).get("suspect_name"):  # NEW-72: the suspect it is named for
        parts.append(f"Suspect: {case['suspect_name']}")
    return " · ".join(part for part in parts if part) or "No description"


def identifiers(item: dict) -> list[tuple[str, str]]:
    """NEW-143: the item block's second line: Serial and IMEI only (the DFR number is already the heading and
    Item # moved to the third line). Empty fields are left out."""
    return [(label, str(item[key]).strip()) for label, key in (("Serial", "serial"), ("IMEI", "imei")) if str(item.get(key) or "").strip()]


def heading_device(item: dict) -> str:
    """NEW-143: the device named after the DFR number on the item heading: 'Make Model (device type)' (NEW-117);
    SW Data: 'SW Data · Provider / account'. '' when there is nothing to name."""
    if item.get("evidence_type") == "SW Data":
        device = " / ".join(str(part).strip() for part in (item.get("provider"), item.get("account_identifier")) if str(part or "").strip())
        return " · ".join(part for part in ("SW Data", device) if part)
    return str(device_description(item) or "").strip()


def item_heading(item: dict, bold: str) -> str:
    """NEW-143: line 1 markup: the bold DFR number, then ' - ' and the device in normal weight (no hyphen without a
    device; the device alone, normal weight, without a DFR number)."""
    number = str(item.get("evidence_number") or "").strip()
    device = heading_device(item)
    if number and device:
        return f"<font name='{bold}'>{text(number)}</font> - {text(device)}"
    if number:
        return f"<font name='{bold}'>{text(number)}</font>"
    return text(device) or f"<font name='{bold}'>Item</font>"


def item_footer(item: dict, case: dict | None = None) -> str:
    """NEW-143: line 3: 'Item #: ... · Owner: ...' (SW Data without an owner: the case's suspect, NEW-72). Empty
    fields and their separators are left out; '' when both are empty."""
    parts = []
    if str(item.get("agency_number") or "").strip():
        parts.append(f"Item #: {str(item['agency_number']).strip()}")
    if str(item.get("owner") or "").strip():
        parts.append(f"Owner: {str(item['owner']).strip()}")
    elif item.get("evidence_type") == "SW Data" and str((case or {}).get("suspect_name") or "").strip():
        parts.append(f"Suspect: {str(case['suspect_name']).strip()}")
    return " · ".join(parts)


CORRECTIONS = "Corrections to custody records"


def entry_text(values: dict) -> str:
    """One custody record in a line: '6/1/2026 Transfer · A (Agency) → B (Agency) · Notes: ...'."""
    who = lambda name, agency: " ".join(part for part in (str(name or "").strip(), f"({agency})" if str(agency or "").strip() else "") if part) or "-"
    line = f"{show_date(values.get('at'))} {values.get('action') or ''} · {who(values.get('from_person'), values.get('from_agency'))} → {who(values.get('to_person'), values.get('to_agency'))}"
    return line + (f" · Notes: {values['notes']}" if str(values.get("notes") or "").strip() else "")


def corrections(rows: list[dict], usable: float, base, head, band) -> list:
    """NEW-125: the item's edited / removed custody records, each with its original values, the change, the reason and
    when it was made, so the printed chain of custody shows every correction."""
    if not rows:
        return []
    cells = [[Paragraph(f"{text(CORRECTIONS)}", band), "", "", ""],
             [Paragraph(label, head) for label in ("Changed", "Change", "Original record", "Reason")]]
    for row in rows:
        before = row.get("before") or {}
        if row.get("op") == "remove":
            change = "Removed"
        else:
            change = "Edited: " + "; ".join(f"{c['label']} {show_date(c['from']) if c['field'] == 'at' else c['from'] or '-'} → {show_date(c['to']) if c['field'] == 'at' else c['to'] or '-'}"
                                            for c in row.get("changes") or [])
        cells.append([Paragraph(text(show_date(row.get("at"))), base), Paragraph(text(change), base),
                      Paragraph(text(entry_text(before)), base), Paragraph(text(row.get("reason")), base)])
    widths = [1.0 * inch, 1.9 * inch, 2.4 * inch]
    widths.append(usable - sum(widths))
    table = Table(cells, colWidths=widths, repeatRows=2, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), BAND),
        ("BACKGROUND", (0, 1), (-1, 1), RULE), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]))
    return [Spacer(1, 4), table]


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


def page_header(agency: str, case_number: str, footer_left: str, regular: str, bold: str, margin: float):
    """The repeated page header (agency, 'Chain of Custody Report · Case X', brown rule) and footer (footer_left,
    'Page X of Y'). Shared by the cumulative report and the NEW-110 single transaction form."""
    width, height = letter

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
        canvas.drawString(margin, 0.42 * inch, footer_left)
        canvas.drawRightString(width - margin, 0.42 * inch, f"Page {number} of {total}")
        canvas.restoreState()
    return header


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

    header = page_header(agency, case_number, f"Case {case_number} · Generated {stamp}", regular, bold, margin)

    base = ParagraphStyle("base", fontName=regular, fontSize=9, leading=11.5, textColor=INK)
    small = ParagraphStyle("small", parent=base, fontSize=8, leading=10, textColor=MUTED)
    head = ParagraphStyle("head", parent=base, fontName=bold, fontSize=8.5, textColor=colors.white)
    title = ParagraphStyle("title", parent=base, fontName=bold, fontSize=16, leading=20, alignment=TA_CENTER, spaceAfter=4)
    # NEW-143: the heading is the bold DFR number then ' - ' and the device in normal weight (bold set inline)
    item_title = ParagraphStyle("item", parent=base, fontName=regular, fontSize=11, leading=14, spaceBefore=4)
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
        # NEW-143: line 1 'DFR number - device', line 2 'Serial · IMEI', line 3 'Item # · Owner'; an empty line is left out
        ids = " · ".join(f"{label}: {value}" for label, value in identifiers(item))
        lines = [line for line in (ids, item_footer(item, case)) if line]
        block = [Paragraph(item_heading(item, bold), item_title)]
        block += [Paragraph(text(line), ParagraphStyle("desc", parent=small, spaceAfter=4) if i == len(lines) - 1 else small) for i, line in enumerate(lines)]
        if not lines:
            block.append(Spacer(1, 4))
        fixes = corrections(item.get("custody_corrections") or [], usable, base, head, band)  # NEW-125
        if not events:
            block.append(Paragraph(text(NO_EVENTS), empty))
            story += [KeepTogether(block)] + fixes + [Spacer(1, 12)]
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
        story += fixes
        story.append(Spacer(1, 12))

    out = io.BytesIO()
    top_space = 0.55 * inch + (16 if agency else 0) + 22
    doc = SimpleDocTemplate(
        out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=top_space, bottomMargin=0.8 * inch,
        title=f"{TITLE} - Case {case_number}", author=agency or "DFR Manager", subject=TITLE, creator="DFR Manager",
    )
    doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, header=header, **kwargs))
    return out.getvalue()


# ---------------- NEW-110 (1.0.25): one custody transaction (intake, transfer, release, return) ----------------
TRANSACTION_TITLE = "Custody Transaction"


def item_description(item: dict) -> str:
    """NEW-117: 'Make Model (device type)', storage with its capacity (SW Data: provider / account, as before)."""
    if item.get("evidence_type") == "SW Data":
        device = " / ".join(part for part in (item.get("provider"), item.get("account_identifier")) if part)
        return " · ".join(part for part in ("SW Data", device) if part)
    return device_description(item) or "-"


def item_identifiers(item: dict) -> list[str]:
    rows = [f"{label}: {item[key]}" for label, key in (("Serial", "serial"), ("IMEI", "imei")) if item.get(key)]
    if not rows and item.get("evidence_type") == "SW Data" and item.get("account_identifier"):
        rows.append(f"Account: {item['account_identifier']}")
    return rows


def transaction_notes(items: list[dict]) -> str:
    """NEW-122: the transaction's note. Record custody has one Notes box for the whole transaction (the same note on
    every item's entry); older data with different notes on one transaction prints each distinct note once, in order,
    without item labels. '' when there is none."""
    notes = []
    for item in items:
        note = str(item.get("custody_note") or "").replace("\r\n", "\n").strip()
        if note and note not in notes:
            notes.append(note)
    return "\n\n".join(notes)


# NEW-121 (1.0.28): the signing space above each Released by / Received by signature line, in points. It was 22 pt
# (too tight for a hand signature); 1.6x is 35 pt. The name, agency and date stay under the line.
SIGNATURE_SPACE = 35


def build_transaction_pdf(agency: str, case: dict, transaction: dict, items: list[dict], font_dir: Path | None = None) -> bytes:
    """NEW-110: the approved single-transaction form (Option A, revised). transaction: action, at, from_person,
    from_agency, to_person, to_agency. No time of day, location, notes, From / To boxes or generated stamp: the
    footer shows the case number and Page X of Y only. Every item of the transaction is listed."""
    regular, bold = fonts(font_dir)
    case_number = str(case.get("case_number") or "")
    agency = str(agency or "").strip()
    width, height = letter
    margin = 0.6 * inch
    usable = width - 2 * margin
    header = page_header(agency, case_number, f"Case {case_number}", regular, bold, margin)

    base = ParagraphStyle("tbase", fontName=regular, fontSize=8.5, leading=11, textColor=INK)
    strong = ParagraphStyle("tstrong", parent=base, fontName=bold)
    head = ParagraphStyle("thead", parent=base, fontName=bold, textColor=colors.white)
    title = ParagraphStyle("ttitle", parent=base, fontName=bold, fontSize=16, leading=20, alignment=TA_CENTER, spaceAfter=8)
    label = ParagraphStyle("tlabel", parent=base, fontName=bold, fontSize=6.5, leading=8, textColor=MUTED)
    value = ParagraphStyle("tvalue", parent=base, fontName=bold, fontSize=9, leading=11)
    section = ParagraphStyle("tsection", parent=base, fontName=bold, fontSize=8.5, spaceAfter=3)
    box_head = ParagraphStyle("tboxhead", parent=base, fontName=bold, fontSize=8.5)
    sig_name = ParagraphStyle("tsigname", parent=base, fontName=bold, fontSize=9, leading=11)
    sig_agency = ParagraphStyle("tsigagency", parent=base, fontSize=8, leading=10, textColor=MUTED)
    caption = ParagraphStyle("tcaption", parent=base, fontSize=7, leading=9, textColor=MUTED)

    date = str(transaction.get("at") or "")[:10]
    facts = [("ACTION", transaction.get("action") or ""), ("DATE", show_date(date)), ("CASE NUMBER", case_number), ("ITEMS", str(len(items)))]
    fact_table = Table([[[Paragraph(text(name), label), Paragraph(text(shown), value)] for name, shown in facts]],
                       colWidths=[usable / 4] * 4, hAlign="LEFT")
    fact_table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, GRID), ("INNERGRID", (0, 0), (-1, -1), 0.6, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))

    # NEW-117: one leftmost 'Item #' column (the agency's number; the row number only when it is blank) replaces '#' and
    # 'Agency #'
    columns = [0.8 * inch, 1.2 * inch, 0, 1.6 * inch, 1.05 * inch]
    columns[2] = usable - sum(columns)
    rows = [[Paragraph(text(name), head) for name in ("Item #", "DFR number", "Description", "Identifiers", "Owner")]]
    for number, item in enumerate(items, 1):
        rows.append([
            Paragraph(text(item_number(item, number)), base), Paragraph(text(item.get("evidence_number")), strong),
            Paragraph(text(item_description(item)), base), Paragraph("<br/>".join(text(row) for row in item_identifiers(item)) or "-", base),
            Paragraph(text(item.get("owner")) or "-", base),
        ])
    item_table = Table(rows, colWidths=columns, repeatRows=1, hAlign="LEFT")
    item_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6f8")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]))

    box_width = (usable - 8) / 2

    def signature_box(heading, person, person_agency):
        inner = box_width - 12
        line = Table([[""]], colWidths=[inner], rowHeights=[SIGNATURE_SPACE])
        line.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.7, INK)]))
        date_line = Table([[""]], colWidths=[1.35 * inch], rowHeights=[16])
        date_line.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.7, INK), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        heading_row = Table([[Paragraph(text(heading), box_head)]], colWidths=[inner])
        heading_row.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.6, GRID), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        cells = [heading_row, line, Spacer(1, 2), Paragraph(text(person) or "&nbsp;", sig_name),
                 Paragraph(text(person_agency) or "&nbsp;", sig_agency), Spacer(1, 6), date_line, Paragraph("Date", caption)]
        box = Table([[cells]], colWidths=[box_width])
        box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, GRID), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                                 ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
        return box

    sigs = Table([[signature_box("Released by", transaction.get("from_person"), transaction.get("from_agency")), "",
                   signature_box("Received by", transaction.get("to_person"), transaction.get("to_agency"))]],
                 colWidths=[box_width, 8, box_width], hAlign="LEFT")
    sigs.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))

    story = [Paragraph(text(TRANSACTION_TITLE), title), fact_table, Spacer(1, 7), Paragraph("Evidence items", section), item_table]
    # NEW-122 (1.0.28): the custody record's note (Record custody has one Notes box per transaction), between the items
    # and the signatures; nothing when there is none. Long notes wrap and may continue on the next page; the signature
    # boxes stay together.
    note = transaction_notes(items)
    if note:
        # one box as wide as the items table; a row per line so a long note can continue on the next page
        note_style = ParagraphStyle("tnote", parent=base, fontSize=8.5, leading=11.5)
        chunks = []
        for line in note.split("\n"):  # a very long line is cut at a space every ~500 characters (a row never outgrows a page)
            while len(line) > 500:
                cut = line.rfind(" ", 300, 500)
                cut = cut if cut > 0 else 500
                chunks.append(line[:cut]); line = line[cut:].lstrip()
            chunks.append(line)
        lines = [Paragraph(text(line) or "&nbsp;", note_style) for line in chunks]
        note_table = Table([[line] for line in lines], colWidths=[usable], hAlign="LEFT", splitByRow=1)
        note_table.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.6, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, 0), 5), ("BOTTOMPADDING", (0, -1), (-1, -1), 6),
        ]))
        story += [Spacer(1, 9), Paragraph("Notes", section), note_table]
    story += [Spacer(1, 10), KeepTogether([sigs])]
    out = io.BytesIO()
    top_space = 0.55 * inch + (16 if agency else 0) + 22
    doc = SimpleDocTemplate(
        out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=top_space, bottomMargin=0.8 * inch,
        title=f"{TRANSACTION_TITLE} - Case {case_number}", author=agency or "DFR Manager", subject=TRANSACTION_TITLE, creator="DFR Manager",
    )
    doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, header=header, **kwargs))
    return out.getvalue()
