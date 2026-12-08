"""NEW-127 (1.0.29): an evidence item's details as a PDF page, for the case header's Print dialog.

Built with reportlab in the same style as the chain of custody forms (custody_pdf: bundled DejaVu Sans, the agency
centred on top, a brown rule, 'Page X of Y'), so it works the same from source and in the packaged exe.
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from custody_pdf import GRID, INK, MUTED, RULE, NumberedCanvas, capacity, device_description, fonts, party, show_date, text

TITLE = "Evidence Item Details"

# (label, key) per section; empty values are left out. Type-specific keys only print when the item has them.
DEVICE_FIELDS = (
    ("DFR number", "evidence_number"), ("Item #", "agency_number"), ("Evidence type", "type_label"), ("Device type", "device_type"),
    ("Make", "make"), ("Model", "model"), ("Color", "color"), ("Serial", "serial"), ("IMEI", "imei"), ("Phone number", "phone_number"),
    ("Carrier", "carrier"), ("ICCID", "iccid"), ("OS version", "os_version"), ("Capacity", "capacity_text"),
    ("Provider", "provider"), ("Account", "account_identifier"), ("Display name", "display_name"),
    ("SIM card", "sim_card"), ("Memory card", "memory_card"), ("Card make", "card_make"), ("Card capacity", "card_capacity"),
    ("Device condition", "device_condition"), ("Install date", "install_date"), ("Recovered", "recovered"),
    ("Passcode / password", "password"), ("Brute force", "brute_force"), ("Airplane mode", "airplane_mode"),
    ("Encrypted", "encrypted"), ("Encryption password", "encrypt_password"), ("Decryption password", "decrypt_password"),
)
CASE_FIELDS = (("Owner", "owner"), ("Legal authority", "legal"), ("Warrant dates", "warrant_dates"), ("Received from", "received_from"),
               ("Received by", "received_by"), ("Status", "status_text"), ("Priority", "priority"))
DATE_KEYS = {"install_date"}
HIDE_NO = {"recovered", "encrypted", "warrant_limited"}  # 'No' is the default: not printed


def _shaped(item: dict) -> dict:
    data = dict(item)
    kind = item.get("evidence_type") or ""
    data["type_label"] = item.get("other_type") if kind == "Other" and item.get("other_type") else kind
    data["capacity_text"] = capacity(item) if (item.get("volume") or "").strip() else ""
    if item.get("warrant_limited") == "Yes" and (item.get("warrant_start") or item.get("warrant_end")):
        data["warrant_dates"] = f"{show_date(item.get('warrant_start'))} - {show_date(item.get('warrant_end'))}"
    data["status_text"] = "Exam complete" if item.get("exam_complete") else (item.get("status") or "")
    return data


def _rows(data: dict, fields) -> list[tuple[str, str]]:
    rows = []
    for label, key in fields:
        value = str(data.get(key) or "").strip()
        if not value or (key in HIDE_NO and value == "No"):
            continue
        rows.append((label, show_date(value) if key in DATE_KEYS else value))
    return rows


def build_item_pdf(agency: str, case: dict, item: dict, examiner: str = "", font_dir: Path | None = None,
                   generated: datetime | None = None) -> bytes:
    """item: an evidence dict as the desk serves it (drives, acquisitions and custody lists included)."""
    regular, bold = fonts(font_dir)
    generated = generated or datetime.now()
    stamp = f"{generated.month}/{generated.day}/{generated.year} {generated:%H:%M}"
    case_number = str(case.get("case_number") or "")
    agency = str(agency or "").strip()
    width, height = letter
    margin = 0.6 * inch
    usable = width - 2 * margin
    number = str(item.get("evidence_number") or "")

    def header(canvas, page, total):
        canvas.saveState()
        top = height - 0.55 * inch
        if agency:
            canvas.setFont(bold, 14)
            canvas.setFillColor(INK)
            canvas.drawCentredString(width / 2, top, agency)
            top -= 16
        canvas.setFont(regular, 9.5)
        canvas.setFillColor(MUTED)
        canvas.drawCentredString(width / 2, top, f"{TITLE} · Case {case_number} · {number}")
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(1.2)
        canvas.line(margin, top - 7, width - margin, top - 7)
        canvas.setStrokeColor(GRID)
        canvas.setLineWidth(0.5)
        canvas.line(margin, 0.6 * inch, width - margin, 0.6 * inch)
        canvas.setFont(regular, 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(margin, 0.42 * inch, f"Case {case_number} · {number} · Generated {stamp}")
        canvas.drawRightString(width - margin, 0.42 * inch, f"Page {page} of {total}")
        canvas.restoreState()

    base = ParagraphStyle("base", fontName=regular, fontSize=9, leading=11.5, textColor=INK)
    head = ParagraphStyle("head", parent=base, fontName=bold, fontSize=8.5, textColor=colors.white)
    title = ParagraphStyle("title", parent=base, fontName=bold, fontSize=16, leading=20, alignment=TA_CENTER, spaceAfter=2)
    sub = ParagraphStyle("sub", parent=base, alignment=TA_CENTER, textColor=MUTED, spaceAfter=8)
    section = ParagraphStyle("section", parent=base, fontName=bold, fontSize=11, leading=14, spaceBefore=6, spaceAfter=3)
    empty = ParagraphStyle("empty", parent=base, textColor=MUTED, leftIndent=6)

    def facts(rows, label_width=1.6 * inch):
        table = Table([[Paragraph(f"<b>{text(label)}</b>", base), Paragraph(text(value), base)] for label, value in rows],
                      colWidths=[label_width, usable - label_width], hAlign="LEFT")
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, GRID),
                                   ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        return table

    def grid(headings, rows, widths):
        cells = [[Paragraph(h, head) for h in headings]] + [[Paragraph(cell, base) for cell in row] for row in rows]
        table = Table(cells, colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6f8")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        return table

    data = _shaped(item)
    story = [Paragraph(text(TITLE), title), Paragraph(text(f"{number} · {device_description(item)}"), sub)]
    case_rows = [("Case number", case_number)]
    for label, key in (("Request agency", "request_agency"), ("Crime", "crime"), ("Request date", "request_date")):
        if case.get(key):
            case_rows.append((label, show_date(case[key]) if key == "request_date" else case[key]))
    if examiner:
        case_rows.append(("Examiner", examiner))
    story += [Paragraph("Case", section), facts(case_rows), Spacer(1, 6)]
    story += [Paragraph("Device", section), facts(_rows(data, DEVICE_FIELDS) or [("DFR number", number)]), Spacer(1, 6)]
    other = _rows(data, CASE_FIELDS)
    if other:
        story += [Paragraph("Item", section), facts(other), Spacer(1, 6)]
    drives = [d for d in item.get("drives") or [] if any(str(d.get(k) or "").strip() for k in ("make", "model", "serial", "volume"))]
    if drives:
        rows = [[text(d.get("make")), text(d.get("model")), text(d.get("serial")), text(capacity(d) if str(d.get("volume") or "").strip() else ""),
                 text(d.get("encrypted") if d.get("encrypted") == "Yes" else "")] for d in drives]
        story += [KeepTogether([Paragraph("Hard drives", section), grid(["Make", "Model", "Serial", "Capacity", "Encrypted"], rows,
                                                                       [1.3 * inch, 1.9 * inch, 1.9 * inch, 0.9 * inch, usable - 6.0 * inch])]), Spacer(1, 6)]
    acqs = item.get("acquisitions") or []
    story.append(Paragraph("Extractions", section))
    if acqs:
        rows = []
        for acq in acqs:
            tool = " ".join(part for part in (acq.get("software") or "", acq.get("software_version") or "") if part)
            media = " / ".join(part for part in (acq.get("media_model") or "", acq.get("media_serial") or "") if part)
            size = capacity(acq) if str(acq.get("volume") or "").strip() else ""
            rows.append([text(show_date(acq.get("acquire_date"))), text(tool), text(acq.get("extraction_type")), text(size), text(media)])
        story.append(grid(["Date", "Tool", "Extraction type", "Size", "Source media"], rows,
                          [0.9 * inch, 1.6 * inch, 1.5 * inch, 0.9 * inch, usable - 4.9 * inch]))
    else:
        story.append(Paragraph("No extractions recorded" + (" (no extraction was possible)" if item.get("no_extraction") else ""), empty))
    if item.get("no_exam"):  # NEW-134 (1.0.31)
        story.append(Paragraph("No Exam Conducted: the data was passed to another examiner for processing.", empty))
    story.append(Spacer(1, 6))
    events = sorted(item.get("custody") or [], key=lambda e: (str(e.get("at") or ""), str(e.get("created") or ""), e.get("id") or 0))
    story.append(Paragraph("Chain of custody", section))
    if events:
        rows = [[text(show_date(e.get("at"))), text(e.get("action")), party(e.get("from_person"), e.get("from_agency")),
                 party(e.get("to_person"), e.get("to_agency")), text(e.get("notes"))] for e in events]
        story.append(grid(["Date", "Action", "From (name / agency)", "To (name / agency)", "Notes"], rows,
                          [0.9 * inch, 0.8 * inch, 1.6 * inch, 1.6 * inch, usable - 4.9 * inch]))
    else:
        story.append(Paragraph("No custody events recorded", empty))
    if str(item.get("notes") or "").strip():
        story += [Spacer(1, 6), Paragraph("Notes", section), Paragraph(text(item.get("notes")), base)]

    out = io.BytesIO()
    top_space = 0.55 * inch + (16 if agency else 0) + 22
    doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=top_space, bottomMargin=0.8 * inch,
                            title=f"{TITLE} - {number}", author=agency or "DFR Manager", subject=TITLE, creator="DFR Manager")
    doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, header=header, **kwargs))
    return out.getvalue()
