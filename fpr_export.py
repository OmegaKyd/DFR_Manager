#!/usr/bin/env python3
r"""
Copy DFR Tracker rows into the FPR Multiple Case template (Reports sheet).

Run from PowerShell:
    .\Export-DfrToFpr.ps1
or:
    python export_dfr_to_fpr.py --dfr "...\\_DFR Tracker.xlsx" --fpr "...\\FPR_Multiple_Case_Template(1.1.0).xlsx"

Mapping
    Owner            -> Subject Last Name / Subject First Name
    City             -> City of Offense
    Case #           -> Case Number
    Crime            -> Case Type (matched to the FPR list)
    Request Date     -> Exam Start Date
    Type + Volume + Scale, totaled per device type when rows are joined
        CPU            -> CPU Total / Volume / Scale
        Etech          -> Etech Total / Volume / Scale
        Loose Drive    -> Loose Drives Total / Volume / Scale
        Storage Device -> Storage Media Total / Volume / Scale
        SW Data        -> Cloud Total / Volume / Scale

Rows that share an Owner and Case # are offered for joining. Joined rows
become one FPR report; declined rows stay one report each.
The Reports table is used as-is, whether it has 1, 2, or 22 rows.
Extra reports insert table rows and move the instruction note down.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import zipfile
from collections import OrderedDict
from copy import copy
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape

try:
    import openpyxl
    from openpyxl.utils import get_column_letter
except ImportError:
    print("openpyxl is required. Install it with:  python -m pip install openpyxl", file=sys.stderr)
    sys.exit(1)


TABLE_LAST_COL = 32  # AF
INSTRUCTION = (
    "With the cursor inside of any table cell, click Insert>Insert Table Row "
    "Above/Below to insert a new case."
)

TYPE_FIELDS = {
    "cpu": (12, 13, 14),            # L M N
    "etech": (15, 16, 17),          # O P Q
    "loose drive": (18, 19, 20),    # R S T
    "storage device": (21, 22, 23), # U V W  Storage Media
    "sw data": (24, 25, 26),        # X Y Z  Cloud
    "cloud": (24, 25, 26),
    "other": (28, 29, 30),          # AB AC AD Other Data Analyzed (AA holds the description)
}
OTHER_DESC_COL = 27
TYPE_LABEL = {
    "cpu": "CPU",
    "etech": "Etech",
    "loose drive": "Loose Drive",
    "storage device": "Storage Device",
    "sw data": "SW Data (Cloud)",
    "cloud": "SW Data (Cloud)",
    "other": "Other",
}

# Binary multiples, matching the DFR Tracker GB/TB total.
SCALE_TO_MB = {"KB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 1024 * 1024}


def prompt(text: str) -> str:
    try:
        return input(text).strip()
    except EOFError:
        print("\nNo input available.", file=sys.stderr)
        sys.exit(1)


def prompt_path(text: str, must_exist: bool = True) -> Path:
    while True:
        raw = prompt(text).strip().strip('"')
        path = Path(raw).expanduser()
        if must_exist and not path.is_file():
            print(f"  File not found: {path}")
            continue
        return path


def norm_header(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\n", " ")).strip().lower()


def as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def as_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Excel serial, Windows 1900 system
        try:
            from openpyxl.utils.datetime import from_excel
            converted = from_excel(value)
            return converted.date() if isinstance(converted, datetime) else converted
        except Exception:
            return None
    text = str(value).strip()
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%m-%d-%Y", "%m-%d-%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def as_number(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None


def split_name(owner: str) -> tuple[str, str]:
    """Return (last, first). 'Last, First' or 'First Last'."""
    owner = re.sub(r"\s+", " ", owner).strip()
    if not owner:
        return "", ""
    if "," in owner:
        last, first = owner.split(",", 1)
        return last.strip(), first.strip()
    parts = owner.split(" ")
    if len(parts) == 1:
        return parts[0], ""
    return parts[-1], " ".join(parts[:-1])


def find_header_row(ws) -> tuple[int, dict]:
    wanted = {
        "owner": "owner",
        "city": "city",
        "case #": "case",
        "case number": "case",
        "crime": "crime",
        "request date": "request_date",
        "type": "type",
        "volume": "volume",
        "scale": "scale",
        "dfr #": "dfr",
    }
    for row in range(1, 16):
        found = {}
        for col in range(1, ws.max_column + 1):
            key = norm_header(ws.cell(row, col).value)
            if key in wanted and wanted[key] not in found:
                found[wanted[key]] = col
        if {"owner", "case", "type"} <= set(found):
            found.setdefault("dfr", 2)
            return row, found
    raise SystemExit("Could not find DFR headers (Owner, Case #, Type).")


def id_header_text(ws, header_row: int, col: int) -> str:
    text = as_text(ws.cell(header_row, col).value).replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text or "DFR #"


def row_id_value(cell_value, year_text: str, sequence: int) -> str:
    text = as_text(cell_value)
    if text and not text.startswith("="):
        return text
    return f"{year_text}-{sequence:03d}"


def read_dfr(path: Path, sheet_name: str) -> list[dict]:
    wb = openpyxl.load_workbook(path, data_only=False)
    if sheet_name not in wb.sheetnames:
        raise SystemExit(f"Sheet not found: {sheet_name}")
    ws = wb[sheet_name]
    header_row, cols = find_header_row(ws)
    year = ws["A2"].value
    year_text = as_text(year) or "DFR"
    rows = []
    blank_run = 0
    for r in range(header_row + 1, ws.max_row + 1):
        owner = as_text(ws.cell(r, cols["owner"]).value) if "owner" in cols else ""
        case = as_text(ws.cell(r, cols["case"]).value) if "case" in cols else ""
        city = as_text(ws.cell(r, cols["city"]).value) if "city" in cols else ""
        crime = as_text(ws.cell(r, cols["crime"]).value) if "crime" in cols else ""
        device_type = as_text(ws.cell(r, cols["type"]).value) if "type" in cols else ""
        volume = as_number(ws.cell(r, cols["volume"]).value) if "volume" in cols else None
        scale = as_text(ws.cell(r, cols["scale"]).value).upper() if "scale" in cols else ""
        request = as_date(ws.cell(r, cols["request_date"]).value) if "request_date" in cols else None
        if not any([owner, case, city, crime, device_type, request, volume not in (None, 0)]):
            blank_run += 1
            if blank_run >= 25 and rows:
                break
            continue
        blank_run = 0
        sequence = r - header_row
        id_col = cols.get("dfr", 2)
        dfr_no = row_id_value(ws.cell(r, id_col).value, year_text, sequence)
        rows.append({
            "row": r,
            "dfr": dfr_no,
            "id_header": id_header_text(ws, header_row, id_col),
            "owner": owner,
            "case": case,
            "city": city,
            "crime": crime,
            "type": device_type,
            "volume": volume,
            "scale": scale,
            "request_date": request,
        })
    return rows


def ids_match(row_id: str, token: str) -> bool:
    left = re.sub(r"\s+", "", row_id).casefold()
    right = re.sub(r"\s+", "", token).casefold()
    if not right:
        return False
    if left == right:
        return True

    def parts(value: str) -> tuple[str, str]:
        if "-" in value:
            prefix, tail = value.rsplit("-", 1)
            return prefix, tail
        return "", value

    left_prefix, left_tail = parts(left)
    right_prefix, right_tail = parts(right)
    if left_tail.isdigit() and right_tail.isdigit() and int(left_tail) == int(right_tail):
        return not right_prefix or left_prefix == right_prefix
    return False


def filter_from_id(rows: list[dict], token: str) -> list[dict]:
    label = rows[0].get("id_header") or "DFR #" if rows else "DFR #"
    token = token.strip()
    if not token:
        raise SystemExit(f"Enter the {label} to start at.")
    for index, row in enumerate(rows):
        if ids_match(row["dfr"], token):
            return rows[index:]
    sample = ", ".join(row["dfr"] for row in rows[:8])
    raise SystemExit(f"No row matched {label} '{token}'. First filled values: {sample}")


def choose_start(rows: list[dict], preset: str | None) -> list[dict]:
    label = rows[0].get("id_header") or "DFR #"
    if preset is not None:
        if preset.strip().casefold() in {"", "all", "every"}:
            return rows
        return filter_from_id(rows, preset)
    print(f"\nImport every filled entry, or start at a {label}?")
    print(f"  1. Every entry ({len(rows)})")
    print(f"  2. Start at a {label}")
    choice = prompt("Choice [1]: ") or "1"
    if choice in {"1", "all", "every", "y", "yes"}:
        return rows
    token = prompt(f"Start at {label}: ")
    return filter_from_id(rows, token)


def choose_sheet(path: Path, preset: str | None) -> str:
    wb = openpyxl.load_workbook(path, read_only=True)
    sheets = list(wb.sheetnames)
    states = {ws.title: ws.sheet_state for ws in wb.worksheets}
    wb.close()
    if preset:
        if preset not in sheets:
            raise SystemExit(f"Sheet not found: {preset}")
        return preset
    print("\nSheets in the DFR workbook:")
    for i, name in enumerate(sheets, 1):
        mark = "" if states.get(name) == "visible" else f" ({states.get(name)})"
        print(f"  {i}. {name}{mark}")
    while True:
        raw = prompt("Select the sheet to pull data from (number or name): ")
        if raw.isdigit() and 1 <= int(raw) <= len(sheets):
            return sheets[int(raw) - 1]
        if raw in sheets:
            return raw
        print("  Enter a sheet number or exact sheet name.")


def load_case_types(fpr_path: Path) -> list[str]:
    wb = openpyxl.load_workbook(fpr_path, read_only=True, data_only=True)
    if "Data Validation" not in wb.sheetnames:
        wb.close()
        return []
    ws = wb["Data Validation"]
    types = []
    for row in ws.iter_rows(min_row=1, max_col=3, max_row=120, values_only=True):
        value = row[2]
        if value is None:
            if types:
                break
            continue
        types.append(str(value))
    wb.close()
    return types


def match_case_type(crime: str, official: list[str]) -> tuple[str, bool]:
    if not crime:
        return "", True
    target = crime.strip().casefold()
    for item in official:
        if item.strip().casefold() == target:
            return item, True
    return crime, False


def group_key(row: dict) -> tuple[str, str]:
    return (row["owner"].casefold(), row["case"].casefold())


def ask_join(group: list[dict]) -> bool:
    owner = group[0]["owner"] or "(blank owner)"
    case = group[0]["case"] or "(blank case #)"
    print(f"\n{len(group)} DFR rows share owner \"{owner}\" and case \"{case}\".")
    for row in group:
        when = row["request_date"].strftime("%m/%d/%Y") if row["request_date"] else "no date"
        vol = "" if row["volume"] is None else f"{row['volume']:g} {row['scale']}".strip()
        print(
            f"  {row['dfr']:<12} {row['type'] or 'no type':<16} "
            f"{vol:<12} {when:<12} {row['city']:<16} {row['crime']}"
        )
    while True:
        answer = prompt("Join these into one FPR report? [y/n]: ").lower()
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        print("  Enter y or n.")


def first_text(rows: list[dict], field: str) -> str:
    for row in rows:
        if row[field]:
            return row[field]
    return ""


def warn_conflicts(rows: list[dict], label: str):
    owners = {r["owner"] for r in rows}
    if len(owners) > 1:
        print(f"  Note: {label} owners differ; using \"{first_text(rows, 'owner')}\".")
    cities = {r["city"] for r in rows if r["city"]}
    if len(cities) > 1:
        print(f"  Note: {label} cities differ ({', '.join(sorted(cities))}); using \"{first_text(rows, 'city')}\".")
    crimes = {r["crime"] for r in rows if r["crime"]}
    if len(crimes) > 1:
        print(f"  Note: {label} crimes differ ({', '.join(sorted(crimes))}); using \"{first_text(rows, 'crime')}\".")
    dates = {r["request_date"] for r in rows if r["request_date"]}
    if len(dates) > 1:
        earliest = min(dates)
        print(f"  Note: {label} request dates differ; using earliest {earliest.strftime('%m/%d/%Y')}.")


def total_volume(parts: list[dict]) -> tuple[float | None, str, str | None]:
    """Return (volume, scale, warning) for one device type."""
    present = [p for p in parts if p["volume"] is not None]
    if not present:
        return None, "", None
    scales = {(p["scale"] or "GB").upper() for p in present}
    unknown = sorted(s for s in scales if s not in SCALE_TO_MB)
    if unknown:
        return None, "", f"unrecognized scale {', '.join(unknown)}; volume left blank"
    if len(scales) == 1:
        scale = next(iter(scales))
        return round(sum(p["volume"] for p in present), 2), scale, None
    total_mb = sum(p["volume"] * SCALE_TO_MB[(p["scale"] or "GB").upper()] for p in present)
    total_gb = round(total_mb / 1024, 2)
    return total_gb, "GB", "mixed scales converted to GB"


def build_report(rows: list[dict], official: list[str]) -> dict:
    owner = first_text(rows, "owner")
    last, first = split_name(owner)
    crime_raw = first_text(rows, "crime")
    crime, matched = match_case_type(crime_raw, official)
    dates = [r["request_date"] for r in rows if r["request_date"]]
    devices = {}
    notes = []
    for row in rows:
        key = re.sub(r"\s+", " ", row["type"]).strip().casefold()
        if key == "loose drive":  # NEW-36: loose hard drives are counted as Storage Devices (Storage Media columns)
            key = "storage device"
        if not key:
            notes.append(f"{row['dfr']} has no Type; not counted as a device")
            continue
        if key not in TYPE_FIELDS:
            notes.append(f"{row['dfr']} type \"{row['type']}\" is not a known device type; skipped")
            continue
        devices.setdefault(key, []).append(row)
    totals = {}
    for key, parts in devices.items():
        volume, scale, warning = total_volume(parts)
        if warning:
            notes.append(f"{TYPE_LABEL[key]}: {warning}")
        totals[key] = {"count": len(parts), "volume": volume, "scale": scale}
    if crime_raw and not matched:
        notes.append(f"Crime \"{crime_raw}\" is not on the FPR Case Type list")
    other_names = []
    for row in devices.get("other", []):
        name = (row.get("other_type") or "").strip() or "Other"
        if name.casefold() not in {item.casefold() for item in other_names}:
            other_names.append(name)
    return {
        "other_desc": ", ".join(other_names),
        "last": last,
        "first": first,
        "city": first_text(rows, "city"),
        "case": first_text(rows, "case"),
        "crime": crime,
        "crime_matched": matched,
        "start": min(dates) if dates else None,
        "devices": totals,
        "source": [r["dfr"] for r in rows],
        "notes": notes,
    }


def copy_row_style(ws, src_row: int, dest_row: int):
    for col in range(1, TABLE_LAST_COL + 1):
        src = ws.cell(src_row, col)
        dest = ws.cell(dest_row, col)
        if src.has_style:
            dest.font = copy(src.font)
            dest.fill = copy(src.fill)
            dest.border = copy(src.border)
            dest.alignment = copy(src.alignment)
            dest.number_format = src.number_format
            dest.protection = copy(src.protection)
        dest.value = None


def table_data_end(ws) -> int:
    """Last Reports data row. Header is row 1, so a 2-row template ends at row 3."""
    if "Reports_Table" in ws.tables:
        ref = ws.tables["Reports_Table"].ref
        end = int(ref.split(":")[-1].lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        return max(end, 2)
    for row in range(2, ws.max_row + 1):
        value = ws.cell(row, 7).value
        if isinstance(value, str) and "Insert Table Row" in value:
            return row - 1
    return 2


def ensure_capacity(ws, needed: int) -> tuple[int, int]:
    """Return (original last data row, last data row after any inserts)."""
    original_end = table_data_end(ws)
    capacity = original_end - 1  # row 1 is the header
    if needed <= capacity:
        return original_end, original_end
    extra = needed - capacity
    insert_at = original_end + 1
    prototype = original_end
    state = ws.cell(prototype, 5).value or "SD"
    country = ws.cell(prototype, 6).value or "United States of America"
    ws.insert_rows(insert_at, extra)
    for offset in range(extra):
        dest = insert_at + offset
        copy_row_style(ws, prototype, dest)
        ws.cell(dest, 1).value = f"=ROW(A{dest})-ROW(A$1)"
        ws.cell(dest, 1).number_format = "General"
        ws.cell(dest, 5).value = state
        ws.cell(dest, 6).value = country
        ws.cell(dest, 31).value = '=VLOOKUP(Reports_Table[[#This Row],[Country of Offense]],country_map,2,FALSE)'
        ws.cell(dest, 32).value = '=VLOOKUP(Reports_Table[[#This Row],[Case Type]],case_types,2,FALSE)'
        ws.cell(dest, 32).number_format = "0.000"
        ws.cell(dest, 10).number_format = "mm-dd-yy"
        ws.cell(dest, 11).number_format = "mm-dd-yy"
    last = 1 + needed
    if "Reports_Table" in ws.tables:
        ws.tables["Reports_Table"].ref = f"A1:AF{last}"
    note_row = last + 1
    existing = [str(rng) for rng in ws.merged_cells.ranges if rng.min_col == 7 and rng.max_col == 11]
    for ref in existing:
        ws.unmerge_cells(ref)
    ws.merge_cells(start_row=note_row, start_column=7, end_row=note_row + 7, end_column=11)
    ws.cell(note_row, 7).value = INSTRUCTION
    return original_end, last


def write_report_row(ws, excel_row: int, report: dict):
    ws.cell(excel_row, 2).value = report["last"] or None
    ws.cell(excel_row, 3).value = report["first"] or None
    ws.cell(excel_row, 4).value = report["city"] or None
    ws.cell(excel_row, 7).value = report["case"] or None
    ws.cell(excel_row, 7).number_format = "@"
    ws.cell(excel_row, 8).value = report["crime"] or None
    if report["start"]:
        ws.cell(excel_row, 10).value = report["start"]
        ws.cell(excel_row, 10).number_format = "mm-dd-yy"
    for key, (count_col, vol_col, scale_col) in TYPE_FIELDS.items():
        if key == "cloud":
            continue  # alias of sw data
        bucket = report["devices"].get(key)
        if not bucket:
            continue
        if key == "other":
            ws.cell(excel_row, OTHER_DESC_COL).value = report.get("other_desc") or "Other"
        ws.cell(excel_row, count_col).value = bucket["count"]
        ws.cell(excel_row, count_col).number_format = "0"
        if bucket["volume"] is not None:
            ws.cell(excel_row, vol_col).value = bucket["volume"]
            ws.cell(excel_row, vol_col).number_format = "0.00"
        if bucket["scale"]:
            ws.cell(excel_row, scale_col).value = bucket["scale"]


def inject_case_type_validation(sheet_xml: str, last_data_row: int) -> str:
    block = (
        '<extLst><ext uri="{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}" '
        'xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
        '<x14:dataValidations count="1" xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">'
        '<x14:dataValidation type="list" allowBlank="1" showInputMessage="1" showErrorMessage="1">'
        "<x14:formula1><xm:f>'Data Validation'!$C$1:$C$85</xm:f></x14:formula1>"
        f"<xm:sqref>H2:H{last_data_row}</xm:sqref>"
        "</x14:dataValidation></x14:dataValidations></ext></extLst>"
    )
    if "x14:dataValidations" in sheet_xml:
        sheet_xml = re.sub(
            r"<xm:sqref>H2:H\d+</xm:sqref>",
            f"<xm:sqref>H2:H{last_data_row}</xm:sqref>",
            sheet_xml,
        )
        return sheet_xml
    if "</worksheet>" not in sheet_xml:
        return sheet_xml
    return sheet_xml.replace("</worksheet>", block + "</worksheet>")


def patch_output(path: Path, original_end: int, last_data_row: int):
    """Restore the Case Type dropdown and extend list ranges to the new table end."""
    tmp = path.with_suffix(".patching.xlsx")
    with zipfile.ZipFile(path, "r") as zin, zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = data.decode("utf-8")
                if last_data_row > original_end:
                    text = expand_report_ranges(text, original_end, last_data_row)
                text = inject_case_type_validation(text, last_data_row)
                data = text.encode("utf-8")
            elif item.filename == "xl/tables/table1.xml" and last_data_row > original_end:
                text = data.decode("utf-8")
                text = re.sub(rf"A1:AF{original_end}(?!\d)", f"A1:AF{last_data_row}", text)
                text = re.sub(rf"A2:AF{original_end}(?!\d)", f"A2:AF{last_data_row}", text)
                text = re.sub(rf"J2:J{original_end}(?!\d)", f"J2:J{last_data_row}", text)
                data = text.encode("utf-8")
            elif item.filename == "xl/calcChain.xml":
                continue
            zout.writestr(item, data)
    tmp.replace(path)


def expand_report_ranges(sheet_xml: str, original_end: int, last_data_row: int) -> str:
    """Extend data-validation sqrefs that ended on the template's last data row."""
    def repl_sqref(match: re.Match) -> str:
        updated = []
        for part in match.group(1).split():
            ranged = re.fullmatch(rf"([A-Z]+)(\d+):([A-Z]+){original_end}", part)
            single = re.fullmatch(rf"([A-Z]+){original_end}", part)
            if ranged:
                updated.append(f"{ranged.group(1)}{ranged.group(2)}:{ranged.group(3)}{last_data_row}")
            elif single:
                updated.append(f"{single.group(1)}{original_end}:{single.group(1)}{last_data_row}")
            else:
                updated.append(part)
        return f'sqref="{" ".join(updated)}"'

    return re.sub(r'sqref="([^"]+)"', repl_sqref, sheet_xml)


def write_fpr(template: Path, output: Path, reports: list[dict]):
    if output.resolve() == template.resolve():
        raise SystemExit("Refusing to overwrite the FPR template. Choose a new output file.")
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(template, output)
    wb = openpyxl.load_workbook(output)
    ws = wb["Reports"]
    original_end, last_data_row = ensure_capacity(ws, len(reports))
    for index, report in enumerate(reports):
        write_report_row(ws, 2 + index, report)
    wb.save(output)
    patch_output(output, original_end, last_data_row)


def print_summary(reports: list[dict], output: Path):
    print(f"\nWrote {len(reports)} report(s) to {output}")
    for i, report in enumerate(reports, 1):
        who = f"{report['last']}, {report['first']}".strip(", ")
        devices = []
        for key, bucket in report["devices"].items():
            vol = "" if bucket["volume"] is None else f", {bucket['volume']:g} {bucket['scale']}"
            devices.append(f"{bucket['count']} {TYPE_LABEL[key]}{vol}")
        device_text = "; ".join(devices) if devices else "no devices"
        print(f"  {i:>2}. {who or '(no name)'} | {report['case'] or '(no case)'} | {device_text}")
        print(f"      source {', '.join(report['source'])}")
        for note in report["notes"]:
            print(f"      ! {note}")


def list_sheets(path: Path) -> list[tuple[str, str]]:
    """Return (sheet name, visibility) for a workbook."""
    wb = openpyxl.load_workbook(path, read_only=True)
    sheets = [(ws.title, ws.sheet_state) for ws in wb.worksheets]
    wb.close()
    return sheets


def build_reports(rows: list[dict], official: list[str], join_mode: str, ask=None) -> list[dict]:
    grouped: OrderedDict[tuple[str, str], list[dict]] = OrderedDict()
    for row in rows:
        grouped.setdefault(group_key(row), []).append(row)
    reports = []
    for key, group in grouped.items():
        if len(group) > 1:
            label = f"{group[0]['owner'] or '(blank)'} / {group[0]['case'] or '(blank)'}"
            if join_mode == "yes":
                join = True
                print(f"\nJoining {len(group)} rows for {label}.")
            elif join_mode == "no":
                join = False
            else:
                join = (ask or ask_join)(group)
            if join:
                warn_conflicts(group, label)
                reports.append(build_report(group, official))
                continue
        for row in group:
            reports.append(build_report([row], official))
    return reports


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Fill an FPR Reports sheet from a DFR Tracker workbook.")
    parser.add_argument("--dfr", help="DFR Tracker workbook")
    parser.add_argument("--sheet", help="DFR sheet name. Prompted if omitted.")
    parser.add_argument("--fpr", help="FPR template workbook")
    parser.add_argument("--out", help="Output workbook. Template is never overwritten.")
    parser.add_argument("--join", choices=["ask", "yes", "no"], default="ask",
                        help="How to treat duplicate owner + case number groups. Default: ask.")
    parser.add_argument("--start", help="DFR # / column B value to start at. Omit to be prompted. Use all for every entry.")
    args = parser.parse_args(argv)

    dfr = Path(args.dfr).expanduser() if args.dfr else prompt_path("DFR Tracker workbook path: ")
    if not dfr.is_file():
        raise SystemExit(f"DFR workbook not found: {dfr}")
    fpr = Path(args.fpr).expanduser() if args.fpr else prompt_path("FPR template workbook path: ")
    if not fpr.is_file():
        raise SystemExit(f"FPR template not found: {fpr}")
    sheet = choose_sheet(dfr, args.sheet)
    rows = read_dfr(dfr, sheet)
    if not rows:
        raise SystemExit(f"No filled DFR rows found on sheet {sheet}.")
    print(f"\nRead {len(rows)} filled row(s) from {dfr.name} / {sheet}.")
    rows = choose_start(rows, args.start)
    print(f"Importing {len(rows)} row(s), starting at {rows[0]['dfr']}.")
    official = load_case_types(fpr)
    if not official:
        print("Warning: FPR Case Type list was not found. Crime values will be copied as entered.")
    reports = build_reports(rows, official, args.join)
    if not reports:
        raise SystemExit("Nothing to write.")
    if args.out:
        output = Path(args.out).expanduser()
    else:
        default = dfr.with_name(f"FPR_{sheet}_{date.today():%Y%m%d}.xlsx")
        entered = prompt(f"Output workbook path [{default}]: ").strip().strip('"')
        output = Path(entered).expanduser() if entered else default
    write_fpr(fpr, output, reports)
    print_summary(reports, output)


if __name__ == "__main__":
    main()
